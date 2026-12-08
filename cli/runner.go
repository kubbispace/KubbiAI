package main

// `kubbi runner`: executes AI-generated code on this machine or in a Kubernetes cluster pool.
// It only connects outward: it long-polls the platform for work, runs each job, and reports the
// result back. On a personal machine every job runs in a container (podman or docker) without
// network access, read-only rootfs, as nobody, with all capabilities dropped and capped memory,
// CPU, and PIDs; the platform rejects any personal runner attempting bare execution.
// `--isolation process` is reserved for cluster pool pods (`--token-file`), where the pod itself
// provides the sandbox.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	defaultImage  = "docker.io/library/python:3.14-slim"
	claimTimeout  = 40 * time.Second
	reportRetries = 3
	timedOutCode  = 124
)

var (
	inputName       = regexp.MustCompile(`^[A-Za-z0-9_-]{1,60}\.json$`)
	outputName      = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$`)
	imageRef        = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]*(:[0-9]+)?(/[a-z0-9._-]+)*(:[A-Za-z0-9._-]{1,128})?(@sha256:[a-f0-9]{64})?$`)
	runnerName      = regexp.MustCompile(`[^A-Za-z0-9 ._@()-]`)
	runnerText      = regexp.MustCompile(`[^A-Za-z0-9 ._:/()+-]`)
	errTokenInvalid = errors.New("runner token is invalid or has been revoked")
)

type runnerOptions struct {
	TokenFile    string
	Name         string
	Engine       string
	Image        string
	Isolation    string
	Slots        int
	Once         bool
	Namespace    string // kubernetes: where the job pods go (default: the runner pod's)
	RuntimeClass string // kubernetes: gvisor, kata… where the cluster has it
	WarmPool     string // kubernetes: agent-sandbox SandboxWarmPool to claim sandboxes from
	// Task workspaces (docs/task-workspaces.md), kubernetes only: how many at once (0 = none), the
	// default workspace image, the egress CA ConfigMap and the RuntimeClass for container engines.
	Workspaces     int
	WorkspaceImage string
	EgressCA       string
	MicroVM        string
	// The namespace of workspace pods (default: the job pods'): their own quota and network rules.
	WorkspaceNamespace string
}

type jobInput struct {
	Name    string `json:"name"`
	Content string `json:"content"`
}

type codeJob struct {
	ID          int64      `json:"id"`
	Language    string     `json:"language"`
	Code        string     `json:"code"`
	Inputs      []jobInput `json:"inputs"`
	Timeout     int        `json:"timeout_seconds"`
	OutputBytes int        `json:"output_bytes"`
	// The admin's approved image (empty: this runner's own).
	Image string `json:"image"`
	Files struct {
		Max   int `json:"max"`
		Bytes int `json:"bytes"`
	} `json:"files"`
}

// outFile is a file the code left in ./saida.
type outFile struct {
	Name    string `json:"name"`
	Content []byte `json:"content"` // base64 in JSON
}

type codeResult struct {
	ExitCode   *int      `json:"exit_code"`
	Stdout     string    `json:"stdout"`
	Stderr     string    `json:"stderr"`
	DurationMS int64     `json:"duration_ms"`
	TimedOut   bool      `json:"timed_out"`
	Error      string    `json:"error,omitempty"`
	Files      []outFile `json:"files,omitempty"`
}

// sandbox runs one prepared job directory.
type sandbox interface {
	Isolation() string
	Runtime() string
	Prepare(ctx context.Context, out io.Writer) error
	Run(job codeJob, dir string) codeResult
	// Cleanup removes the job directory, files the sandbox's user created included.
	Cleanup(dir string)
}

/* ---------- Job directory ---------- */

