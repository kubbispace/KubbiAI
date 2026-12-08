// Task workspaces (docs/task-workspaces.md): the cluster runner's side.
//
// The runner claims a workspace (outbound long poll), creates its Secret and Pod, waits until the
// clone and prepare init containers finished and the workspace server is ready, relays the agent's
// tool calls to the pod, and deletes everything when the platform closes the workspace. A periodic
// sweep deletes pods of workspaces the platform no longer lists (a runner that died mid-turn).
//
// The pod holds no model key and no GitHub token after the clone: the clone token lives only in the
// Secret the clone init container reads, and the Secret goes with the pod.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	workspacePort         = 8889
	workspacePrepareLimit = 45 * time.Minute
	workspaceSweepEvery   = time.Minute
	workspaceOrphanAge    = 2 * time.Minute
	workspaceLabel        = "kubbi.ai/workspace"
	workspaceHome         = "/home/kubbi"
)

type workspaceService struct {
	Name  string            `json:"name"`
	Image string            `json:"image"`
	Env   map[string]string `json:"env"`
	Ports []int             `json:"ports"`
}

type workspaceJob struct {
	ID              int                `json:"id"`
	Kind            string             `json:"kind"`
	Repo            string             `json:"repo"`
	Ref             string             `json:"ref"`
	Image           string             `json:"image"`
	CloneURL        string             `json:"clone_url"`
	CloneToken      string             `json:"clone_token"`
	Submodules      bool               `json:"submodules"`
	Prepare         string             `json:"prepare"`
	Services        []workspaceService `json:"services"`
	Resources       string             `json:"resources"`
	ContainerEngine bool               `json:"container_engine"`
	JavaTrustStore  bool               `json:"java_truststore"`
	Proxy           string             `json:"proxy"`
	ServerToken     string             `json:"server_token"`
	DeadlineSeconds int                `json:"deadline_seconds"`
}

type workspaceCall struct {
	CallID int            `json:"call_id"`
	Tool   string         `json:"tool"`
	Args   map[string]any `json:"args"`
	Close  bool           `json:"close"`
}

type workspaceManager struct {
	kube     *kubeSandbox
	origin   string
	token    string
	platform *http.Client // long polls to the platform
	jobs     *http.Client // calls to workspace pods (no proxy)
	image    string       // default workspace image
	egressCA string       // ConfigMap with the egress proxy's CA certificate (key ca.crt)
	microVM  string       // RuntimeClass for workspaces that need a container engine
	slots    chan struct{}
	address  func(ip string) string
	out      io.Writer
	poll     time.Duration
}

var workspaceResources = map[string]map[string]map[string]string{
	"small":  {"requests": {"cpu": "500m", "memory": "1Gi"}, "limits": {"cpu": "1", "memory": "2Gi", "ephemeral-storage": "10Gi"}},
	"medium": {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"cpu": "2", "memory": "4Gi", "ephemeral-storage": "20Gi"}},
	"large":  {"requests": {"cpu": "2", "memory": "4Gi"}, "limits": {"cpu": "4", "memory": "8Gi", "ephemeral-storage": "40Gi"}},
}

var workspaceDisk = map[string]string{"small": "8Gi", "medium": "16Gi", "large": "32Gi"}

func (w *workspaceManager) send(ctx context.Context, path string, body, out any) (int, error) {
	raw, _ := json.Marshal(body)
	// #nosec G704 -- the validated platform origin; fixed paths.
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, w.origin+path, bytes.NewReader(raw))
	if err != nil {
		return 0, err
	}
	req.Header.Set("Authorization", "Bearer "+w.token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := w.platform.Do(req)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusUnauthorized {
		return resp.StatusCode, errTokenInvalid
	}
	if resp.StatusCode == http.StatusOK && out != nil {
		return resp.StatusCode, json.NewDecoder(io.LimitReader(resp.Body, 16_000_000)).Decode(out)
	}
	return resp.StatusCode, nil
}

// serve claims workspaces while there is a free slot, until the context ends.
func (w *workspaceManager) serve(ctx context.Context) error {
	go w.sweepLoop(ctx)
	var running sync.WaitGroup
	defer running.Wait()
	for ctx.Err() == nil {
		select {
		case w.slots <- struct{}{}:
		case <-ctx.Done():
			return nil
		}
		var job workspaceJob
		status, err := w.send(ctx, "/kubbi/platform/code-runners/workspaces/claim", map[string]string{"isolation": "kubernetes", "instance": w.kube.Instance}, &job)
		if err != nil || status != http.StatusOK {
			<-w.slots
			if errors.Is(err, errTokenInvalid) {
				return err
			}
			if err != nil || status != http.StatusNoContent {
				sleep(ctx, w.poll*5)
			}
			continue
		}
		running.Add(1)
		go func() {
			defer running.Done()
			defer func() { <-w.slots }()
			w.handle(ctx, job)
		}()
	}
	return nil
}

