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

type fakeCluster struct {
	mu      sync.Mutex
	secrets map[string]map[string]any
	pods    map[string]map[string]any
	gets    int
	fail    bool
	deleted []string
	listed  []map[string]any
}

func (f *fakeCluster) handler(t *testing.T) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		path := r.URL.Path
		switch {
		case r.Method == "POST" && strings.HasSuffix(path, "/secrets"):
			f.secrets[body["metadata"].(map[string]any)["name"].(string)] = body
			w.WriteHeader(201)
		case r.Method == "POST" && strings.HasSuffix(path, "/pods"):
			f.pods[body["metadata"].(map[string]any)["name"].(string)] = body
			w.WriteHeader(201)
		case r.Method == "GET" && strings.HasSuffix(path, "/log"):
			_, _ = w.Write([]byte("npm ERR! 404 Not Found - GET https://registry.npmjs.org/left-pad-x\n"))
		case r.Method == "GET" && strings.HasSuffix(path, "/pods") && r.URL.Query().Get("labelSelector") != "":
			_ = json.NewEncoder(w).Encode(map[string]any{"items": f.listed})
		case r.Method == "GET" && strings.Contains(path, "/pods/"):
			f.gets++
			status := map[string]any{"phase": "Pending"}
			if f.fail && f.gets > 1 {
				status["initContainerStatuses"] = []any{
					map[string]any{"name": "clone", "state": map[string]any{"terminated": map[string]any{"exitCode": 0}}},
					map[string]any{"name": "prepare", "state": map[string]any{"terminated": map[string]any{"exitCode": 1}}},
				}
			} else if f.gets > 1 {
				status = map[string]any{"phase": "Running", "podIP": "10.0.0.7",
					"containerStatuses": []any{map[string]any{"name": "workspace", "ready": true}}}
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"status": status})
		case r.Method == "DELETE":
			f.deleted = append(f.deleted, strings.TrimPrefix(path, "/api/v1/namespaces/jobs/"))
			_, _ = w.Write([]byte(`{}`))
		default:
			t.Errorf("unexpected %s %s", r.Method, path)
			http.NotFound(w, r)
		}
	}
}

type fakePlatform struct {
	mu      sync.Mutex
	states  []map[string]any
	results []map[string]any
	nexts   int
	owned   []int
}

func (f *fakePlatform) handler(t *testing.T) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		if r.Header.Get("Authorization") != "Bearer pool-token" {
			http.Error(w, "unauthorized", 401)
			return
		}
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		base := "/kubbi/platform/code-runners/workspaces/"
		switch {
		case r.URL.Path == base+"7/state":
			f.states = append(f.states, body)
			_, _ = w.Write([]byte(`{}`))
		case r.URL.Path == base+"7/calls/next":
			f.nexts++
			if f.nexts == 1 {
				_, _ = w.Write([]byte(`{"call_id": 1, "tool": "read", "args": {"path": "README.md"}}`))
				return
			}
			_, _ = w.Write([]byte(`{"close": true}`))
		case r.URL.Path == base+"7/calls/1":
			f.results = append(f.results, body)
			_, _ = w.Write([]byte(`{}`))
		case r.URL.Path == base+"owned":
			data := []map[string]int{}
			for _, id := range f.owned {
				data = append(data, map[string]int{"id": id})
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"data": data})
		default:
			t.Errorf("unexpected platform %s %s", r.Method, r.URL.Path)
			http.NotFound(w, r)
		}
	}
}

func managerFor(t *testing.T, cluster *fakeCluster, platform *fakePlatform, pod string) *workspaceManager {
	api := httptest.NewServer(cluster.handler(t))
	t.Cleanup(api.Close)
	origin := httptest.NewServer(platform.handler(t))
	t.Cleanup(origin.Close)
	return &workspaceManager{
		kube: &kubeSandbox{API: api.URL, Namespace: "jobs", Token: func() (string, error) { return "sa", nil },
			HTTP: api.Client(), Instance: "pool-a", Poll: time.Millisecond},
		origin: origin.URL, token: "pool-token", platform: origin.Client(), jobs: http.DefaultClient,
		image: "ghcr.io/kubbispace/kubbiai-workspace:test", egressCA: "kubbiai-egress-ca", microVM: "kata",
		slots: make(chan struct{}, 2), address: func(string) string { return pod }, out: io.Discard, poll: time.Millisecond,
	}
}

func workspaceTestJob() workspaceJob {
	return workspaceJob{
		ID: 7, Kind: "code", Repo: "acme/api", Ref: "main", CloneURL: "https://github.com/acme/api.git",
		CloneToken: "ghs_read_only", Prepare: "set -e\nmise install --yes\n", Resources: "medium",
		Proxy: "http://ws7:secret@kubbiai-egress:3128", ServerToken: "server-token-xyz", DeadlineSeconds: 3600,
	}
}

