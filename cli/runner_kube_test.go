package main

import (
	"archive/tar"
	"bytes"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeKube is the part of the Kubernetes API the runner uses: ConfigMaps, Pods, their status and log.
type fakeKube struct {
	mu         sync.Mutex
	pod        map[string]any
	configMap  map[string]any
	deleted    []string
	reason     string
	exitCode   int
	stdout     string
	stderr     string
	files      map[string]string
	extraEntry *tar.Header
}

func (f *fakeKube) handler(t *testing.T) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		if r.Header.Get("Authorization") != "Bearer sa-token" {
			http.Error(w, "unauthorized", 401)
			return
		}
		path := r.URL.Path
		switch {
		case r.Method == "DELETE":
			f.deleted = append(f.deleted, path+"?"+r.URL.RawQuery)
			w.Write([]byte(`{}`))
		case r.Method == "POST" && strings.HasSuffix(path, "/configmaps"):
			_ = json.NewDecoder(r.Body).Decode(&f.configMap)
			w.WriteHeader(201)
			w.Write([]byte(`{}`))
		case r.Method == "POST" && strings.HasSuffix(path, "/pods"):
			_ = json.NewDecoder(r.Body).Decode(&f.pod)
			w.WriteHeader(201)
			w.Write([]byte(`{}`))
		case strings.HasSuffix(path, "/log"):
			w.Write([]byte(f.log()))
		case r.Method == "GET" && strings.Contains(path, "/pods/"):
			phase := "Succeeded"
			if f.reason == "DeadlineExceeded" {
				phase = "Failed"
			}
			json.NewEncoder(w).Encode(map[string]any{"status": map[string]any{
				"phase": phase, "reason": f.reason,
				"containerStatuses": []any{map[string]any{"state": map[string]any{
					"terminated": map[string]any{"exitCode": f.exitCode}}}},
			}})
		default:
			t.Errorf("unexpected %s %s", r.Method, path)
			http.NotFound(w, r)
		}
	}
}

// log is what the job script prints: stdout, then stderr and ./saida after the pod's own marker.
func (f *fakeKube) log() string {
	if f.reason == "DeadlineExceeded" {
		return f.stdout
	}
	mark := ""
	for _, env := range f.pod["spec"].(map[string]any)["containers"].([]any)[0].(map[string]any)["env"].([]any) {
		item := env.(map[string]any)
		if item["name"] == "KUBBIAI_MARKER" {
			mark = item["value"].(string)
		}
	}
	var archive bytes.Buffer
	writer := tar.NewWriter(&archive)
	writer.WriteHeader(&tar.Header{Name: "./", Typeflag: tar.TypeDir, Mode: 0o755})
	for name, content := range f.files {
		writer.WriteHeader(&tar.Header{Name: "./" + name, Typeflag: tar.TypeReg, Mode: 0o644, Size: int64(len(content))})
		writer.Write([]byte(content))
	}
	if f.extraEntry != nil {
		writer.WriteHeader(f.extraEntry)
	}
	writer.Close()
	return f.stdout + "\n" + mark + "-ERR\n" + f.stderr + "\n" + mark + "-OUT\n" +
		base64.StdEncoding.EncodeToString(archive.Bytes()) + "\n" + mark + "-END\n"
}

func kubeFor(t *testing.T, fake *fakeKube) *kubeSandbox {
	server := httptest.NewServer(fake.handler(t))
	t.Cleanup(server.Close)
	return &kubeSandbox{API: server.URL, Namespace: "kubbiai-jobs", HTTP: server.Client(),
		Token: func() (string, error) { return "sa-token", nil }, Image: "img:1", RuntimeClass: "gvisor",
		Instance: "pool-a", Poll: 10 * time.Millisecond}
}

