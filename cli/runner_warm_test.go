package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeAgentSandbox is the part of the agent-sandbox API the runner uses: the warm pool and claims.
type fakeAgentSandbox struct {
	mu      sync.Mutex
	claim   map[string]any
	gets    int
	reason  string
	deleted []string
}

func (f *fakeAgentSandbox) handler(t *testing.T) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		if r.Header.Get("Authorization") != "Bearer sa-token" {
			http.Error(w, "unauthorized", 401)
			return
		}
		path := r.URL.Path
		claims := "/apis/extensions.agents.x-k8s.io/v1beta1/namespaces/kubbiai-jobs/sandboxclaims"
		switch {
		case r.Method == "DELETE":
			f.deleted = append(f.deleted, path+"?"+r.URL.RawQuery)
			w.Write([]byte(`{}`))
		case r.Method == "GET" && strings.HasSuffix(path, "/sandboxwarmpools/warm-pool"):
			w.Write([]byte(`{}`))
		case r.Method == "GET" && strings.Contains(path, "/sandboxwarmpools/"):
			http.Error(w, `{"reason":"NotFound"}`, 404)
		case r.Method == "POST" && path == claims:
			_ = json.NewDecoder(r.Body).Decode(&f.claim)
			w.WriteHeader(201)
			w.Write([]byte(`{}`))
		case r.Method == "GET" && strings.HasPrefix(path, claims+"/"):
			f.gets++
			status := map[string]any{}
			switch {
			case f.reason != "":
				status["conditions"] = []any{map[string]any{"type": "Ready", "status": "False", "reason": f.reason}}
			case f.gets > 1: // the first look finds it still binding
				status["conditions"] = []any{map[string]any{"type": "Ready", "status": "True", "reason": "SandboxReady"}}
				status["sandbox"] = map[string]any{"name": "warm-pool-abc", "podIPs": []string{"10.42.0.7"}}
			}
			json.NewEncoder(w).Encode(map[string]any{"status": status})
		default:
			t.Errorf("unexpected %s %s", r.Method, path)
			http.NotFound(w, r)
		}
	}
}

func warmFor(t *testing.T, fake *fakeAgentSandbox, sandboxURL string, dialed *string) *warmSandbox {
	api := httptest.NewServer(fake.handler(t))
	t.Cleanup(api.Close)
	return &warmSandbox{
		kubeSandbox: &kubeSandbox{API: api.URL, Namespace: "kubbiai-jobs", HTTP: api.Client(),
			Token: func() (string, error) { return "sa-token", nil }, Image: "img:1", Instance: "pool-a",
			Poll: 10 * time.Millisecond},
		Pool: "warm-pool",
		Address: func(ip string) string {
			*dialed = ip
			return sandboxURL
		},
		Jobs: http.DefaultClient,
	}
}

func TestAWarmSandboxRunsOneJobAndIsNeverReused(t *testing.T) {
	processOnly(t)
	sb, _ := newProcessSandbox()
	inside := httptest.NewServer(sandboxHandler(sb, io.Discard))
	defer inside.Close()
	fake := &fakeAgentSandbox{}
	var dialed string
	w := warmFor(t, fake, inside.URL, &dialed)
	if err := w.Prepare(context.Background(), io.Discard); err != nil {
		t.Fatal(err)
	}
	job := codeJob{ID: 11, Language: "bash", Timeout: 10, OutputBytes: 64000, Image: "img:1",
		Code:   "cat dados/c1.json; printf 'ip,n\\n' > saida/events.csv; echo warning >&2; exit 3",
		Inputs: []jobInput{{Name: "c1.json", Content: `{"a":1}`}}}
	result := runJob(w, job)
	if result.ExitCode == nil || *result.ExitCode != 3 || result.Stdout != `{"a":1}` || !strings.Contains(result.Stderr, "warning") {
		t.Fatalf("result: %+v", result)
	}
	if len(result.Files) != 1 || result.Files[0].Name != "events.csv" {
		t.Fatalf("files: %+v", result.Files)
	}
	if dialed != "10.42.0.7" {
		t.Fatalf("dialed %q", dialed)
	}
	spec := fake.claim["spec"].(map[string]any)
	lifecycle := spec["lifecycle"].(map[string]any)
	labels := fake.claim["metadata"].(map[string]any)["labels"].(map[string]any)
	if spec["warmPoolRef"].(map[string]any)["name"] != "warm-pool" || lifecycle["shutdownPolicy"] != "Delete" ||
		lifecycle["shutdownTime"] == "" || labels["kubbiai/runner"] != "pool-a" {
		t.Fatalf("claim: %+v", fake.claim)
	}
	name := fake.claim["metadata"].(map[string]any)["name"].(string)
	if last := fake.deleted[len(fake.deleted)-1]; !strings.HasSuffix(last, "/sandboxclaims/"+name+"?") {
		t.Fatalf("claim not deleted: %v", fake.deleted)
	}
	// The sandbox served its one job: anything after that is refused, and it reports not ready.
	again, _ := http.Post(inside.URL+"/job", "application/json", strings.NewReader(`{"id":12,"language":"bash","code":"id"}`))
	health, _ := http.Get(inside.URL + "/healthz")
	if again.StatusCode != http.StatusConflict || health.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("reused: job %d, health %d", again.StatusCode, health.StatusCode)
	}
}

func TestAWarmClaimThatCannotStart(t *testing.T) {
	fake := &fakeAgentSandbox{reason: "PodFailed"}
	var dialed string
	w := warmFor(t, fake, "http://127.0.0.1:1", &dialed)
	result := w.Run(codeJob{ID: 13, Language: "python", Code: "1", Timeout: 5}, "")
	if result.Error != "sandbox_failed" || dialed != "" || len(fake.deleted) != 1 {
		t.Fatalf("result %+v, dialed %q, deleted %v", result, dialed, fake.deleted)
	}
	// A pool that does not exist stops the runner at start.
	w.Pool = "other"
	if err := w.Prepare(context.Background(), io.Discard); err == nil || !strings.Contains(err.Error(), "other") {
		t.Fatalf("missing pool accepted: %v", err)
	}
}

// The job's code shares the pod with the server: its answer is held to the job's limits.
func TestAnAnswerFromInsideTheSandboxIsChecked(t *testing.T) {
	hostile := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		files := []outFile{{Name: "../../etc/x", Content: []byte("x")}}
		for range 10 {
			files = append(files, outFile{Name: "a.txt", Content: []byte("ok")})
		}
		code := 0
		json.NewEncoder(w).Encode(codeResult{ExitCode: &code, Stdout: strings.Repeat("a", 5000), Files: files})
	}))
	defer hostile.Close()
	var dialed string
	w := warmFor(t, &fakeAgentSandbox{}, hostile.URL, &dialed)
	result := w.Run(codeJob{ID: 14, Language: "python", Code: "1", Timeout: 5, OutputBytes: 1000}, "")
	if len(result.Stdout) != 1000 || len(result.Files) != 8 || !strings.Contains(result.Stderr, "[output truncated]") {
		t.Fatalf("unchecked: stdout %d, files %d, stderr %q", len(result.Stdout), len(result.Files), result.Stderr)
	}
	if _, err := newSandbox(runnerOptions{Isolation: "container", WarmPool: "warm-pool"}, true); err == nil {
		t.Fatal("--warm-pool accepted without kubernetes isolation")
	}
}