// prepareJob writes the program and the conversation's earlier results (./dados) in a fresh
// directory the container user may write to; nothing else of this computer is mounted.
func prepareJob(job codeJob) (string, error) {
	if job.Language != "python" && job.Language != "bash" {
		return "", errors.New("unsupported language")
	}
	dir, err := os.MkdirTemp("", "kubbiai-job-")
	if err != nil {
		return "", err
	}
	fail := func(e error) (string, error) {
		_ = os.RemoveAll(dir)
		return "", e
	}
	// The container runs as nobody: the job directory (only this one) is writable by it.
	if err = os.Chmod(dir, 0o777); err != nil { // #nosec G302 -- private temp dir mounted into the sandbox
		return fail(err)
	}
	program := "main.py"
	if job.Language == "bash" {
		program = "main.sh"
	}
	if err = os.WriteFile(filepath.Join(dir, program), []byte(job.Code), 0o644); err != nil { // #nosec G306
		return fail(err)
	}
	data := filepath.Join(dir, "dados")
	if err = os.Mkdir(data, 0o755); err != nil { // #nosec G301
		return fail(err)
	}
	// ./saida: what the code leaves here goes back to the person (charts, CSV).
	if err = os.Mkdir(filepath.Join(dir, "saida"), 0o777); err != nil { // #nosec G301
		return fail(err)
	}
	if err = os.Chmod(filepath.Join(dir, "saida"), 0o777); err != nil { // #nosec G302 -- umask-proof
		return fail(err)
	}
	for _, input := range job.Inputs {
		if !inputName.MatchString(input.Name) {
			return fail(errors.New("invalid input filename"))
		}
		if err = os.WriteFile(filepath.Join(data, input.Name), []byte(input.Content), 0o644); err != nil { // #nosec G306
			return fail(err)
		}
	}
	return dir, nil
}

func programArgs(language string) []string {
	if language == "bash" {
		return []string{"bash", "main.sh"}
	}
	return []string{"python3", "main.py"}
}

/* ---------- Capped output ---------- */

type capped struct {
	buf   bytes.Buffer
	limit int
	cut   bool
}

func (c *capped) Write(p []byte) (int, error) {
	room := c.limit - c.buf.Len()
	if room <= 0 {
		c.cut = true
		return len(p), nil
	}
	if len(p) > room {
		c.buf.Write(p[:room])
		c.cut = true
		return len(p), nil
	}
	c.buf.Write(p)
	return len(p), nil
}

func outputLimit(job codeJob) int {
	if job.OutputBytes <= 0 || job.OutputBytes > 1_000_000 {
		return 64_000
	}
	return job.OutputBytes
}

func jobTimeout(job codeJob) time.Duration {
	seconds := job.Timeout
	if seconds < 5 || seconds > 300 {
		seconds = 60
	}
	return time.Duration(seconds) * time.Second
}

/* ---------- Container isolation ---------- */

type containerSandbox struct {
	Engine  string // absolute path of podman or docker
	Name    string // "podman" | "docker"
	Version string
	Image   string
	pulled  sync.Map
}

func findEngine(choice string) (string, string, error) {
	candidates := []string{"podman", "docker"}
	if choice != "" && choice != "auto" {
		if choice != "podman" && choice != "docker" {
			return "", "", errors.New("--engine must be podman, docker, or auto")
		}
		candidates = []string{choice}
	}
	for _, name := range candidates {
		if path, err := exec.LookPath(name); err == nil {
			return path, name, nil
		}
	}
	return "", "", errors.New("install podman (or docker): personal runners always execute code inside a container")
}

func (s *containerSandbox) Isolation() string { return "container" }
func (s *containerSandbox) Runtime() string {
	return strings.TrimSpace(runnerText.ReplaceAllString(s.Version, ""))
}

// Prepare checks the engine and pulls the image once, so no job waits for a download (and jobs run
// with --pull never).
func (s *containerSandbox) Prepare(ctx context.Context, out io.Writer) error {
	// #nosec G204 -- engine found on PATH by fixed name; fixed arguments.
	version, err := exec.CommandContext(ctx, s.Engine, "--version").Output()
	if err != nil {
		return fmt.Errorf("%s did not respond", s.Name)
	}
	s.Version = firstLine(string(version))
	return s.ensureImage(ctx, s.Image, out)
}

// ensureImage pulls an image once (outside any job's time limit): the operator's default at start,
// the admin's approved one on the first job that names it.
func (s *containerSandbox) ensureImage(ctx context.Context, image string, out io.Writer) error {
	if !imageRef.MatchString(image) {
		return fmt.Errorf("invalid image reference: %s", safe(image))
	}
	if _, ok := s.pulled.Load(image); ok {
		return nil
	}
	// #nosec G204 -- fixed arguments; the image matched imageRef (never a flag).
	if exec.CommandContext(ctx, s.Engine, "image", "inspect", image).Run() != nil {
		fmt.Fprintf(out, "Pulling image %s (once)…\n", safe(image))
		// #nosec G204 -- fixed arguments; the image matched imageRef (never a flag).
		pull := exec.CommandContext(ctx, s.Engine, "pull", image)
		pull.Stdout, pull.Stderr = out, out
		if err := pull.Run(); err != nil {
			return fmt.Errorf("could not pull image %s", image)
		}
	}
	s.pulled.Store(image, true)
	return nil
}

