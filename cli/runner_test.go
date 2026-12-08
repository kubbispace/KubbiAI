package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestContainerArgsIsolateTheJob(t *testing.T) {
	args := strings.Join(containerArgs("job-1", "/tmp/x", "img:1", "python"), " ")
	for _, want := range []string{
		"--network none", "--read-only", "--user 65534:65534", "--cap-drop ALL",
		"--security-opt no-new-privileges", "--pids-limit 128", "--memory 512m", "--pull never",
		"--workdir /work", "img:1 sh -c python3 main.py;", "chmod -R a+rwX /work",
	} {
		if !strings.Contains(args, want) {
			t.Fatalf("missing %q in %s", want, args)
		}
	}
	// Only the job's own directory is mounted.
	if strings.Count(args, "--volume") != 1 || !strings.Contains(args, "/tmp/x:/work:rw") {
		t.Fatalf("unexpected mounts: %s", args)
	}
	if bash := containerArgs("j", "/d", "i", "bash"); !strings.HasPrefix(bash[len(bash)-1], "bash main.sh;") {
		t.Fatalf("bash job runs %v", bash[len(bash)-1])
	}
	// The approved image comes from the platform: a reference, never a flag.
	for _, bad := range []string{"--privileged", "-v", "Upper/case", "a b"} {
		if imageRef.MatchString(bad) {
			t.Fatalf("image %q accepted", bad)
		}
	}
	if !imageRef.MatchString("registry.kubbiai.example:5000/kubbiai/sandbox:0.1.0") {
		t.Fatal("a registry reference was refused")
	}
}

func TestPrepareJobWritesOnlyItsOwnDirectory(t *testing.T) {
	dir, err := prepareJob(codeJob{ID: 1, Language: "python", Code: "print(1)",
		Inputs: []jobInput{{Name: "c1.json", Content: `{"a":1}`}}})
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(dir)
	if raw, _ := os.ReadFile(filepath.Join(dir, "dados", "c1.json")); string(raw) != `{"a":1}` {
		t.Fatalf("input not written: %q", raw)
	}
	for _, bad := range []string{"../x.json", "a/b.json", "x.sh", ""} {
		if _, err := prepareJob(codeJob{Language: "python", Code: "1", Inputs: []jobInput{{Name: bad}}}); err == nil {
			t.Fatalf("input %q accepted", bad)
		}
	}
	if _, err := prepareJob(codeJob{Language: "ruby", Code: "1"}); err == nil {
		t.Fatal("unsupported language accepted")
	}
}

func TestPersonalComputersNeverRunCodeBare(t *testing.T) {
	if _, err := newSandbox(runnerOptions{Isolation: "process"}, false); err == nil {
		t.Fatal("process isolation allowed without --token-file")
	}
}

func processOnly(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("process isolation is Linux-only")
	}
	if _, err := exec.LookPath("bash"); err != nil {
		t.Skip("bash not installed")
	}
}

func TestTimeoutKillsTheWholeJob(t *testing.T) {
	processOnly(t)
	sb, _ := newProcessSandbox()
	started := time.Now()
	result := runJob(sb, codeJob{ID: 2, Language: "bash", Code: "sleep 30 & sleep 30", Timeout: 5})
	if !result.TimedOut || result.ExitCode == nil || *result.ExitCode != timedOutCode {
		t.Fatalf("timeout not reported: %+v", result)
	}
	if time.Since(started) > 15*time.Second {
		t.Fatal("the job outlived its timeout")
	}
}

func TestOutputIsCapped(t *testing.T) {
	processOnly(t)
	sb, _ := newProcessSandbox()
	result := runJob(sb, codeJob{ID: 3, Language: "bash", Code: "head -c 200000 /dev/zero | tr '\\0' a", OutputBytes: 1000})
	if len(result.Stdout) != 1000 || !strings.Contains(result.Stderr, "[output truncated]") {
		t.Fatalf("output not capped: %d %q", len(result.Stdout), result.Stderr)
	}
}

