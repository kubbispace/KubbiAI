//go:build !windows

package main

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const testWorkspaceToken = "test-workspace-token-0123456789abcdef"

func workspaceFor(t *testing.T) (*httptest.Server, string) {
	t.Helper()
	root := t.TempDir()
	run := func(args ...string) {
		cmd := exec.Command("git", append([]string{"-C", root}, args...)...)
		cmd.Env = append(os.Environ(), "GIT_AUTHOR_NAME=t", "GIT_AUTHOR_EMAIL=t@x", "GIT_COMMITTER_NAME=t", "GIT_COMMITTER_EMAIL=t@x")
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("git %v: %v %s", args, err, out)
		}
	}
	run("init", "-q")
	if err := os.MkdirAll(filepath.Join(root, "src"), 0o755); err != nil {
		t.Fatal(err)
	}
	files := map[string]string{"src/app.go": "package app\n\nfunc Hello() string { return \"hi\" }\n", "README.md": "# app\n", "old.txt": "gone\n"}
	for name, content := range files {
		if err := os.WriteFile(filepath.Join(root, name), []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	run("add", "-A")
	run("commit", "-q", "-m", "init")
	resolved, _ := filepath.EvalSymlinks(root)
	server := httptest.NewServer((&workspaceServer{root: resolved, token: testWorkspaceToken}).handler())
	t.Cleanup(server.Close)
	return server, resolved
}

func call(t *testing.T, server *httptest.Server, path string, body any) (int, map[string]any) {
	t.Helper()
	raw, _ := json.Marshal(body)
	request, _ := http.NewRequest(http.MethodPost, server.URL+path, bytes.NewReader(raw))
	request.Header.Set("Authorization", "Bearer "+testWorkspaceToken)
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	var out map[string]any
	_ = json.NewDecoder(response.Body).Decode(&out)
	return response.StatusCode, out
}

func TestWorkspaceToolsOnTheCheckout(t *testing.T) {
	server, root := workspaceFor(t)
	// Commands run in the checkout and report their exit code and output.
	status, out := call(t, server, "/exec", map[string]any{"command": "pwd; echo err >&2; exit 3"})
	if status != 200 || out["exit_code"].(float64) != 3 || strings.TrimSpace(out["stdout"].(string)) != root || out["stderr"] != "err\n" {
		t.Fatalf("exec: %d %v", status, out)
	}
	// Reading, writing and a unique edit.
	_, out = call(t, server, "/read", map[string]any{"path": "src/app.go", "offset": 3, "limit": 1})
	if out["content"] != "func Hello() string { return \"hi\" }\n" || out["total_lines"].(float64) != 4 {
		t.Fatalf("read: %v", out)
	}
	if status, _ := call(t, server, "/write", map[string]any{"path": "src/new/util.go", "content": "package new\n"}); status != 200 {
		t.Fatal("write failed")
	}
	status, out = call(t, server, "/edit", map[string]any{"path": "src/app.go", "old": "\"hi\"", "new": "\"hello\""})
	if status != 200 || out["replacements"].(float64) != 1 {
		t.Fatalf("edit: %d %v", status, out)
	}
	status, out = call(t, server, "/edit", map[string]any{"path": "src/app.go", "old": "package", "new": "pkg"})
	if status != 200 {
		t.Fatalf("single match edit: %v", out)
	}
	status, out = call(t, server, "/edit", map[string]any{"path": "README.md", "old": "nothing here", "new": "x"})
	if status != 422 || out["error"] != "old_not_found" {
		t.Fatalf("missing edit: %d %v", status, out)
	}
	// Finding files and text.
	_, out = call(t, server, "/glob", map[string]any{"pattern": "src/**/*.go"})
	paths := out["paths"].([]any)
	if len(paths) != 2 || paths[0] != "src/app.go" || paths[1] != "src/new/util.go" {
		t.Fatalf("glob: %v", out)
	}
	_, out = call(t, server, "/grep", map[string]any{"pattern": "HELLO", "ignore_case": true, "glob": "*.go"})
	matches := out["matches"].([]any)
	if len(matches) != 1 || matches[0].(map[string]any)["line"].(float64) != 3 {
		t.Fatalf("grep: %v", out)
	}
	// What changed since HEAD, with contents, for the platform to commit.
	if err := os.Remove(filepath.Join(root, "old.txt")); err != nil {
		t.Fatal(err)
	}
	_, out = call(t, server, "/changes", map[string]any{})
	byPath := map[string]map[string]any{}
	for _, item := range out["files"].([]any) {
		entry := item.(map[string]any)
		byPath[entry["path"].(string)] = entry
	}
	if byPath["old.txt"]["status"] != "deleted" || byPath["src/new/util.go"]["status"] != "added" || byPath["src/app.go"]["status"] != "modified" {
		t.Fatalf("changes: %v", out)
	}
	content, _ := base64.StdEncoding.DecodeString(byPath["src/app.go"]["content_b64"].(string))
	if !strings.Contains(string(content), "\"hello\"") || len(out["head"].(string)) != 40 {
		t.Fatalf("changed content: %s", content)
	}
}

func TestWorkspacePathsStayInside(t *testing.T) {
	server, root := workspaceFor(t)
	outside := t.TempDir()
	if err := os.WriteFile(filepath.Join(outside, "secret"), []byte("no"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(root, "link")); err != nil {
		t.Fatal(err)
	}
	for _, attempt := range []map[string]any{
		{"route": "/read", "path": "../../etc/passwd"},
		{"route": "/read", "path": filepath.Join(outside, "secret")},
		{"route": "/read", "path": "link/secret"},
		{"route": "/write", "path": "link/planted", "content": "x"},
		{"route": "/exec", "cwd": "link", "command": "true"},
	} {
		route := attempt["route"].(string)
		delete(attempt, "route")
		status, out := call(t, server, route, attempt)
		if route == "/read" && attempt["path"] == "../../etc/passwd" {
			// Cleaned to the root: "etc/passwd" inside the checkout does not exist.
			if status != 422 {
				t.Fatalf("escape via ..: %d %v", status, out)
			}
			continue
		}
		if status != 422 || out["error"] != errOutside.Error() {
			t.Fatalf("%s %v: %d %v", route, attempt, status, out)
		}
	}
	if _, err := os.Stat(filepath.Join(outside, "planted")); err == nil {
		t.Fatal("write escaped the workspace")
	}
	// Without the token nothing runs.
	response, err := http.Post(server.URL+"/exec", "application/json", strings.NewReader(`{"command":"id"}`))
	if err != nil || response.StatusCode != http.StatusUnauthorized {
		t.Fatalf("unauthenticated call: %v %v", err, response)
	}
}

func TestWorkspaceCommandsTimeOutWithTheirChildren(t *testing.T) {
	server, root := workspaceFor(t)
	started := time.Now()
	status, out := call(t, server, "/exec", map[string]any{"command": "(sleep 30; touch late) & sleep 30", "timeout": 1})
	if status != 200 || out["exit_code"].(float64) != 124 || out["timed_out"] != true || time.Since(started) > 10*time.Second {
		t.Fatalf("timeout: %d %v after %s", status, out, time.Since(started))
	}
	time.Sleep(200 * time.Millisecond)
	if _, err := os.Stat(filepath.Join(root, "late")); err == nil {
		t.Fatal("a child outlived the timeout")
	}
	_, out = call(t, server, "/exec", map[string]any{"command": "head -c 200000 /dev/zero | tr '\\0' a"})
	if len(out["stdout"].(string)) != wsOutputBytes || out["truncated"] != true {
		t.Fatalf("output not bounded: %d", len(out["stdout"].(string)))
	}
}