// containerArgs builds the container isolation flags for a personal runner job.
func containerArgs(name, dir, image, language string) []string {
	volume := dir + ":/work:rw"
	if runtime.GOOS == "linux" {
		volume += ",Z" // SELinux label private to this container
	}
	args := []string{
		"run", "--rm", "--name", name,
		"--network", "none",
		"--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
		"--user", "65534:65534",
		"--cap-drop", "ALL", "--security-opt", "no-new-privileges",
		"--pids-limit", "128", "--memory", "512m", "--cpus", "1",
		"--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1",
		"--workdir", "/work", "--volume", volume,
		"--pull", "never",
		image,
	}
	// Run the program, then relax permissions so the host user can read ./saida and remove the job dir.
	program := strings.Join(programArgs(language), " ")
	return append(args, "sh", "-c", program+"; rc=$?; chmod -R a+rwX /work 2>/dev/null; exit $rc")
}

func (s *containerSandbox) Run(job codeJob, dir string) codeResult {
	image := s.Image
	if job.Image != "" {
		image = job.Image
	}
	if err := s.ensureImage(context.Background(), image, io.Discard); err != nil {
		return codeResult{Error: "image_unavailable", Stderr: err.Error()}
	}
	name := "kubbiai-job-" + strconv.FormatInt(job.ID, 10) + "-" + randomString()[:8]
	// #nosec G204 -- engine path found on PATH; arguments built by containerArgs, no shell.
	cmd := exec.Command(s.Engine, containerArgs(name, dir, image, job.Language)...)
	return withOutputs(dir, job, execute(cmd, job, func() {
		// Killing the client does not stop the container: stop it by name.
		// #nosec G204 -- fixed arguments and the generated container name.
		_ = exec.Command(s.Engine, "kill", name).Run()
		// #nosec G204 -- fixed arguments and the generated container name.
		_ = exec.Command(s.Engine, "rm", "-f", name).Run()
	}))
}

// Cleanup removes the job directory; files left owned by the container user (e.g. after timeout)
// are opened up via a throwaway container running a fixed command.
func (s *containerSandbox) Cleanup(dir string) {
	if os.RemoveAll(dir) == nil {
		return
	}
	volume := dir + ":/work:rw"
	if runtime.GOOS == "linux" {
		volume += ",Z"
	}
	// #nosec G204 -- fixed command; the image matched imageRef; the job's code does not run here.
	_ = exec.Command(s.Engine, "run", "--rm", "--network", "none", "--user", "0:0", "--volume", volume,
		"--pull", "never", s.Image, "sh", "-c", "chmod -R a+rwX /work").Run()
	_ = os.RemoveAll(dir)
}

// withOutputs adds the files the code left in ./saida to its result.
func withOutputs(dir string, job codeJob, result codeResult) codeResult {
	limit, total := job.Files.Max, job.Files.Bytes
	if limit <= 0 || limit > 8 {
		limit = 8
	}
	if total <= 0 || total > 2_000_000 {
		total = 2_000_000
	}
	files, notes := readOutputs(filepath.Join(dir, "saida"), limit, total)
	result.Files = files
	for _, note := range notes {
		result.Stderr += "\n[" + note + "]"
	}
	return result
}

/* ---------- Running and timing out ---------- */

