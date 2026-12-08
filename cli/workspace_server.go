// Task workspaces (docs/task-workspaces.md): the agent's hands inside the workspace pod.
//
// One workspace, many calls, during one agent turn. The brain (the agent loop, model keys, the
// GitHub token) stays outside; this server only runs commands and touches files under the
// repository root. Every path is resolved inside the root (symbolic links included), outputs are
// bounded, a command that outlives its timeout is killed with its whole process group, and a
// per-workspace bearer token from KUBBI_WORKSPACE_TOKEN guards every call.
package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

const (
	wsOutputBytes  = 64_000
	wsReadLines    = 2000
	wsFileBytes    = 2_000_000
	wsChangesBytes = 10_000_000
	wsMaxTimeout   = 900
	wsBodyBytes    = 4_000_000
	wsListLimit    = 500
	wsGrepLimit    = 200
	wsChangeLimit  = 500
)

var errOutside = errors.New("path_outside_workspace")

type workspaceServer struct {
	root  string
	token string
}

func serveWorkspace(ctx context.Context, addr, root string, out io.Writer) error {
	token := strings.TrimSpace(os.Getenv("KUBBI_WORKSPACE_TOKEN"))
	if len(token) < 32 {
		return errors.New("KUBBI_WORKSPACE_TOKEN (32+ characters) is required")
	}
	resolved, err := filepath.EvalSymlinks(root)
	if err != nil {
		return fmt.Errorf("workspace root: %w", err)
	}
	server := &http.Server{
		Addr:              addr,
		Handler:           (&workspaceServer{root: resolved, token: token}).handler(),
		ReadHeaderTimeout: 10 * time.Second,
	}
	go func() {
		<-ctx.Done()
		// ctx is done: the shutdown gets its own deadline, keeping ctx's values.
		shutdown, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer cancel()
		_ = server.Shutdown(shutdown)
	}()
	fmt.Fprintf(out, "workspace server on %s for %s\n", addr, resolved)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}

func (w *workspaceServer) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(rw http.ResponseWriter, _ *http.Request) { _, _ = rw.Write([]byte("ok")) })
	routes := map[string]func(map[string]any) (any, error){
		"/exec": w.exec, "/read": w.read, "/write": w.write, "/edit": w.edit,
		"/glob": w.glob, "/grep": w.grep, "/changes": w.changes,
	}
	for path, run := range routes {
		run := run
		mux.HandleFunc("POST "+path, func(rw http.ResponseWriter, r *http.Request) {
			given := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
			if subtle.ConstantTimeCompare([]byte(given), []byte(w.token)) != 1 {
				http.Error(rw, `{"error":"unauthorized"}`, http.StatusUnauthorized)
				return
			}
			var body map[string]any
			if err := json.NewDecoder(io.LimitReader(r.Body, wsBodyBytes)).Decode(&body); err != nil {
				writeJSON(rw, http.StatusBadRequest, map[string]string{"error": "invalid_json"})
				return
			}
			result, err := run(body)
			if err != nil {
				writeJSON(rw, http.StatusUnprocessableEntity, map[string]string{"error": err.Error()})
				return
			}
			writeJSON(rw, http.StatusOK, result)
		})
	}
	return mux
}

func writeJSON(rw http.ResponseWriter, status int, value any) {
	rw.Header().Set("Content-Type", "application/json")
	rw.WriteHeader(status)
	_ = json.NewEncoder(rw).Encode(value)
}

func str(body map[string]any, key string) string {
	value, _ := body[key].(string)
	return value
}

func integer(body map[string]any, key string, fallback, low, high int) int {
	value, ok := body[key].(float64)
	if !ok {
		return fallback
	}
	return min(max(int(value), low), high)
}