func sleep(ctx context.Context, d time.Duration) {
	select {
	case <-ctx.Done():
	case <-time.After(d):
	}
}

func (w *workspaceManager) report(ctx context.Context, id int, state, reason, pod string) {
	body := map[string]string{"state": state}
	if reason != "" {
		body["error"] = reason
	}
	if pod != "" {
		body["pod"] = pod
	}
	_, _ = w.send(ctx, "/kubbi/platform/code-runners/workspaces/"+strconv.Itoa(id)+"/state", body, nil)
}

// handle runs one workspace from its pod's creation to its deletion.
func (w *workspaceManager) handle(ctx context.Context, job workspaceJob) {
	name := "kubbi-ws-" + strconv.Itoa(job.ID)
	// The pod's own lifetime is bounded by its deadline; cleanup gets its own short context.
	defer func() {
		cleanup, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		w.remove(cleanup, name)
	}()
	ip, err := w.start(ctx, name, job)
	if err != nil {
		w.report(ctx, job.ID, "failed", err.Error(), name)
		return
	}
	w.report(ctx, job.ID, "ready", "", name)
	w.relay(ctx, job, ip)
	cleanup, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	w.remove(cleanup, name)
	w.report(cleanup, job.ID, "closed", "", name)
}

func (w *workspaceManager) start(ctx context.Context, name string, job workspaceJob) (string, error) {
	if !dnsLabel.MatchString(name) || (job.Image != "" && !imageRef.MatchString(job.Image)) {
		return "", errors.New("invalid_workspace")
	}
	ns := "/api/v1/namespaces/" + w.kube.Namespace
	secret := map[string]any{
		"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
		"metadata": map[string]any{"name": name, "labels": w.labels(job.ID)},
		"stringData": map[string]string{
			"clone-token": job.CloneToken, "proxy": job.Proxy, "server-token": job.ServerToken, "prepare.sh": job.Prepare,
		},
	}
	if _, err := w.kube.call(ctx, "POST", ns+"/secrets", secret); err != nil {
		return "", fmt.Errorf("secret_failed: %w", err)
	}
	if _, err := w.kube.call(ctx, "POST", ns+"/pods", w.podSpec(name, job)); err != nil {
		return "", fmt.Errorf("pod_failed: %w", err)
	}
	limit := time.Now().Add(min(workspacePrepareLimit, time.Duration(max(job.DeadlineSeconds, 60))*time.Second))
	for time.Now().Before(limit) {
		raw, err := w.kube.call(ctx, "GET", ns+"/pods/"+name, nil)
		if err == nil {
			ip, failed, ready := podProgress(raw)
			if failed != "" {
				return "", errors.New(failed + w.tail(ctx, name, failed))
			}
			if ready {
				return ip, nil
			}
		}
		if ctx.Err() != nil {
			return "", ctx.Err()
		}
		sleep(ctx, w.poll)
	}
	return "", errors.New("prepare_timeout")
}

// podProgress reads a pod: its IP once the workspace server is ready, or which step failed.
func podProgress(raw []byte) (ip, failed string, ready bool) {
	var pod struct {
		Status struct {
			Phase string `json:"phase"`
			PodIP string `json:"podIP"`
			Init  []struct {
				Name  string `json:"name"`
				State struct {
					Terminated *struct {
						ExitCode int `json:"exitCode"`
					} `json:"terminated"`
				} `json:"state"`
			} `json:"initContainerStatuses"`
			Containers []struct {
				Name  string `json:"name"`
				Ready bool   `json:"ready"`
			} `json:"containerStatuses"`
		} `json:"status"`
	}
	if json.Unmarshal(raw, &pod) != nil {
		return "", "", false
	}
	for _, step := range pod.Status.Init {
		if step.State.Terminated != nil && step.State.Terminated.ExitCode != 0 {
			return "", step.Name, false
		}
	}
	if pod.Status.Phase == "Failed" {
		return "", "pod", false
	}
	for _, c := range pod.Status.Containers {
		if c.Name == "workspace" && c.Ready && pod.Status.PodIP != "" {
			return pod.Status.PodIP, "", true
		}
	}
	return "", "", false
}

