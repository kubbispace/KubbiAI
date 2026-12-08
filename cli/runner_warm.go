package main

// `--warm-pool`: instead of a cold pod per job, the pool's runner claims a sandbox already started
// by the agent-sandbox controller (sigs.k8s.io/agent-sandbox) from a SandboxWarmPool via a
// SandboxClaim, sends the job to `kubbi sandbox-server` inside it, and deletes the claim. Each
// sandbox serves one job and is never reused; the pool starts a fresh one in its place. Sandbox
// pods have no egress and accept connections only from runners (NetworkPolicy in
// deploy/code-runners/warm-pool.yaml), with no service account token and no secrets.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"sync/atomic"
	"time"
)

const (
	sandboxPort = 8888
	claimsPath  = "/apis/extensions.agents.x-k8s.io/v1beta1/namespaces/"
	// A warm sandbox is ready at once; a cold one (empty pool) still has to start.
	claimAllowance = 90 * time.Second
	sandboxBody    = 4_000_000
)

// Ready=False reasons that waiting longer will not fix (as in agent-sandbox's Go SDK).
var terminalClaimReasons = map[string]bool{
	"TemplateNotFound": true, "WarmPoolNotFound": true, "InvalidMetadata": true, "ClaimExpired": true,
	"SandboxExpired": true, "InvalidConfiguration": true, "PodFailed": true, "PodSucceeded": true,
}

type warmSandbox struct {
	*kubeSandbox
	Pool string
	// Address turns the sandbox pod's IP into the server's base URL (tests point it elsewhere).
	Address func(ip string) string
	Jobs    *http.Client
}