// resolve keeps a path inside the workspace root, following symbolic links of what exists.
func (w *workspaceServer) resolve(rel string, mustExist bool) (string, error) {
	rel = strings.TrimSpace(rel)
	if rel == "" {
		rel = "."
	}
	if filepath.IsAbs(rel) {
		if within(w.root, filepath.Clean(rel)) {
			rel, _ = filepath.Rel(w.root, filepath.Clean(rel))
		} else {
			return "", errOutside
		}
	}
	joined := filepath.Join(w.root, filepath.Clean("/"+rel))
	probe := joined
	for {
		resolved, err := filepath.EvalSymlinks(probe)
		if err == nil {
			rest, _ := filepath.Rel(probe, joined)
			final := filepath.Join(resolved, rest)
			if !within(w.root, final) {
				return "", errOutside
			}
			if mustExist && probe != joined {
				return "", errors.New("not_found")
			}
			return final, nil
		}
		if !errors.Is(err, fs.ErrNotExist) {
			return "", err
		}
		parent := filepath.Dir(probe)
		if parent == probe {
			return "", errOutside
		}
		probe = parent
	}
}

func within(root, path string) bool {
	return path == root || strings.HasPrefix(path, root+string(filepath.Separator))
}

func clip(text []byte, limit int) (string, bool) {
	if len(text) <= limit {
		return string(text), false
	}
	return string(text[:limit]), true
}

func (w *workspaceServer) exec(body map[string]any) (any, error) {
	command := str(body, "command")
	if strings.TrimSpace(command) == "" || len(command) > 20_000 {
		return nil, errors.New("invalid_command")
	}
	dir, err := w.resolve(str(body, "cwd"), true)
	if err != nil {
		return nil, err
	}
	timeout := time.Duration(integer(body, "timeout", 120, 1, wsMaxTimeout)) * time.Second
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	// #nosec G204 -- running the agent's command in this sandboxed pod is what the server is for.
	cmd := exec.Command("bash", "-lc", command)
	cmd.Dir = dir
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	setProcessGroup(cmd)
	started := time.Now()
	if err := cmd.Start(); err != nil {
		return nil, fmt.Errorf("start_failed: %w", err)
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	timedOut := false
	select {
	case err = <-done:
	case <-ctx.Done():
		timedOut = true
		killProcessGroup(cmd)
		err = <-done
	}
	code := 0
	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) {
		code = exitErr.ExitCode()
	} else if err != nil {
		code = -1
	}
	if timedOut {
		code = 124
	}
	out, outCut := clip(stdout.Bytes(), wsOutputBytes)
	errs, errCut := clip(stderr.Bytes(), wsOutputBytes)
	return map[string]any{
		"exit_code": code, "stdout": out, "stderr": errs, "truncated": outCut || errCut,
		"timed_out": timedOut, "duration_ms": time.Since(started).Milliseconds(),
	}, nil
}

func (w *workspaceServer) read(body map[string]any) (any, error) {
	path, err := w.resolve(str(body, "path"), true)
	if err != nil {
		return nil, err
	}
	info, err := os.Stat(path)
	if err != nil {
		return nil, errors.New("not_found")
	}
	if info.IsDir() {
		return nil, errors.New("is_a_directory")
	}
	if info.Size() > wsFileBytes {
		return nil, errors.New("file_too_large")
	}
	// #nosec G304 -- the path went through resolve(): inside the workspace root, links included.
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	if bytes.IndexByte(data, 0) >= 0 {
		return nil, errors.New("binary_file")
	}
	lines := strings.SplitAfter(string(data), "\n")
	offset := integer(body, "offset", 1, 1, 1<<30) - 1
	limit := integer(body, "limit", wsReadLines, 1, wsReadLines)
	end := min(offset+limit, len(lines))
	content := ""
	if offset < len(lines) {
		content = strings.Join(lines[offset:end], "")
	}
	return map[string]any{"content": content, "total_lines": len(lines), "truncated": end < len(lines)}, nil
}

func (w *workspaceServer) write(body map[string]any) (any, error) {
	content, ok := body["content"].(string)
	if !ok || len(content) > wsFileBytes {
		return nil, errors.New("invalid_content")
	}
	path, err := w.resolve(str(body, "path"), false)
	if err != nil {
		return nil, err
	}
	if path == w.root || strings.Contains(path, string(filepath.Separator)+".git"+string(filepath.Separator)) {
		return nil, errors.New("invalid_path")
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
		return nil, err
	}
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		return nil, err
	}
	return map[string]any{"bytes": len(content)}, nil
}