// tail: the end of a failed step's log, so the agent and the people see why (bounded).
func (w *workspaceManager) tail(ctx context.Context, name, container string) string {
	raw, err := w.kube.call(ctx, "GET", "/api/v1/namespaces/"+w.kube.Namespace+"/pods/"+name+"/log?container="+url.QueryEscape(container)+"&tailLines=20", nil)
	if err != nil || len(raw) == 0 {
		return " failed"
	}
	text := strings.TrimSpace(string(raw))
	if len(text) > 400 {
		text = text[len(text)-400:]
	}
	return " failed: " + text
}

func (w *workspaceManager) relay(ctx context.Context, job workspaceJob, ip string) {
	base := w.address(ip)
	path := "/kubbi/platform/code-runners/workspaces/" + strconv.Itoa(job.ID) + "/calls/"
	for ctx.Err() == nil {
		var next workspaceCall
		status, err := w.send(ctx, path+"next", map[string]string{}, &next)
		if err != nil || status == http.StatusForbidden || status == http.StatusNotFound {
			if ctx.Err() == nil && (status == http.StatusForbidden || status == http.StatusNotFound) {
				return
			}
			sleep(ctx, w.poll*5)
			continue
		}
		if status == http.StatusNoContent {
			continue
		}
		if next.Close {
			return
		}
		result, failure := w.callPod(ctx, base, job.ServerToken, next)
		body := map[string]any{"result": result}
		if failure != "" {
			body["error"] = failure
		}
		_, _ = w.send(ctx, path+strconv.Itoa(next.CallID), body, nil)
	}
}

func (w *workspaceManager) callPod(ctx context.Context, base, token string, call workspaceCall) (map[string]any, string) {
	raw, _ := json.Marshal(call.Args)
	ctx, cancel := context.WithTimeout(ctx, 16*time.Minute)
	defer cancel()
	// #nosec G704 -- the workspace pod's own address from the Kubernetes API; fixed tool paths.
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/"+call.Tool, bytes.NewReader(raw))
	if err != nil {
		return nil, "invalid_call"
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := w.jobs.Do(req)
	if err != nil {
		return nil, "workspace_unreachable"
	}
	defer resp.Body.Close()
	var out map[string]any
	if err := json.NewDecoder(io.LimitReader(resp.Body, 12_000_000)).Decode(&out); err != nil {
		return nil, "invalid_answer"
	}
	if resp.StatusCode != http.StatusOK {
		message, _ := out["error"].(string)
		return nil, safe(message)
	}
	return out, ""
}

func (w *workspaceManager) remove(ctx context.Context, name string) {
	ns := "/api/v1/namespaces/" + w.kube.Namespace
	_, _ = w.kube.call(ctx, "DELETE", ns+"/pods/"+name+"?gracePeriodSeconds=0", nil)
	_, _ = w.kube.call(ctx, "DELETE", ns+"/secrets/"+name, nil)
}

func (w *workspaceManager) labels(id int) map[string]string {
	return map[string]string{
		"app.kubernetes.io/name": "kubbi-workspace", "app.kubernetes.io/part-of": "kubbiai",
		"kubbiai/runner": w.kube.Instance, workspaceLabel: strconv.Itoa(id),
	}
}

// sweepLoop deletes this runner's workspace pods the platform no longer lists.
func (w *workspaceManager) sweepLoop(ctx context.Context) {
	for {
		w.sweep(ctx)
		select {
		case <-ctx.Done():
			return
		case <-time.After(workspaceSweepEvery):
		}
	}
}

func (w *workspaceManager) sweep(ctx context.Context) {
	// #nosec G704 -- the validated platform origin; fixed path.
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, w.origin+"/kubbi/platform/code-runners/workspaces/owned", nil)
	if err != nil {
		return
	}
	req.Header.Set("Authorization", "Bearer "+w.token)
	resp, err := w.platform.Do(req)
	if err != nil {
		return
	}
	defer resp.Body.Close()
	var owned struct {
		Data []struct {
			ID int `json:"id"`
		} `json:"data"`
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 2_000_000)).Decode(&owned) != nil {
		return
	}
	keep := map[string]bool{}
	for _, item := range owned.Data {
		keep[strconv.Itoa(item.ID)] = true
	}
	selector := url.QueryEscape("app.kubernetes.io/name=kubbi-workspace,kubbiai/runner=" + w.kube.Instance)
	raw, err := w.kube.call(ctx, "GET", "/api/v1/namespaces/"+w.kube.Namespace+"/pods?labelSelector="+selector, nil)
	if err != nil {
		return
	}
	var pods struct {
		Items []struct {
			Metadata struct {
				Name              string            `json:"name"`
				Labels            map[string]string `json:"labels"`
				CreationTimestamp time.Time         `json:"creationTimestamp"`
			} `json:"metadata"`
		} `json:"items"`
	}
	if json.Unmarshal(raw, &pods) != nil {
		return
	}
	for _, pod := range pods.Items {
		if keep[pod.Metadata.Labels[workspaceLabel]] || time.Since(pod.Metadata.CreationTimestamp) < workspaceOrphanAge {
			continue
		}
		fmt.Fprintf(w.out, "Removing orphan workspace pod %s\n", safe(pod.Metadata.Name))
		w.remove(ctx, pod.Metadata.Name)
	}
}

