package main

// `--isolation kubernetes` (ADR 0016): the pool's runner does not run anyone's code. For each job it
// creates a pod of its own — no network at all (the NetworkPolicy for `code-job` pods denies every
// connection, DNS included), no service account token, non-root, read-only root, no capabilities,
// capped CPU, memory and disk, gVisor where the cluster has it (`--runtime-class gvisor`) — reads
// the pod's log back and deletes the pod. The program and the conversation's files go in through a
// ConfigMap; stderr and ./saida come back in the log after a marker only this job knows.

import (
	"archive/tar"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"
)

const (
	serviceAccount = "/var/run/secrets/kubernetes.io/serviceaccount"
	// Time for the scheduler and the image pull before the job's own time limit starts.
	podStartAllowance = 120 * time.Second
)

type kubeSandbox struct {
	API          string // https://host:port of the API server
	Namespace    string
	Token        func() (string, error)
	HTTP         *http.Client
	Image        string
	RuntimeClass string
	Instance     string
	Poll         time.Duration
}

var dnsLabel = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)

// checkKubeNames refuses a namespace or RuntimeClass that is not a Kubernetes name.
func checkKubeNames(opts runnerOptions) error {
	if opts.Namespace != "" && !dnsLabel.MatchString(opts.Namespace) {
		return errors.New("invalid --k8s-namespace")
	}
	if opts.RuntimeClass != "" && !dnsLabel.MatchString(opts.RuntimeClass) {
		return errors.New("invalid --runtime-class")
	}
	for flag, value := range map[string]string{
		"--workspace-namespace": opts.WorkspaceNamespace, "--microvm-runtime-class": opts.MicroVM,
		"--egress-ca-configmap": opts.EgressCA,
	} {
		if value != "" && !dnsLabel.MatchString(value) {
			return errors.New("invalid " + flag)
		}
	}
	return nil
}

func newKubeSandbox(opts runnerOptions) (sandbox, error) {
	if err := checkKubeNames(opts); err != nil {
		return nil, err
	}
	host, port := os.Getenv("KUBERNETES_SERVICE_HOST"), os.Getenv("KUBERNETES_SERVICE_PORT")
	if host == "" || port == "" {
		return nil, errors.New("--isolation kubernetes must run inside a Kubernetes cluster pod")
	}
	ca, err := os.ReadFile(serviceAccount + "/ca.crt")
	if err != nil {
		return nil, errors.New("cluster CA certificate not found")
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		return nil, errors.New("invalid cluster CA certificate")
	}
	namespace := opts.Namespace
	if namespace == "" {
		raw, err := os.ReadFile(serviceAccount + "/namespace")
		if err != nil {
			return nil, errors.New("specify --k8s-namespace")
		}
		namespace = strings.TrimSpace(string(raw))
	}
	image := opts.Image
	if image == "" {
		image = defaultImage
	}
	return &kubeSandbox{
		API:       "https://" + host + ":" + port,
		Namespace: namespace,
		Token: func() (string, error) {
			// Re-read each time: the kubelet rotates projected tokens.
			raw, err := os.ReadFile(serviceAccount + "/token")
			return strings.TrimSpace(string(raw)), err
		},
		HTTP: &http.Client{Timeout: 30 * time.Second, Transport: &http.Transport{
			TLSClientConfig: &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}}},
		Image: image, RuntimeClass: opts.RuntimeClass, Instance: instanceName(), Poll: time.Second,
	}, nil
}

func (k *kubeSandbox) Isolation() string { return "kubernetes" }
func (k *kubeSandbox) Runtime() string {
	if k.RuntimeClass != "" {
		return "kubernetes " + k.RuntimeClass
	}
	return "kubernetes"
}

// Prepare checks the runner may manage job pods and removes what a previous run of this runner left.
func (k *kubeSandbox) Prepare(ctx context.Context, _ io.Writer) error {
	selector := url.QueryEscape("kubbiai/runner=" + k.Instance)
	for _, kind := range []string{"pods", "configmaps"} {
		if _, err := k.call(ctx, "DELETE", "/api/v1/namespaces/"+k.Namespace+"/"+kind+"?labelSelector="+selector, nil); err != nil {
			return fmt.Errorf("missing permission to manage %s in %s: %w", kind, k.Namespace, err)
		}
	}
	return nil
}

func (k *kubeSandbox) Cleanup(dir string) { _ = os.RemoveAll(dir) }

func (k *kubeSandbox) call(ctx context.Context, method, path string, body any) ([]byte, error) {
	var payload io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return nil, err
		}
		payload = bytes.NewReader(raw)
	}
	token, err := k.Token()
	if err != nil {
		return nil, errors.New("service account token not found")
	}
	req, err := http.NewRequestWithContext(ctx, method, k.API+path, payload)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := k.HTTP.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 8_000_000))
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return raw, fmt.Errorf("Kubernetes API returned HTTP %d", resp.StatusCode)
	}
	return raw, nil
}