// A fake platform: one job, then nothing; records what the runner reports.
func TestTheRunnerClaimsRunsAndReports(t *testing.T) {
	processOnly(t)
	var mu sync.Mutex
	var reported codeResult
	var auth []string
	served := false
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		auth = append(auth, r.Header.Get("Authorization"))
		switch r.URL.Path {
		case "/kubbi/platform/code-runners/claim":
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			if body["isolation"] != "process" {
				http.Error(w, `{"detail":"invalid_isolation"}`, 422)
				return
			}
			if served {
				w.WriteHeader(http.StatusNoContent)
				return
			}
			served = true
			_ = json.NewEncoder(w).Encode(codeJob{ID: 9, Language: "bash", Code: "echo hello; cat dados/c1.json; exit 3",
				Inputs: []jobInput{{Name: "c1.json", Content: "{}"}}, Timeout: 10, OutputBytes: 64000})
		case "/kubbi/platform/code-runners/jobs/9":
			raw, _ := io.ReadAll(r.Body)
			_ = json.Unmarshal(raw, &reported)
			_, _ = w.Write([]byte(`{"stored":true}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()
	sb, _ := newProcessSandbox()
	runner := &runnerClient{HTTP: server.Client(), Origin: server.URL, Token: "kbai_x"}
	var out bytes.Buffer
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	if err := runner.serve(ctx, sb, runnerOptions{Once: true, Slots: 1}, &out); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	defer mu.Unlock()
	if reported.ExitCode == nil || *reported.ExitCode != 3 || reported.Stdout != "hello\n{}" {
		t.Fatalf("unexpected result: %+v", reported)
	}
	for _, header := range auth {
		if header != "Bearer kbai_x" {
			t.Fatalf("request without the runner token: %q", header)
		}
	}
	if !strings.Contains(out.String(), "job 9 · bash · exit 3") {
		t.Fatalf("log: %s", out.String())
	}
}

func TestARevokedTokenStopsTheRunner(t *testing.T) {
	processOnly(t)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, `{"detail":"runner_token_invalid"}`, http.StatusUnauthorized)
	}))
	defer server.Close()
	sb, _ := newProcessSandbox()
	runner := &runnerClient{HTTP: server.Client(), Origin: server.URL, Token: "kbai_old"}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := runner.serve(ctx, sb, runnerOptions{Slots: 1}, io.Discard); err != errTokenInvalid {
		t.Fatalf("expected errTokenInvalid, got %v", err)
	}
}

// Real container run: only when asked (needs podman/docker and the image already pulled).
func TestContainerRunWhenAvailable(t *testing.T) {
	image := os.Getenv("KUBBIAI_RUNNER_IMAGE")
	if image == "" {
		t.Skip("set KUBBIAI_RUNNER_IMAGE to an image already present to run the container test")
	}
	path, name, err := findEngine("auto")
	if err != nil {
		t.Skip(err)
	}
	sb := &containerSandbox{Engine: path, Name: name, Image: image}
	if err := sb.Prepare(context.Background(), io.Discard); err != nil {
		t.Skip(err)
	}
	result := runJob(sb, codeJob{ID: 4, Language: "bash", Timeout: 30,
		Code: "id -u; (getent hosts example.com || echo no-network); touch /etc/x 2>/dev/null || echo read-only; ls dados; " +
			"mkdir -p saida/sub && echo nested > saida/sub/x && echo report > saida/r.txt"})
	if result.ExitCode == nil || *result.ExitCode != 0 {
		t.Fatalf("container run failed: %+v", result)
	}
	if len(result.Files) != 1 || result.Files[0].Name != "r.txt" || string(result.Files[0].Content) != "report\n" {
		t.Fatalf("output files: %+v", result.Files)
	}
	for _, want := range []string{"65534", "no-network", "read-only"} {
		if !strings.Contains(result.Stdout, want) {
			t.Fatalf("missing %q in %q", want, result.Stdout)
		}
	}
}

func TestOutputsNeverFollowLinks(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("links checked with Lstat on Windows")
	}
	dir := t.TempDir()
	saida := filepath.Join(dir, "saida")
	_ = os.Mkdir(saida, 0o755)
	_ = os.WriteFile(filepath.Join(saida, "chart.png"), []byte("png"), 0o644)
	secret := filepath.Join(dir, "secret")
	_ = os.WriteFile(secret, []byte("key"), 0o600)
	_ = os.Symlink(secret, filepath.Join(saida, "link.txt"))
	_ = os.Mkdir(filepath.Join(saida, "subdir"), 0o755)
	_ = os.WriteFile(filepath.Join(saida, "..hidden"), []byte("x"), 0o644)
	files, notes := readOutputs(saida, 8, 2_000_000)
	if len(files) != 1 || files[0].Name != "chart.png" || string(files[0].Content) != "png" {
		t.Fatalf("unexpected files: %+v", files)
	}
	if len(notes) != 3 {
		t.Fatalf("notes: %v", notes)
	}
	// ./saida itself replaced by a link to elsewhere: nothing comes back.
	other := filepath.Join(dir, "other")
	_ = os.Mkdir(other, 0o755)
	_ = os.Symlink(dir, filepath.Join(other, "saida"))
	if files, _ := readOutputs(filepath.Join(other, "saida"), 8, 2_000_000); files != nil {
		t.Fatalf("followed a linked ./saida: %+v", files)
	}
	// Limits: count and total size.
	if files, _ := readOutputs(saida, 8, 2); len(files) != 0 {
		t.Fatal("total size not enforced")
	}
}

func TestAProcessJobReturnsItsOutputFiles(t *testing.T) {
	processOnly(t)
	sb, _ := newProcessSandbox()
	result := runJob(sb, codeJob{ID: 5, Language: "bash", Timeout: 10,
		Code: "printf 'ip,n\\n1.2.3.4,9\\n' > saida/events.csv; ln -s /etc/hostname saida/host.txt; echo ok"})
	if result.ExitCode == nil || *result.ExitCode != 0 || len(result.Files) != 1 || result.Files[0].Name != "events.csv" {
		t.Fatalf("unexpected result: %+v", result)
	}
	if string(result.Files[0].Content) != "ip,n\n1.2.3.4,9\n" {
		t.Fatalf("content: %q", result.Files[0].Content)
	}
}