func newWarmSandbox(opts runnerOptions) (sandbox, error) {
	if !dnsLabel.MatchString(opts.WarmPool) {
		return nil, errors.New("invalid --warm-pool")
	}
	kube, err := newKubeSandbox(opts)
	if err != nil {
		return nil, err
	}
	return &warmSandbox{
		kubeSandbox: kube.(*kubeSandbox), Pool: opts.WarmPool,
		Address: func(ip string) string { return "http://" + net.JoinHostPort(ip, strconv.Itoa(sandboxPort)) },
		// Straight to the pod: no proxy from the environment, no redirects.
		Jobs: &http.Client{Transport: &http.Transport{Proxy: nil, DisableKeepAlives: true},
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
	}, nil
}

func (w *warmSandbox) Runtime() string { return "kubernetes warm-pool " + w.Pool }

// Prepare checks that the warm pool exists and deletes claims left by a previous run of this runner.
func (w *warmSandbox) Prepare(ctx context.Context, out io.Writer) error {
	if err := w.kubeSandbox.Prepare(ctx, out); err != nil {
		return err
	}
	base := claimsPath + w.Namespace
	if _, err := w.call(ctx, "GET", base+"/sandboxwarmpools/"+w.Pool, nil); err != nil {
		return fmt.Errorf("warm pool %s not found in %s (is agent-sandbox installed?): %w", w.Pool, w.Namespace, err)
	}
	selector := url.QueryEscape("kubbiai/runner=" + w.Instance)
	if _, err := w.call(ctx, "DELETE", base+"/sandboxclaims?labelSelector="+selector, nil); err != nil {
		return fmt.Errorf("missing permission to manage sandboxclaims in %s: %w", w.Namespace, err)
	}
	return nil
}

type claimState struct {
	Status struct {
		Conditions []struct {
			Type   string `json:"type"`
			Status string `json:"status"`
			Reason string `json:"reason"`
		} `json:"conditions"`
		Sandbox struct {
			Name   string   `json:"name"`
			PodIPs []string `json:"podIPs"`
		} `json:"sandbox"`
	} `json:"status"`
}

// ready says whether the claim's sandbox can take the job, or why it never will.
func (c claimState) ready() (string, bool, string) {
	ready := false
	for _, cond := range c.Status.Conditions {
		if cond.Type != "Ready" {
			continue
		}
		if cond.Status == "False" && terminalClaimReasons[cond.Reason] {
			return "", false, cond.Reason
		}
		ready = cond.Status == "True"
	}
	if !ready || len(c.Status.Sandbox.PodIPs) == 0 {
		return "", false, ""
	}
	return c.Status.Sandbox.PodIPs[0], true, ""
}

func (w *warmSandbox) Run(job codeJob, dir string) codeResult {
	// The pool's image is the template's: a different approved image runs on a cold pod until the
	// template is updated.
	if job.Image != "" && job.Image != w.Image {
		return w.kubeSandbox.Run(job, dir)
	}
	started := time.Now()
	ctx := context.Background()
	base := claimsPath + w.Namespace + "/sandboxclaims"
	name := "kubbiai-job-" + strconv.FormatInt(job.ID, 10) + "-" + randomHex(4)
	// Expiry in case this runner dies mid-job: the controller deletes the sandbox anyway.
	expires := time.Now().Add(jobTimeout(job) + claimAllowance + time.Minute).UTC().Format(time.RFC3339)
	if _, err := w.call(ctx, "POST", base, map[string]any{
		"apiVersion": "extensions.agents.x-k8s.io/v1beta1", "kind": "SandboxClaim",
		"metadata": map[string]any{"name": name, "labels": map[string]string{
			"app.kubernetes.io/name": "code-job", "app.kubernetes.io/part-of": "kubbiai", "kubbiai/runner": w.Instance,
		}},
		"spec": map[string]any{
			"warmPoolRef": map[string]string{"name": w.Pool},
			"lifecycle":   map[string]string{"shutdownTime": expires, "shutdownPolicy": "Delete"},
		},
	}); err != nil {
		return codeResult{Error: "cluster_rejected"}
	}
	defer func() {
		cleanup, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		_, _ = w.call(cleanup, "DELETE", base+"/"+name, nil)
	}()
	deadline := time.Now().Add(claimAllowance)
	var ip string
	for {
		var state claimState
		raw, err := w.call(ctx, "GET", base+"/"+name, nil)
		if err == nil && json.Unmarshal(raw, &state) == nil {
			found, ok, failed := state.ready()
			if failed != "" {
				return codeResult{Error: "sandbox_failed", Stderr: "[sandbox: " + safe(failed) + "]"}
			}
			if ok {
				ip = found
				break
			}
		}
		if time.Now().After(deadline) {
			return codeResult{Error: "sandbox_unavailable", DurationMS: time.Since(started).Milliseconds()}
		}
		time.Sleep(w.Poll)
	}
	result := w.send(ctx, ip, job)
	result.DurationMS = time.Since(started).Milliseconds()
	return result
}

// send hands the job to the sandbox server and validates what comes back: the job code shares the
// pod with the server, so the answer is held to the same limits as any other result.
func (w *warmSandbox) send(ctx context.Context, ip string, job codeJob) codeResult {
	parsed := net.ParseIP(ip)
	if parsed == nil {
		return codeResult{Error: "sandbox_failed"}
	}
	body, err := json.Marshal(job)
	if err != nil {
		return codeResult{Error: "invalid_input"}
	}
	ctx, cancel := context.WithTimeout(ctx, jobTimeout(job)+30*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, "POST", w.Address(parsed.String())+"/job", bytes.NewReader(body))
	if err != nil {
		return codeResult{Error: "sandbox_failed"}
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := w.Jobs.Do(req)
	if err != nil {
		return codeResult{Error: "sandbox_no_response"}
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return codeResult{Error: "sandbox_rejected"}
	}
	var result codeResult
	if err := json.NewDecoder(io.LimitReader(resp.Body, sandboxBody)).Decode(&result); err != nil {
		return codeResult{Error: "sandbox_no_response"}
	}
	return checkedResult(result, job)
}

// checkedResult enforces job output limits on an answer returned from inside a sandbox.
func checkedResult(result codeResult, job codeJob) codeResult {
	var cut bool
	result.Stdout, cut = clipText(result.Stdout, outputLimit(job))
	result.Stderr, _ = clipText(result.Stderr, outputLimit(job))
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
	var files []outFile
	used := 0
	for _, file := range result.Files {
		if !outputName.MatchString(file.Name) || len(files) >= limit || used+len(file.Content) > total {
			result.Stderr += "\n[skipped file: " + safe(file.Name) + "]"
			continue
		}
		used += len(file.Content)
		files = append(files, file)
	}
	result.Files = files
	if result.ExitCode == nil && result.Error == "" {
		result.Error = "sandbox_no_response"
	}
	result.Error = safe(result.Error)
	return result
}

// serveSandbox implements `kubbi sandbox-server`, the process inside each warm sandbox: it runs ONE
// job (as a process inside this pod) and refuses everything after, so jobs never share a pod.
// Readiness turns false once used; the runner deletes the claim immediately afterward.
func serveSandbox(ctx context.Context, addr string, out io.Writer) error {
	sb, err := newProcessSandbox()
	if err != nil {
		return err
	}
	server := &http.Server{Addr: addr, Handler: sandboxHandler(sb, out), ReadHeaderTimeout: 10 * time.Second}
	go func() {
		<-ctx.Done()
		_ = server.Close()
	}()
	fmt.Fprintf(out, "sandbox-server listening on %s (single job)\n", addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}

func sandboxHandler(sb sandbox, out io.Writer) http.Handler {
	var used atomic.Bool
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		if used.Load() {
			http.Error(w, "used", http.StatusServiceUnavailable)
			return
		}
		_, _ = w.Write([]byte("ok"))
	})
	mux.HandleFunc("POST /job", func(w http.ResponseWriter, r *http.Request) {
		if !used.CompareAndSwap(false, true) {
			http.Error(w, "used", http.StatusConflict)
			return
		}
		var job codeJob
		if err := json.NewDecoder(io.LimitReader(r.Body, sandboxBody)).Decode(&job); err != nil {
			http.Error(w, "invalid job", http.StatusBadRequest)
			return
		}
		fmt.Fprintf(out, "job %d · %s\n", job.ID, job.Language)
		result := runJob(sb, job)
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(result)
	})
	return mux
}