func TestAWorkspaceIsCreatedServedAndRemoved(t *testing.T) {
	pod := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer server-token-xyz" || r.URL.Path != "/read" {
			http.Error(w, `{"error":"unauthorized"}`, 401)
			return
		}
		_, _ = w.Write([]byte(`{"content": "# api\n"}`))
	}))
	defer pod.Close()
	cluster := &fakeCluster{secrets: map[string]map[string]any{}, pods: map[string]map[string]any{}}
	platform := &fakePlatform{}
	manager := managerFor(t, cluster, platform, pod.URL)
	manager.handle(context.Background(), workspaceTestJob())

	secret := cluster.secrets["kubbi-ws-7"]["stringData"].(map[string]any)
	if secret["clone-token"] != "ghs_read_only" || secret["server-token"] != "server-token-xyz" || secret["prepare.sh"] == "" {
		t.Fatalf("secret: %v", secret)
	}
	spec := cluster.pods["kubbi-ws-7"]["spec"].(map[string]any)
	raw, _ := json.Marshal(spec)
	if strings.Contains(string(raw), "ghs_read_only") || strings.Contains(string(raw), "server-token-xyz") || strings.Contains(string(raw), "secret@") {
		t.Fatal("a token appears in the pod spec instead of a Secret reference")
	}
	if spec["automountServiceAccountToken"] != false || spec["securityContext"].(map[string]any)["runAsNonRoot"] != true {
		t.Fatalf("pod not locked down: %v", spec)
	}
	inits := spec["initContainers"].([]any)
	if inits[0].(map[string]any)["name"] != "clone" || inits[1].(map[string]any)["name"] != "prepare" {
		t.Fatalf("init containers: %v", inits)
	}
	if !strings.Contains(string(raw), `"name":"CLONE_TOKEN","valueFrom":{"secretKeyRef":{"key":"clone-token","name":"kubbi-ws-7"}}`) {
		t.Fatalf("clone token not from the secret: %s", raw)
	}
	if len(platform.states) != 2 || platform.states[0]["state"] != "ready" || platform.states[1]["state"] != "closed" {
		t.Fatalf("states: %v", platform.states)
	}
	if len(platform.results) != 1 || platform.results[0]["result"].(map[string]any)["content"] != "# api\n" {
		t.Fatalf("results: %v", platform.results)
	}
	if !contains(cluster.deleted, "pods/kubbi-ws-7") || !contains(cluster.deleted, "secrets/kubbi-ws-7") {
		t.Fatalf("not removed: %v", cluster.deleted)
	}
}

func contains(list []string, prefix string) bool {
	for _, item := range list {
		if strings.HasPrefix(item, prefix) {
			return true
		}
	}
	return false
}

func TestAFailedPrepareIsReportedWithItsLog(t *testing.T) {
	cluster := &fakeCluster{secrets: map[string]map[string]any{}, pods: map[string]map[string]any{}, fail: true}
	platform := &fakePlatform{}
	manager := managerFor(t, cluster, platform, "http://127.0.0.1:1")
	manager.handle(context.Background(), workspaceTestJob())
	if len(platform.states) != 1 || platform.states[0]["state"] != "failed" {
		t.Fatalf("states: %v", platform.states)
	}
	reason := platform.states[0]["error"].(string)
	if !strings.HasPrefix(reason, "prepare failed: npm ERR! 404") {
		t.Fatalf("reason: %q", reason)
	}
	if !contains(cluster.deleted, "pods/kubbi-ws-7") {
		t.Fatalf("failed pod not removed: %v", cluster.deleted)
	}
}

func TestOrphanWorkspacePodsAreSwept(t *testing.T) {
	old := time.Now().Add(-10 * time.Minute).Format(time.RFC3339)
	fresh := time.Now().Format(time.RFC3339)
	pod := func(name, id, created string) map[string]any {
		return map[string]any{"metadata": map[string]any{"name": name, "creationTimestamp": created,
			"labels": map[string]string{workspaceLabel: id}}}
	}
	cluster := &fakeCluster{secrets: map[string]map[string]any{}, pods: map[string]map[string]any{},
		listed: []map[string]any{pod("kubbi-ws-7", "7", old), pod("kubbi-ws-99", "99", old), pod("kubbi-ws-100", "100", fresh)}}
	platform := &fakePlatform{owned: []int{7}}
	managerFor(t, cluster, platform, "").sweep(context.Background())
	if !contains(cluster.deleted, "pods/kubbi-ws-99") || contains(cluster.deleted, "pods/kubbi-ws-7") || contains(cluster.deleted, "pods/kubbi-ws-100") {
		t.Fatalf("swept: %v", cluster.deleted)
	}
}

func TestWorkspacePodSpecServicesAndContainerEngine(t *testing.T) {
	manager := managerFor(t, &fakeCluster{}, &fakePlatform{}, "")
	job := workspaceTestJob()
	job.ContainerEngine = true
	job.Resources = "huge"
	job.Services = []workspaceService{
		{Name: "postgres", Image: "postgres:17", Env: map[string]string{"POSTGRES_PASSWORD": "test"}, Ports: []int{5432}},
		{Name: "Bad Name", Image: "-x"},
	}
	spec := manager.podSpec("kubbi-ws-7", job)["spec"].(map[string]any)
	if spec["runtimeClassName"] != "kata" {
		t.Fatalf("container engine runtime: %v", spec["runtimeClassName"])
	}
	containers := spec["containers"].([]any)
	if len(containers) != 2 || containers[1].(map[string]any)["name"] != "svc-postgres" {
		t.Fatalf("services: %v", containers)
	}
	if strings.Contains(mustJSON(t, containers[0]), "JAVA_TOOL_OPTIONS") {
		t.Fatal("no Java truststore asked, none set")
	}
	job.JavaTrustStore = true
	server := manager.podSpec("kubbi-ws-7", job)["spec"].(map[string]any)["containers"].([]any)[0]
	if !strings.Contains(mustJSON(t, server), "-Djavax.net.ssl.trustStore=/home/kubbi/.kubbi/cacerts") {
		t.Fatal("the Java truststore is not set in the workspace container")
	}
	// An unknown size falls back to medium.
	if containers[0].(map[string]any)["resources"].(map[string]map[string]string)["limits"]["memory"] != "4Gi" {
		t.Fatal("resources")
	}
}

func mustJSON(t *testing.T, value any) string {
	t.Helper()
	raw, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}