// execute runs cmd with the job's timeout; on timeout `stop` ends it and the exit code is 124
// (the agent-sandbox convention), with a note in stderr.
func execute(cmd *exec.Cmd, job codeJob, stop func()) codeResult {
	limit := outputLimit(job)
	stdout, stderr := &capped{limit: limit}, &capped{limit: limit}
	cmd.Stdout, cmd.Stderr = stdout, stderr
	started := time.Now()
	if err := cmd.Start(); err != nil {
		return codeResult{Error: "sandbox_unavailable", DurationMS: 0}
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	timeout := jobTimeout(job)
	var waitErr error
	timedOut := false
	select {
	case waitErr = <-done:
	case <-time.After(timeout):
		timedOut = true
		stop()
		select {
		case waitErr = <-done:
		case <-time.After(10 * time.Second):
			_ = cmd.Process.Kill()
			waitErr = <-done
		}
	}
	result := codeResult{Stdout: stdout.buf.String(), Stderr: stderr.buf.String(), DurationMS: time.Since(started).Milliseconds()}
	code := 0
	if timedOut {
		code = timedOutCode
		result.TimedOut = true
		result.Stderr += fmt.Sprintf("\n[timed out after %d s]", int(timeout.Seconds()))
	} else if waitErr != nil {
		var exit *exec.ExitError
		if !errors.As(waitErr, &exit) {
			return codeResult{Error: "sandbox_failed", Stderr: result.Stderr, DurationMS: result.DurationMS}
		}
		code = exit.ExitCode()
	}
	if stdout.cut || stderr.cut {
		result.Stderr += "\n[output truncated]"
	}
	result.ExitCode = &code
	return result
}

/* ---------- The platform ---------- */

type runnerClient struct {
	HTTP   *http.Client
	Origin string
	Token  string
	// This process among those sharing the token (the pool's pods): its own slots on the platform.
	Instance string
}

var instanceText = regexp.MustCompile(`[^A-Za-z0-9._-]`)

func instanceName() string {
	host, _ := os.Hostname()
	name := instanceText.ReplaceAllString(host, "")
	if len(name) > 80 {
		name = name[:80]
	}
	if name == "" {
		return "default"
	}
	return name
}

type platformError struct {
	Status int
	Code   string
}

func (e *platformError) Error() string {
	if e.Code != "" {
		return fmt.Sprintf("platform rejected request (%d %s)", e.Status, e.Code)
	}
	return fmt.Sprintf("platform returned HTTP %d", e.Status)
}

func (r *runnerClient) post(ctx context.Context, path string, body any) (*http.Response, error) {
	raw, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	// #nosec G704 -- the validated platform origin; redirects disabled by the client.
	req, err := http.NewRequestWithContext(ctx, "POST", r.Origin+path, bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+r.Token)
	req.Header.Set("Content-Type", "application/json")
	// #nosec G704 -- authenticated outbound request to the validated origin.
	return r.HTTP.Do(req)
}

func failure(resp *http.Response) error {
	var detail struct {
		Detail string `json:"detail"`
	}
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 10_000))
	_ = json.Unmarshal(raw, &detail)
	if resp.StatusCode == http.StatusUnauthorized {
		return errTokenInvalid
	}
	return &platformError{Status: resp.StatusCode, Code: safe(detail.Detail)}
}

// claim asks for one job; nil when none came during the long poll.
func (r *runnerClient) claim(ctx context.Context, sb sandbox, slots int) (*codeJob, error) {
	ctx, cancel := context.WithTimeout(ctx, claimTimeout)
	defer cancel()
	resp, err := r.post(ctx, "/kubbi/platform/code-runners/claim", map[string]any{
		"isolation": sb.Isolation(), "runtime": sb.Runtime(), "version": version, "slots": slots,
		"instance": r.Instance,
	})
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	switch {
	case resp.StatusCode == http.StatusNoContent:
		return nil, nil
	case resp.StatusCode != http.StatusOK:
		return nil, failure(resp)
	}
	var job codeJob
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 5_000_001))
	if err != nil || len(raw) > 5_000_000 || json.Unmarshal(raw, &job) != nil || job.ID <= 0 {
		return nil, errors.New("invalid job payload received from platform")
	}
	return &job, nil
}

func (r *runnerClient) report(job codeJob, result codeResult) error {
	var last error
	for attempt := 0; attempt < reportRetries; attempt++ {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		resp, err := r.post(ctx, "/kubbi/platform/code-runners/jobs/"+strconv.FormatInt(job.ID, 10), result)
		if err == nil {
			func() {
				defer resp.Body.Close()
				if resp.StatusCode >= 200 && resp.StatusCode < 300 {
					last = nil
				} else {
					last = failure(resp)
				}
			}()
			cancel()
			if last == nil || resp.StatusCode < 500 {
				return last
			}
		} else {
			cancel()
			last = err
		}
		time.Sleep(time.Duration(attempt+1) * time.Second)
	}
	return last
}