func randomHex(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

// jobScript copies the job in, runs it with stderr captured separately, then prints stderr and
// ./saida (a base64-encoded tar archive) after a per-job marker so the pod log carries everything.
func jobScript(language string, stderrBytes int) string {
	program := strings.Join(programArgs(language), " ")
	return "mkdir -p /work/dados /work/saida && cp -L /job/main.* /work/ && " +
		"(cp -L /job/dados/* /work/dados/ 2>/dev/null || true) && cd /work && " +
		program + " 2>/tmp/.stderr; rc=$?; " +
		`printf '\n%s-ERR\n' "$KUBBIAI_MARKER"; head -c ` + strconv.Itoa(stderrBytes) + " /tmp/.stderr; " +
		`printf '\n%s-OUT\n' "$KUBBIAI_MARKER"; tar -C saida -cf - . 2>/dev/null | base64 | tr -d '\n'; ` +
		`printf '\n%s-END\n' "$KUBBIAI_MARKER"; exit $rc`
}

func (k *kubeSandbox) podSpec(name, mark, image string, job codeJob, items []map[string]string) map[string]any {
	labels := map[string]string{
		"app.kubernetes.io/name": "code-job", "app.kubernetes.io/part-of": "kubbiai", "kubbiai/runner": k.Instance,
	}
	spec := map[string]any{
		"restartPolicy":                 "Never",
		"automountServiceAccountToken":  false,
		"enableServiceLinks":            false,
		"activeDeadlineSeconds":         int(jobTimeout(job).Seconds()),
		"terminationGracePeriodSeconds": 0,
		"securityContext": map[string]any{
			"runAsNonRoot": true, "runAsUser": 65534, "runAsGroup": 65534, "fsGroup": 65534,
			"seccompProfile": map[string]string{"type": "RuntimeDefault"},
		},
		"containers": []any{map[string]any{
			"name": "job", "image": image, "imagePullPolicy": "IfNotPresent",
			"command":    []string{"sh", "-c", jobScript(job.Language, outputLimit(job))},
			"workingDir": "/work",
			"env": []map[string]string{
				{"name": "HOME", "value": "/tmp"}, {"name": "MPLCONFIGDIR", "value": "/tmp"},
				{"name": "PYTHONDONTWRITEBYTECODE", "value": "1"}, {"name": "KUBBIAI_MARKER", "value": mark},
			},
			"securityContext": map[string]any{
				"allowPrivilegeEscalation": false, "readOnlyRootFilesystem": true, "privileged": false,
				"capabilities": map[string]any{"drop": []string{"ALL"}},
			},
			"resources": map[string]any{
				"requests": map[string]string{"cpu": "100m", "memory": "128Mi"},
				"limits":   map[string]string{"cpu": "1", "memory": "512Mi", "ephemeral-storage": "256Mi"},
			},
			"volumeMounts": []map[string]any{
				{"name": "job", "mountPath": "/job", "readOnly": true},
				{"name": "work", "mountPath": "/work"},
				{"name": "tmp", "mountPath": "/tmp"},
			},
		}},
		"volumes": []any{
			map[string]any{"name": "job", "configMap": map[string]any{"name": name, "items": items}},
			map[string]any{"name": "work", "emptyDir": map[string]string{"sizeLimit": "256Mi"}},
			map[string]any{"name": "tmp", "emptyDir": map[string]string{"medium": "Memory", "sizeLimit": "64Mi"}},
		},
	}
	if k.RuntimeClass != "" {
		spec["runtimeClassName"] = k.RuntimeClass
	}
	return map[string]any{
		"apiVersion": "v1", "kind": "Pod",
		"metadata": map[string]any{"name": name, "labels": labels},
		"spec":     spec,
	}
}

type podState struct {
	Status struct {
		Phase             string `json:"phase"`
		Reason            string `json:"reason"`
		ContainerStatuses []struct {
			State struct {
				Terminated *struct {
					ExitCode int    `json:"exitCode"`
					Reason   string `json:"reason"`
				} `json:"terminated"`
			} `json:"state"`
		} `json:"containerStatuses"`
	} `json:"status"`
}

func (k *kubeSandbox) Run(job codeJob, _ string) codeResult {
	image := k.Image
	if job.Image != "" {
		image = job.Image
	}
	if !imageRef.MatchString(image) {
		return codeResult{Error: "image_unavailable"}
	}
	name := "kubbiai-job-" + strconv.FormatInt(job.ID, 10) + "-" + randomHex(4)
	mark := "KUBBIAI-JOB-" + randomHex(12)
	program := "main.py"
	if job.Language == "bash" {
		program = "main.sh"
	}
	data := map[string]string{program: job.Code}
	items := []map[string]string{{"key": program, "path": program}}
	for _, input := range job.Inputs {
		if !inputName.MatchString(input.Name) {
			return codeResult{Error: "invalid_input"}
		}
		key := "dados." + input.Name
		data[key] = input.Content
		items = append(items, map[string]string{"key": key, "path": "dados/" + input.Name})
	}
	labels := map[string]string{"app.kubernetes.io/name": "code-job-input", "kubbiai/runner": k.Instance}
	ctx := context.Background()
	base := "/api/v1/namespaces/" + k.Namespace
	started := time.Now()
	if _, err := k.call(ctx, "POST", base+"/configmaps", map[string]any{
		"apiVersion": "v1", "kind": "ConfigMap", "metadata": map[string]any{"name": name, "labels": labels}, "data": data,
	}); err != nil {
		return codeResult{Error: "cluster_rejected"}
	}
	defer func() {
		cleanup, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		_, _ = k.call(cleanup, "DELETE", base+"/pods/"+name+"?gracePeriodSeconds=0", nil)
		_, _ = k.call(cleanup, "DELETE", base+"/configmaps/"+name, nil)
	}()
	if _, err := k.call(ctx, "POST", base+"/pods", k.podSpec(name, mark, image, job, items)); err != nil {
		return codeResult{Error: "cluster_rejected"}
	}
	deadline := time.Now().Add(jobTimeout(job) + podStartAllowance)
	var state podState
	for {
		raw, err := k.call(ctx, "GET", base+"/pods/"+name, nil)
		if err == nil && json.Unmarshal(raw, &state) == nil &&
			(state.Status.Phase == "Succeeded" || state.Status.Phase == "Failed") {
			break
		}
		if time.Now().After(deadline) {
			return codeResult{Error: "pod_timed_out", DurationMS: time.Since(started).Milliseconds()}
		}
		time.Sleep(k.Poll)
	}
	limit := outputLimit(job)*2 + job.Files.Bytes*4/3 + 4096
	if limit < 200_000 {
		limit = 200_000
	}
	logs, _ := k.call(ctx, "GET", base+"/pods/"+name+"/log?container=job&limitBytes="+strconv.Itoa(limit), nil)
	result := parseJobLog(string(logs), mark, job)
	result.DurationMS = time.Since(started).Milliseconds()
	code := 0
	if len(state.Status.ContainerStatuses) > 0 && state.Status.ContainerStatuses[0].State.Terminated != nil {
		code = state.Status.ContainerStatuses[0].State.Terminated.ExitCode
	}
	if state.Status.Reason == "DeadlineExceeded" {
		code = timedOutCode
		result.TimedOut = true
		result.Stderr += fmt.Sprintf("\n[timed out after %d s]", int(jobTimeout(job).Seconds()))
	}
	result.ExitCode = &code
	return result
}

// parseJobLog splits the pod's log at the job's markers: stdout, stderr, then ./saida as a tar.
func parseJobLog(logs, mark string, job codeJob) codeResult {
	errMark, outMark, endMark := "\n"+mark+"-ERR\n", "\n"+mark+"-OUT\n", "\n"+mark+"-END\n"
	at := strings.LastIndex(logs, errMark)
	if at < 0 {
		// Killed before the end (time limit): everything is stdout.
		stdout, _ := clipText(logs, outputLimit(job))
		return codeResult{Stdout: stdout}
	}
	stdout, cut := clipText(logs[:at], outputLimit(job))
	rest := logs[at+len(errMark):]
	stderr, archive := rest, ""
	if out := strings.LastIndex(rest, outMark); out >= 0 {
		stderr, archive = rest[:out], rest[out+len(outMark):]
		if end := strings.LastIndex(archive, endMark); end >= 0 {
			archive = archive[:end]
		}
	}
	result := codeResult{Stdout: stdout, Stderr: stderr}
	if cut {
		result.Stderr += "\n[output truncated]"
	}
	limit, total := job.Files.Max, job.Files.Bytes
	if limit <= 0 || limit > 8 {
		limit = 8
	}
	if total <= 0 || total > 2_000_000 {
		total = 2_000_000
	}
	files, notes := untarOutputs(strings.TrimSpace(archive), limit, total)
	result.Files = files
	for _, note := range notes {
		result.Stderr += "\n[" + note + "]"
	}
	return result
}

func clipText(text string, limit int) (string, bool) {
	if len(text) <= limit {
		return text, false
	}
	return text[:limit], true
}

// untarOutputs keeps regular files at the top level of ./saida (no links, no subdirectories).
func untarOutputs(encoded string, limit, total int) ([]outFile, []string) {
	if encoded == "" {
		return nil, nil
	}
	raw, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return nil, []string{"unreadable output files"}
	}
	reader := tar.NewReader(bytes.NewReader(raw))
	var files []outFile
	var notes []string
	used := 0
	for {
		header, err := reader.Next()
		if err != nil {
			break
		}
		name := strings.TrimPrefix(header.Name, "./")
		if header.Typeflag == tar.TypeDir && (name == "" || name == ".") {
			continue
		}
		if header.Typeflag != tar.TypeReg || strings.Contains(name, "/") || !outputName.MatchString(name) {
			notes = append(notes, "skipped file: "+safe(name))
			continue
		}
		if len(files) >= limit || used+int(header.Size) > total {
			notes = append(notes, "skipped file: "+name+" (limit)")
			continue
		}
		content, err := io.ReadAll(io.LimitReader(reader, header.Size))
		if err != nil {
			continue
		}
		used += len(content)
		files = append(files, outFile{Name: name, Content: content})
	}
	return files, notes
}