func TestAKubernetesJobRunsInItsOwnLockedPod(t *testing.T) {
	fake := &fakeKube{exitCode: 3, stdout: "hello", stderr: "warning",
		files:      map[string]string{"events.csv": "ip,n\n1.2.3.4,9\n"},
		extraEntry: &tar.Header{Name: "./link", Typeflag: tar.TypeSymlink, Linkname: "/etc/passwd"}}
	k := kubeFor(t, fake)
	job := codeJob{ID: 7, Language: "python", Code: "print('hello')", Timeout: 30, OutputBytes: 64000,
		Image: "registry.example/sandbox:1", Inputs: []jobInput{{Name: "c1.json", Content: "{}"}}}
	result := runJob(k, job)
	if result.ExitCode == nil || *result.ExitCode != 3 || result.Stdout != "hello" || !strings.HasPrefix(result.Stderr, "warning") {
		t.Fatalf("result: %+v", result)
	}
	if len(result.Files) != 1 || result.Files[0].Name != "events.csv" || !strings.Contains(result.Stderr, "skipped file: link") {
		t.Fatalf("files: %+v / %q", result.Files, result.Stderr)
	}
	spec := fake.pod["spec"].(map[string]any)
	container := spec["containers"].([]any)[0].(map[string]any)
	security := container["securityContext"].(map[string]any)
	labels := fake.pod["metadata"].(map[string]any)["labels"].(map[string]any)
	checks := map[string]bool{
		"no service account token":  spec["automountServiceAccountToken"] == false,
		"gvisor":                    spec["runtimeClassName"] == "gvisor",
		"deadline":                  spec["activeDeadlineSeconds"] == float64(30),
		"non-root":                  spec["securityContext"].(map[string]any)["runAsNonRoot"] == true,
		"read-only root":            security["readOnlyRootFilesystem"] == true,
		"no privilege escalation":   security["allowPrivilegeEscalation"] == false,
		"capabilities dropped":      security["capabilities"].(map[string]any)["drop"].([]any)[0] == "ALL",
		"network policy label":      labels["app.kubernetes.io/name"] == "code-job",
		"approved image":            container["image"] == "registry.example/sandbox:1",
		"never restarted":           spec["restartPolicy"] == "Never",
		"program from ConfigMap":    fake.configMap["data"].(map[string]any)["main.py"] == "print('hello')",
		"input from ConfigMap":      fake.configMap["data"].(map[string]any)["dados.c1.json"] == "{}",
		"no service links":          spec["enableServiceLinks"] == false,
		"memory limit":              container["resources"].(map[string]any)["limits"].(map[string]any)["memory"] == "512Mi",
		"pod and ConfigMap removed": len(fake.deleted) == 2,
	}
	for name, ok := range checks {
		if !ok {
			t.Errorf("pod check failed: %s", name)
		}
	}
}

func TestAKubernetesJobPastItsDeadline(t *testing.T) {
	fake := &fakeKube{reason: "DeadlineExceeded", exitCode: 137, stdout: "partial"}
	k := kubeFor(t, fake)
	result := runJob(k, codeJob{ID: 8, Language: "bash", Code: "sleep 999", Timeout: 5})
	if !result.TimedOut || result.ExitCode == nil || *result.ExitCode != timedOutCode || result.Stdout != "partial" {
		t.Fatalf("result: %+v", result)
	}
}

func TestKubernetesIsOnlyForThePool(t *testing.T) {
	if _, err := newSandbox(runnerOptions{Isolation: "kubernetes"}, false); err == nil {
		t.Fatal("kubernetes isolation allowed on a person's computer")
	}
	// The script never puts the job's code on its command line: it is a file from the ConfigMap.
	if script := jobScript("python", 1000); !strings.Contains(script, "python3 main.py 2>/tmp/.stderr") {
		t.Fatalf("script: %s", script)
	}
	for _, bad := range []runnerOptions{{Namespace: "Bad_NS"}, {RuntimeClass: "gvisor; rm"}} {
		if checkKubeNames(bad) == nil {
			t.Fatalf("accepted %+v", bad)
		}
	}
}