// runJob prepares, runs and cleans one job.
func runJob(sb sandbox, job codeJob) codeResult {
	dir, err := prepareJob(job)
	if err != nil {
		return codeResult{Error: "invalid_input", Stderr: err.Error()}
	}
	defer sb.Cleanup(dir)
	return sb.Run(job, dir)
}

// serve claims and runs jobs until ctx ends (Ctrl+C stops asking; the job in hand finishes).
func (r *runnerClient) serve(ctx context.Context, sb sandbox, opts runnerOptions, out io.Writer) error {
	var printing sync.Mutex
	log := func(format string, args ...any) {
		printing.Lock()
		defer printing.Unlock()
		fmt.Fprintf(out, time.Now().Format("15:04:05")+" "+format+"\n", args...)
	}
	slots := opts.Slots
	if slots < 1 || slots > 8 {
		slots = 1
	}
	errs := make(chan error, slots)
	var wg sync.WaitGroup
	for worker := 0; worker < slots; worker++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			wait := time.Second
			for ctx.Err() == nil {
				job, err := r.claim(ctx, sb, slots)
				if err != nil {
					var refused *platformError
					if errors.Is(err, errTokenInvalid) || errors.As(err, &refused) && refused.Status == http.StatusForbidden {
						errs <- err
						return
					}
					if ctx.Err() != nil {
						return
					}
					log("platform unreachable; retrying in %s", wait)
					time.Sleep(wait)
					if wait < 30*time.Second {
						wait *= 2
					}
					continue
				}
				wait = time.Second
				if job == nil {
					continue
				}
				result := runJob(sb, *job)
				exit := "—"
				if result.ExitCode != nil {
					exit = strconv.Itoa(*result.ExitCode)
				}
				if result.Error != "" {
					exit = result.Error
				}
				log("job %d · %s · exit %s · %.1f s", job.ID, job.Language, exit, float64(result.DurationMS)/1000)
				if err := r.report(*job, result); err != nil {
					log("could not report result for job %d: %s", job.ID, safe(err.Error()))
				}
				if opts.Once {
					errs <- nil
					return
				}
			}
		}()
	}
	go func() { wg.Wait(); close(errs) }()
	for err := range errs {
		return err
	}
	return nil
}

/* ---------- The command ---------- */

func defaultRunnerName() string {
	host, err := os.Hostname()
	if err != nil || host == "" {
		host = "my-computer"
	}
	name := strings.TrimSpace(runnerName.ReplaceAllString(host, ""))
	if len(name) > 80 {
		name = name[:80]
	}
	if name == "" {
		name = "my-computer"
	}
	return name
}

func firstLine(s string) string {
	line, _, _ := strings.Cut(strings.TrimSpace(s), "\n")
	return line
}

func newSandbox(opts runnerOptions, headless bool) (sandbox, error) {
	if opts.WarmPool != "" && opts.Isolation != "kubernetes" {
		return nil, errors.New("--warm-pool requires --isolation kubernetes")
	}
	switch opts.Isolation {
	case "", "container":
		path, name, err := findEngine(opts.Engine)
		if err != nil {
			return nil, err
		}
		image := opts.Image
		if image == "" {
			image = defaultImage
		}
		return &containerSandbox{Engine: path, Name: name, Image: image}, nil
	case "process":
		if !headless {
			// On a personal machine code never runs bare outside a container.
			return nil, errors.New("--isolation process is only allowed for the cluster pool (--token-file)")
		}
		return newProcessSandbox()
	case "kubernetes":
		if !headless {
			return nil, errors.New("--isolation kubernetes is only allowed for the cluster pool (--token-file)")
		}
		if opts.WarmPool != "" {
			return newWarmSandbox(opts)
		}
		return newKubeSandbox(opts)
	default:
		return nil, errors.New("--isolation must be container, process, or kubernetes")
	}
}

// personalToken returns this machine's runner token from the OS keyring, or registers it now using
// the user's session (the platform returns the token once; it stays inside the keyring).
func (c *client) personalToken(ctx context.Context, origin string, cred credential, name string, noStore bool) (string, error) {
	key := "runner|" + account(origin)
	if !noStore {
		if token, err := c.Vault.Get(key); err == nil && token != "" {
			return token, nil
		}
	}
	var created struct {
		Token string `json:"token"`
	}
	// Backend API expects kind="pessoal" for personal runners.
	err := c.request(ctx, "POST", origin+"/kubbi/platform/api/code/runners", cred.Token,
		map[string]string{"kind": "pessoal", "name": name}, &created)
	if err != nil {
		return "", fmt.Errorf("could not register this runner: %w", err)
	}
	if created.Token == "" {
		return "", errors.New("platform did not return a runner token")
	}
	if !noStore {
		if err := c.Vault.Set(key, created.Token); err != nil {
			return "", errors.New("could not save runner token in the system keyring")
		}
	}
	return created.Token, nil
}