func (w *workspaceServer) edit(body map[string]any) (any, error) {
	old, oldOK := body["old"].(string)
	replacement, newOK := body["new"].(string)
	if !oldOK || !newOK || old == "" || old == replacement {
		return nil, errors.New("invalid_edit")
	}
	path, err := w.resolve(str(body, "path"), true)
	if err != nil {
		return nil, err
	}
	// #nosec G304 -- the path went through resolve(): inside the workspace root, links included.
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, errors.New("not_found")
	}
	text := string(data)
	count := strings.Count(text, old)
	all, _ := body["all"].(bool)
	if count == 0 {
		return nil, errors.New("old_not_found")
	}
	if count > 1 && !all {
		return nil, fmt.Errorf("old_not_unique: %d matches", count)
	}
	if all {
		text = strings.ReplaceAll(text, old, replacement)
	} else {
		text = strings.Replace(text, old, replacement, 1)
	}
	if len(text) > wsFileBytes {
		return nil, errors.New("file_too_large")
	}
	// #nosec G703 -- the path went through resolve(): inside the workspace root, links included.
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		return nil, err
	}
	return map[string]any{"replacements": map[bool]int{true: count, false: 1}[all]}, nil
}

// globRegexp turns a glob with ** into an anchored regular expression over slash paths.
func globRegexp(pattern string) (*regexp.Regexp, error) {
	var b strings.Builder
	b.WriteString("^")
	for i := 0; i < len(pattern); i++ {
		c := pattern[i]
		switch {
		case c == '*' && i+1 < len(pattern) && pattern[i+1] == '*':
			i++
			if i+1 < len(pattern) && pattern[i+1] == '/' {
				i++
				b.WriteString("(?:.*/)?")
			} else {
				b.WriteString(".*")
			}
		case c == '*':
			b.WriteString("[^/]*")
		case c == '?':
			b.WriteString("[^/]")
		default:
			b.WriteString(regexp.QuoteMeta(string(c)))
		}
	}
	b.WriteString("$")
	return regexp.Compile(b.String())
}

func skipDir(name string) bool {
	return name == ".git" || name == "node_modules" || name == ".venv" || name == "__pycache__"
}

func (w *workspaceServer) walk(base string, visit func(rel string, entry fs.DirEntry) bool) error {
	return filepath.WalkDir(base, func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if entry.IsDir() {
			if path != base && skipDir(entry.Name()) {
				return filepath.SkipDir
			}
			return nil
		}
		rel, _ := filepath.Rel(w.root, path)
		if !visit(filepath.ToSlash(rel), entry) {
			return filepath.SkipAll
		}
		return nil
	})
}

func (w *workspaceServer) glob(body map[string]any) (any, error) {
	pattern := str(body, "pattern")
	if pattern == "" || len(pattern) > 500 {
		return nil, errors.New("invalid_pattern")
	}
	match, err := globRegexp(strings.TrimPrefix(pattern, "./"))
	if err != nil {
		return nil, errors.New("invalid_pattern")
	}
	var found []string
	truncated := false
	_ = w.walk(w.root, func(rel string, _ fs.DirEntry) bool {
		if match.MatchString(rel) {
			if len(found) == wsListLimit {
				truncated = true
				return false
			}
			found = append(found, rel)
		}
		return true
	})
	sort.Strings(found)
	return map[string]any{"paths": found, "truncated": truncated}, nil
}