const cloneScript = `set -euo pipefail
cat /etc/ssl/certs/ca-certificates.crt /run/egress-ca/ca.crt > "$HOME/ca-bundle.crt"
# The emptyDir mount point belongs to root (fsGroup sets only its group): git must trust it.
git config --global --add safe.directory /workspace
git config --global url."https://github.com/".insteadOf "git@github.com:"
auth="Authorization: Basic $(printf 'x-access-token:%s' "$CLONE_TOKEN" | base64 -w0)"
git -c http.extraHeader="$auth" clone --quiet --depth 1 --filter=blob:none --no-tags --branch "$CLONE_REF" "$CLONE_URL" /workspace
if [ "$SUBMODULES" = 1 ]; then
  git -C /workspace -c http.extraHeader="$auth" submodule update --quiet --init --recursive --depth 1
fi
git -C /workspace config user.name "KubbiAI agent"
git -C /workspace config user.email "agent@kubbi.invalid"
`

func (w *workspaceManager) podSpec(name string, job workspaceJob) map[string]any {
	image := job.Image
	if image == "" {
		image = w.image
	}
	size := job.Resources
	if _, ok := workspaceResources[size]; !ok {
		size = "medium"
	}
	secretEnv := func(env, key string) map[string]any {
		return map[string]any{"name": env, "valueFrom": map[string]any{"secretKeyRef": map[string]string{"name": name, "key": key}}}
	}
	bundle := workspaceHome + "/ca-bundle.crt"
	common := []map[string]any{
		{"name": "HOME", "value": workspaceHome},
		{"name": "PATH", "value": workspaceHome + "/.local/share/mise/shims:/usr/local/bin:/usr/bin:/bin"},
		secretEnv("HTTPS_PROXY", "proxy"), secretEnv("HTTP_PROXY", "proxy"),
		secretEnv("https_proxy", "proxy"), secretEnv("http_proxy", "proxy"),
		{"name": "NO_PROXY", "value": "localhost,127.0.0.1,::1"}, {"name": "no_proxy", "value": "localhost,127.0.0.1,::1"},
		{"name": "SSL_CERT_FILE", "value": bundle}, {"name": "REQUESTS_CA_BUNDLE", "value": bundle},
		{"name": "PIP_CERT", "value": bundle}, {"name": "CURL_CA_BUNDLE", "value": bundle},
		{"name": "GIT_SSL_CAINFO", "value": bundle}, {"name": "CARGO_HTTP_CAINFO", "value": bundle},
		{"name": "NODE_EXTRA_CA_CERTS", "value": "/run/egress-ca/ca.crt"}, {"name": "UV_NATIVE_TLS", "value": "true"},
		{"name": "MISE_YES", "value": "1"}, {"name": "MISE_IGNORED_CONFIG_PATHS", "value": "/workspace"},
		{"name": "CI", "value": "true"},
	}
	locked := map[string]any{
		"allowPrivilegeEscalation": false, "readOnlyRootFilesystem": true, "privileged": false,
		"capabilities": map[string]any{"drop": []string{"ALL"}},
	}
	mounts := []map[string]any{
		{"name": "workspace", "mountPath": "/workspace"},
		{"name": "home", "mountPath": workspaceHome},
		{"name": "tmp", "mountPath": "/tmp"},
		{"name": "egress-ca", "mountPath": "/run/egress-ca", "readOnly": true},
	}
	clone := map[string]any{
		"name": "clone", "image": image, "imagePullPolicy": "IfNotPresent",
		"command": []string{"bash", "-c", cloneScript},
		"env": append(append([]map[string]any{}, common...),
			secretEnv("CLONE_TOKEN", "clone-token"),
			map[string]any{"name": "CLONE_URL", "value": job.CloneURL},
			map[string]any{"name": "CLONE_REF", "value": job.Ref},
			map[string]any{"name": "SUBMODULES", "value": map[bool]string{true: "1", false: "0"}[job.Submodules]}),
		"securityContext": locked, "volumeMounts": mounts,
		"resources": workspaceResources["small"],
	}
	prepare := map[string]any{
		"name": "prepare", "image": image, "imagePullPolicy": "IfNotPresent",
		"command":    []string{"bash", "/run/kubbi/prepare.sh"},
		"workingDir": "/workspace",
		"env":        common, "securityContext": locked,
		"volumeMounts": append(append([]map[string]any{}, mounts...), map[string]any{"name": "kubbi", "mountPath": "/run/kubbi", "readOnly": true}),
		"resources":    workspaceResources[size],
	}
	// Java ignores SSL_CERT_FILE: the prepare step built a truststore with the egress CA.
	var javaEnv []map[string]any
	if job.JavaTrustStore {
		javaEnv = append(javaEnv, map[string]any{"name": "JAVA_TOOL_OPTIONS",
			"value": "-Djavax.net.ssl.trustStore=" + workspaceHome + "/.kubbi/cacerts -Djavax.net.ssl.trustStorePassword=changeit"})
	}
	server := map[string]any{
		"name": "workspace", "image": image, "imagePullPolicy": "IfNotPresent",
		"command":    []string{"kubbi", "workspace-server", "--root", "/workspace", "--listen", ":" + strconv.Itoa(workspacePort)},
		"workingDir": "/workspace",
		"env":        append(append(append([]map[string]any{}, common...), secretEnv("KUBBI_WORKSPACE_TOKEN", "server-token")), javaEnv...),
		"ports":      []map[string]any{{"name": "tools", "containerPort": workspacePort, "protocol": "TCP"}},
		"readinessProbe": map[string]any{
			"httpGet": map[string]any{"path": "/healthz", "port": workspacePort}, "periodSeconds": 2,
		},
		"securityContext": locked, "volumeMounts": mounts, "resources": workspaceResources[size],
	}
	containers := []any{server}
	for _, svc := range job.Services {
		if !dnsLabel.MatchString(svc.Name) || !imageRef.MatchString(svc.Image) {
			continue
		}
		env := []map[string]any{}
		for key, value := range svc.Env {
			env = append(env, map[string]any{"name": key, "value": value})
		}
		containers = append(containers, map[string]any{
			"name": "svc-" + svc.Name, "image": svc.Image, "imagePullPolicy": "IfNotPresent", "env": env,
			"securityContext": map[string]any{"allowPrivilegeEscalation": false, "capabilities": map[string]any{"drop": []string{"ALL"}}},
			"resources":       workspaceResources["small"],
			"volumeMounts":    []map[string]any{{"name": "tmp", "mountPath": "/tmp"}},
		})
	}
	spec := map[string]any{
		"restartPolicy":                 "Never",
		"automountServiceAccountToken":  false,
		"enableServiceLinks":            false,
		"activeDeadlineSeconds":         max(job.DeadlineSeconds, 60) + 600,
		"terminationGracePeriodSeconds": 0,
		"securityContext": map[string]any{
			"runAsNonRoot": true, "runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000,
			"seccompProfile": map[string]string{"type": "RuntimeDefault"},
		},
		"initContainers": []any{clone, prepare},
		"containers":     containers,
		"volumes": []any{
			map[string]any{"name": "workspace", "emptyDir": map[string]string{"sizeLimit": workspaceDisk[size]}},
			map[string]any{"name": "home", "emptyDir": map[string]string{"sizeLimit": workspaceDisk[size]}},
			map[string]any{"name": "tmp", "emptyDir": map[string]string{"sizeLimit": "2Gi"}},
			map[string]any{"name": "egress-ca", "configMap": map[string]any{"name": w.egressCA}},
			map[string]any{"name": "kubbi", "secret": map[string]any{
				"secretName": name, "defaultMode": 0o440, "items": []map[string]string{{"key": "prepare.sh", "path": "prepare.sh"}},
			}},
		},
	}
	runtime := w.kube.RuntimeClass
	if job.ContainerEngine && w.microVM != "" {
		runtime = w.microVM
	}
	if runtime != "" {
		spec["runtimeClassName"] = runtime
	}
	return map[string]any{
		"apiVersion": "v1", "kind": "Pod",
		"metadata": map[string]any{"name": name, "labels": w.labels(job.ID)},
		"spec":     spec,
	}
}