func (c *client) forgetRunner(origin string) {
	_ = c.Vault.Delete("runner|" + account(origin))
}

func (c *client) runRunner(ctx context.Context, origin, token string, opts runnerOptions, headless bool) error {
	sb, err := newSandbox(opts, headless)
	if err != nil {
		return err
	}
	if err := sb.Prepare(ctx, c.Out); err != nil {
		return err
	}
	where := "this machine"
	if headless {
		// A token file belongs to the cluster pool, or a personal runner started headlessly.
		where = "cluster pool"
		if kind, e := c.runnerKind(ctx, origin, token); e == nil && kind == "pessoal" {
			where = "this machine"
		}
	}
	fmt.Fprintf(c.Out, "Runner %s ready for %s · %s · %s. Press Ctrl+C to stop.\n",
		safe(opts.Name), where, sb.Isolation(), safe(sb.Runtime()))
	ctx, stop := signal.NotifyContext(ctx, os.Interrupt, syscall.SIGTERM)
	defer stop()
	transport := c.HTTP.Transport
	runner := &runnerClient{
		HTTP: &http.Client{Transport: transport, Timeout: claimTimeout + 5*time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
		Origin: origin, Token: token, Instance: instanceName(),
	}
	if opts.Workspaces > 0 {
		kube, ok := sb.(*kubeSandbox)
		if warm, isWarm := sb.(*warmSandbox); isWarm {
			kube, ok = warm.kubeSandbox, true
		}
		if !ok {
			return errors.New("--workspaces needs --isolation kubernetes")
		}
		if opts.WorkspaceNamespace != "" && opts.WorkspaceNamespace != kube.Namespace {
			copied := *kube
			copied.Namespace = opts.WorkspaceNamespace
			kube = &copied
		}
		manager := &workspaceManager{
			kube: kube, origin: origin, token: token, platform: runner.HTTP, out: c.Out, poll: time.Second,
			jobs:  &http.Client{Transport: &http.Transport{Proxy: nil}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
			image: opts.WorkspaceImage, egressCA: opts.EgressCA, microVM: opts.MicroVM,
			slots:   make(chan struct{}, opts.Workspaces),
			address: func(ip string) string { return "http://" + net.JoinHostPort(ip, strconv.Itoa(workspacePort)) },
		}
		go func() {
			if e := manager.serve(ctx); e != nil {
				fmt.Fprintf(c.Out, "Workspaces stopped: %v\n", e)
			}
		}()
	}
	err = runner.serve(ctx, sb, opts, c.Out)
	var refused *platformError
	switch {
	case errors.Is(err, errTokenInvalid):
		return errTokenInvalid
	case errors.As(err, &refused) && refused.Code == "local_runners_disabled":
		return errors.New("personal runners have been disabled by the platform administrator")
	case errors.As(err, &refused) && refused.Code == "container_required":
		return errors.New("personal runners must execute code inside a container")
	}
	return err
}

// runnerKind asks the platform which runner kind owns this token (and validates it upfront).
func (c *client) runnerKind(ctx context.Context, origin, token string) (string, error) {
	var answer struct {
		Kind string `json:"kind"`
	}
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	// #nosec G704 -- the validated platform origin; fixed path.
	req, err := http.NewRequestWithContext(ctx, "GET", origin+"/kubbi/platform/code-runners/health", nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	// #nosec G704 -- authenticated outbound request to the validated origin.
	resp, err := c.HTTP.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusUnauthorized {
		return "", errTokenInvalid
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 10_000)).Decode(&answer) != nil {
		return "", errors.New("invalid response")
	}
	return answer.Kind, nil
}

func readTokenFile(path string) (string, error) {
	raw, err := os.ReadFile(path) // #nosec G304 -- the operator's own token file
	if err != nil {
		return "", errors.New("could not read --token-file")
	}
	token := strings.TrimSpace(string(raw))
	if token == "" {
		return "", errors.New("--token-file is empty")
	}
	return token, nil
}