func (w *workspaceServer) grep(body map[string]any) (any, error) {
	pattern := str(body, "pattern")
	if pattern == "" || len(pattern) > 1000 {
		return nil, errors.New("invalid_pattern")
	}
	flags := ""
	if insensitive, _ := body["ignore_case"].(bool); insensitive {
		flags = "(?i)"
	}
	match, err := regexp.Compile(flags + pattern)
	if err != nil {
		return nil, errors.New("invalid_pattern")
	}
	base, err := w.resolve(str(body, "path"), true)
	if err != nil {
		return nil, err
	}
	var only *regexp.Regexp
	if g := str(body, "glob"); g != "" {
		if only, err = globRegexp(strings.TrimPrefix(g, "./")); err != nil {
			return nil, errors.New("invalid_glob")
		}
	}
	type hit struct {
		Path string `json:"path"`
		Line int    `json:"line"`
		Text string `json:"text"`
	}
	var hits []hit
	truncated := false
	_ = w.walk(base, func(rel string, entry fs.DirEntry) bool {
		if only != nil && !only.MatchString(rel) && !only.MatchString(filepath.Base(rel)) {
			return true
		}
		info, err := entry.Info()
		if err != nil || info.Size() > wsFileBytes {
			return true
		}
		// #nosec G304 -- a path the walk found under the workspace root.
		data, err := os.ReadFile(filepath.Join(w.root, rel))
		if err != nil || bytes.IndexByte(data, 0) >= 0 {
			return true
		}
		for i, line := range strings.Split(string(data), "\n") {
			if match.MatchString(line) {
				if len(hits) == wsGrepLimit {
					truncated = true
					return false
				}
				text, _ := clip([]byte(line), 300)
				hits = append(hits, hit{Path: rel, Line: i + 1, Text: text})
			}
		}
		return true
	})
	return map[string]any{"matches": hits, "truncated": truncated}, nil
}

// changes lists what differs from HEAD, with contents, for the platform to commit through the API.
func (w *workspaceServer) changes(_ map[string]any) (any, error) {
	// #nosec G204 -- fixed git arguments; the root is the server's own configured directory.
	head, err := exec.Command("git", "-C", w.root, "rev-parse", "HEAD").Output()
	if err != nil {
		return nil, errors.New("not_a_git_checkout")
	}
	// #nosec G204 -- fixed git arguments.
	status, err := exec.Command("git", "-C", w.root, "status", "--porcelain=v1", "-z", "--untracked-files=all").Output()
	if err != nil {
		return nil, errors.New("git_status_failed")
	}
	type change struct {
		Path    string `json:"path"`
		Status  string `json:"status"`
		Mode    string `json:"mode,omitempty"`
		Content string `json:"content_b64,omitempty"`
	}
	var found []change
	total := 0
	entries := strings.Split(strings.TrimRight(string(status), "\x00"), "\x00")
	for i := 0; i < len(entries); i++ {
		entry := entries[i]
		if len(entry) < 4 {
			continue
		}
		code, path := entry[:2], entry[3:]
		if code[0] == 'R' || code[1] == 'R' {
			// A rename: the old path is the next entry; it is a deletion here.
			if i+1 < len(entries) {
				found = append(found, change{Path: entries[i+1], Status: "deleted"})
				i++
			}
		}
		if len(found) >= wsChangeLimit {
			return nil, errors.New("too_many_changes")
		}
		if code == " D" || code == "D " || code == "DD" {
			found = append(found, change{Path: path, Status: "deleted"})
			continue
		}
		full, err := w.resolve(path, true)
		if err != nil {
			continue
		}
		info, err := os.Lstat(full)
		if err != nil || info.IsDir() {
			continue
		}
		if info.Mode()&os.ModeSymlink != 0 {
			continue // links are not published
		}
		// #nosec G304 -- the path went through resolve(): inside the workspace root, links included.
		data, err := os.ReadFile(full)
		if err != nil {
			continue
		}
		total += len(data)
		if total > wsChangesBytes {
			return nil, errors.New("changes_too_large")
		}
		mode := "100644"
		if info.Mode()&0o111 != 0 {
			mode = "100755"
		}
		state := "modified"
		if code == "??" || code[0] == 'A' {
			state = "added"
		}
		found = append(found, change{Path: path, Status: state, Mode: mode, Content: base64.StdEncoding.EncodeToString(data)})
	}
	return map[string]any{"head": strings.TrimSpace(string(head)), "files": found}, nil
}
