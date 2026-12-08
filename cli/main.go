package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"time"

	"github.com/zalando/go-keyring"
)

const version = "0.1.0"

type credential struct {
	Token     string  `json:"access_token"`
	Subject   string  `json:"subject"`
	Expires   float64 `json:"expires_at"`
	ephemeral bool
}
type config struct {
	Server    string `json:"server"`
	Workspace string `json:"workspace,omitempty"`
	Demo      bool   `json:"demo,omitempty"`
	CAFile    string `json:"ca_file,omitempty"`
}
type connection struct {
	credential
	Server    string `json:"server"`
	Workspace string `json:"workspace"`
	Directory string `json:"directory"`
	Version   string `json:"opencode_version"`
	Engine    string `json:"engine"`
}
type workspace struct {
	ID    string `json:"id"`
	Asset string `json:"asset_id"`
	URL   string `json:"url"`
}
type vault interface {
	Get(string) (string, error)
	Set(string, string) error
	Delete(string) error
}
type systemVault struct{}

func (systemVault) Get(account string) (string, error) { return keyring.Get("kubbiai", account) }
func (systemVault) Set(account, value string) error    { return keyring.Set("kubbiai", account, value) }
func (systemVault) Delete(account string) error        { return keyring.Delete("kubbiai", account) }

type client struct {
	HTTP       *http.Client
	Vault      vault
	Out        io.Writer
	Open       func(string) error
	ConfigPath string
}

func newClient() (*client, error) {
	path, err := os.UserConfigDir()
	if err != nil {
		return nil, err
	}
	configPath := filepath.Join(path, "kubbiai", "config.json")
	if custom := os.Getenv("KUBBIAI_CONFIG"); custom != "" {
		configPath, err = filepath.Abs(custom)
		if err != nil {
			return nil, err
		}
	}
	return &client{HTTP: &http.Client{Timeout: 20 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
		Vault: systemVault{}, Out: os.Stdout, Open: openBrowser, ConfigPath: configPath}, nil
}

func (c *client) request(ctx context.Context, method, endpoint, token string, body any, out any) error {
	var payload io.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return err
		}
		payload = bytes.NewReader(b)
	}
	// #nosec G704 -- Desktop client: endpoints come from validated operator/gateway origins, redirects disabled.
	req, err := http.NewRequestWithContext(ctx, method, endpoint, payload)
	if err != nil {
		return err
	}
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	req.Header.Set("Content-Type", "application/json")
	// #nosec G704 -- Authenticated outbound client request to the validated selected origin.
	resp, err := c.HTTP.Do(req)
	if err != nil {
		return errors.New("could not connect to the service")
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("service returned HTTP %d", resp.StatusCode)
	}
	if out == nil {
		return nil
	}
	limited := io.LimitReader(resp.Body, 2_000_001)
	raw, err := io.ReadAll(limited)
	if err != nil || len(raw) > 2_000_000 {
		return errors.New("invalid response")
	}
	if json.Unmarshal(raw, out) != nil {
		return errors.New("invalid response")
	}
	return nil
}

func validateServer(raw string, demo bool) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.Path != "" && u.Path != "/" {
		return "", errors.New("provide the HTTPS origin of the KubbiAI gateway")
	}
	local := u.Hostname() == "127.0.0.1" || u.Hostname() == "localhost" || u.Hostname() == "::1"
	if u.Scheme != "https" && !(demo && local && u.Scheme == "http") {
		return "", errors.New("HTTPS is required; --demo allows HTTP on loopback only")
	}
	return strings.TrimRight(u.String(), "/"), nil
}

func randomString() string {
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return base64.RawURLEncoding.EncodeToString(b)
}
func pkce(s string) string {
	sum := sha256.Sum256([]byte(s))
	return base64.RawURLEncoding.EncodeToString(sum[:])
}
func account(server string) string {
	sum := sha256.Sum256([]byte(server))
	return hex.EncodeToString(sum[:])
}
func safe(s string) string {
	return strings.Map(func(r rune) rune {
		if r == '\n' || r == '\t' || r >= 32 && (r < 127 || r > 159) {
			return r
		}
		return -1
	}, s)
}

func (c *client) readConfig() config {
	var conf config
	if raw, err := os.ReadFile(c.ConfigPath); err == nil {
		_ = json.Unmarshal(raw, &conf)
	}
	return conf
}
func (c *client) writeConfig(conf config) error {
	if err := os.MkdirAll(filepath.Dir(c.ConfigPath), 0700); err != nil {
		return err
	}
	raw, _ := json.MarshalIndent(conf, "", "  ")
	f, err := os.CreateTemp(filepath.Dir(c.ConfigPath), ".config-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if err = f.Chmod(0600); err == nil {
		_, err = f.Write(raw)
	}
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(f.Name(), c.ConfigPath)
}

func (c *client) authenticate(ctx context.Context, server string, noBrowser, noStore bool) (credential, error) {
	if !noStore {
		if raw, err := c.Vault.Get(account(server)); err == nil {
			var saved credential
			if json.Unmarshal([]byte(raw), &saved) == nil && saved.Expires > float64(time.Now().Unix()+30) {
				if c.request(ctx, "GET", server+"/kubbi/me", saved.Token, nil, &map[string]any{}) == nil {
					return saved, nil
				}
			}
		}
	}
	cred, err := c.login(ctx, server, noBrowser)
	if err != nil {
		return credential{}, err
	}
	if !noStore {
		// #nosec G117 -- Credential serialization is solely for the native OS vault, never config files or logs.
		raw, _ := json.Marshal(cred)
		if c.Vault.Set(account(server), string(raw)) != nil {
			fmt.Fprintln(c.Out, "System keyring unavailable; credentials will only be kept for this run.")
			cred.ephemeral = true
		}
	} else {
		cred.ephemeral = true
	}
	return cred, nil
}

func (c *client) connect(ctx context.Context, server string, cred credential, chosen string) (connection, error) {
	var list struct {
		Workspaces []workspace `json:"workspaces"`
	}
	if err := c.request(ctx, "GET", server+"/kubbi/workspaces", cred.Token, nil, &list); err != nil {
		return connection{}, err
	}
	if chosen == "" && len(list.Workspaces) == 1 {
		chosen = list.Workspaces[0].ID
	}
	found := false
	for _, w := range list.Workspaces {
		if w.ID == chosen {
			found = true
		}
	}
	if !found {
		for _, w := range list.Workspaces {
			fmt.Fprintf(c.Out, "%s — %s\n", safe(w.ID), safe(w.Asset))
		}
		return connection{}, errors.New("select an authorized workspace with --workspace")
	}
	var target connection
	err := c.request(ctx, "POST", server+"/kubbi/connect", cred.Token, map[string]string{"workspace": chosen}, &target)
	return target, err
}

func (c *client) run(ctx context.Context, args []string) error {
	if len(args) == 1 && (args[0] == "--version" || args[0] == "version") {
		fmt.Fprintln(c.Out, version)
		return nil
	}
	if len(args) == 0 || (len(args) == 1 && args[0] == "help") {
		return errors.New("usage: kubbi [chat|login|logout|sessions|web|doctor|runner] [flags]")
	}
	// Accept optional legacy "ai" prefix (e.g. `kubbi ai runner`).
	if args[0] == "ai" {
		args = args[1:]
	}
	command := "chat"
	if len(args) > 0 && !strings.HasPrefix(args[0], "-") {
		command = args[0]
		args = args[1:]
	}
	conf := c.readConfig()
	if managed := os.Getenv("KUBBIAI_SERVER"); managed != "" {
		conf.Server = managed
	}
	if managed := os.Getenv("KUBBIAI_WORKSPACE"); managed != "" {
		conf.Workspace = managed
	}
	fs := flag.NewFlagSet("kubbi", flag.ContinueOnError)
	fs.SetOutput(c.Out)
	server := fs.String("server", conf.Server, "HTTPS origin of the KubbiAI gateway")
	chosen := fs.String("workspace", conf.Workspace, "Authorized workspace ID")
	session := fs.String("session", "", "Session ID to resume")
	binary := fs.String("opencode", "", "Path to the approved OpenCode client binary")
	demo := fs.Bool("demo", conf.Demo, "Allow HTTP gateway on loopback only")
	noBrowser := fs.Bool("no-browser", false, "Print the sign-in link without opening a browser")
	noStore := fs.Bool("no-store", false, "Keep credentials in memory only")
	caFile := fs.String("ca-file", conf.CAFile, "Additional custom PEM CA bundle")
	// `runner`: runs chat code locally in a container, or in a Kubernetes cluster pool with --token-file.
	tokenFile := fs.String("token-file", "", "runner: path to cluster pool token file (no interactive login)")
	runnerNameFlag := fs.String("name", defaultRunnerName(), "runner: display name for this runner")
	engine := fs.String("engine", "auto", "runner: container engine (podman, docker, or auto)")
	image := fs.String("image", defaultImage, "runner: container image for code execution")
	isolation := fs.String("isolation", "container", "runner: isolation mode (container, or process/kubernetes in cluster)")
	slots := fs.Int("slots", 1, "runner: concurrent job slots (1 to 8)")
	once := fs.Bool("once", false, "runner: exit after executing one job")
	namespace := fs.String("k8s-namespace", "", "runner kubernetes: namespace for job pods")
	runtimeClass := fs.String("runtime-class", "", "runner kubernetes: RuntimeClass for job pods (e.g. gvisor)")
	warmPool := fs.String("warm-pool", "", "runner kubernetes: agent-sandbox SandboxWarmPool name")
	listen := fs.String("listen", ":8888", "sandbox-server/workspace-server: listen address")
	root := fs.String("root", "/workspace", "workspace-server: the repository checkout it serves")
	workspaces := fs.Int("workspaces", 0, "runner kubernetes: task workspaces at once (0 = none)")
	workspaceImage := fs.String("workspace-image", "ghcr.io/kubbispace/kubbiai-workspace:0.1.0", "runner kubernetes: default task workspace image")
	egressCA := fs.String("egress-ca-configmap", "kubbiai-egress-ca", "runner kubernetes: ConfigMap with the egress proxy CA (ca.crt)")
	microVM := fs.String("microvm-runtime-class", "", "runner kubernetes: RuntimeClass for workspaces that need a container engine (kata…)")
	workspaceNamespace := fs.String("workspace-namespace", "", "runner kubernetes: namespace for task workspace pods (default: --k8s-namespace)")
	caCert := fs.String("egress-ca-cert", "/run/egress-ca/tls.crt", "egress-proxy: PEM CA certificate workspaces trust")
	caKey := fs.String("egress-ca-key", "/run/egress-ca/tls.key", "egress-proxy: PEM ECDSA key of that CA")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return nil
		}
		return err
	}
	if fs.NArg() != 0 {
		return errors.New("unexpected positional arguments")
	}
	if !regexp.MustCompile(`^(chat|login|logout|sessions|web|doctor|runner|sandbox-server|workspace-server|egress-proxy)$`).MatchString(command) {
		return errors.New("unknown command; usage: kubbi [chat|login|logout|sessions|web|doctor|runner] [flags]")
	}
	if command == "sandbox-server" {
		// Inside a warm sandbox: no gateway, no login, serves a single job.
		return serveSandbox(ctx, *listen, c.Out)
	}
	if command == "workspace-server" {
		// Inside a task workspace pod: the agent's tools on the checkout (docs/task-workspaces.md).
		return serveWorkspace(ctx, *listen, *root, c.Out)
	}
	origin, err := validateServer(*server, *demo)
	if err != nil {
		return err
	}
	if *caFile != "" {
		roots, e := x509.SystemCertPool()
		if e != nil {
			roots = x509.NewCertPool()
		}
		pem, e := os.ReadFile(*caFile)
		if e != nil || !roots.AppendCertsFromPEM(pem) {
			return errors.New("invalid PEM CA file")
		}
		transport := http.DefaultTransport.(*http.Transport).Clone()
		transport.TLSClientConfig = &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}
		c.HTTP.Transport = transport
	}
	opts := runnerOptions{TokenFile: *tokenFile, Name: strings.TrimSpace(runnerName.ReplaceAllString(*runnerNameFlag, "")),
		Engine: *engine, Image: *image, Isolation: *isolation, Slots: *slots, Once: *once,
		Namespace: *namespace, RuntimeClass: *runtimeClass, WarmPool: *warmPool,
		Workspaces: *workspaces, WorkspaceImage: *workspaceImage, EgressCA: *egressCA, MicroVM: *microVM,
		WorkspaceNamespace: *workspaceNamespace}
	if command == "egress-proxy" {
		// The task workspaces' egress proxy (docs/task-workspaces.md §6): the cluster pool's token.
		token, e := readTokenFile(opts.TokenFile)
		if e != nil {
			return e
		}
		return serveEgressProxy(ctx, *listen, origin, token, *caCert, *caKey, c.HTTP, c.Out)
	}
	if command == "runner" && opts.TokenFile != "" {
		// Cluster pool runner: headless mode authenticated with an admin-issued token.
		token, e := readTokenFile(opts.TokenFile)
		if e != nil {
			return e
		}
		return c.runRunner(ctx, origin, token, opts, true)
	}
	if command == "logout" {
		defer c.Vault.Delete(account(origin))
		raw, _ := c.Vault.Get(account(origin))
		var cred credential
		_ = json.Unmarshal([]byte(raw), &cred)
		if cred.Token != "" {
			if err = c.request(ctx, "POST", origin+"/kubbi/logout", cred.Token, nil, nil); err != nil {
				return err
			}
		}
		fmt.Fprintln(c.Out, "Local session cleared.")
		return nil
	}
	cred, err := c.authenticate(ctx, origin, *noBrowser, *noStore)
	if err != nil {
		return err
	}
	if cred.ephemeral {
		defer c.revoke(origin, cred.Token)
	}
	if err = c.writeConfig(config{Server: origin, Workspace: *chosen, Demo: *demo, CAFile: *caFile}); err != nil {
		return errors.New("could not save configuration")
	}
	if command == "login" {
		fmt.Fprintln(c.Out, "Authenticated as "+safe(cred.Subject))
		return nil
	}
	if command == "runner" {
		if opts.Name == "" {
			return errors.New("invalid --name")
		}
		token, e := c.personalToken(ctx, origin, cred, opts.Name, *noStore)
		if e != nil {
			return e
		}
		e = c.runRunner(ctx, origin, token, opts, false)
		if errors.Is(e, errTokenInvalid) {
			// Revoked on the platform: forget it here so the next start registers again.
			c.forgetRunner(origin)
			return errors.New("this runner was revoked on the platform; run `kubbi runner` again")
		}
		return e
	}
	target, err := c.connect(ctx, origin, cred, *chosen)
	if err != nil {
		return err
	}
	defer c.revoke(origin, target.Token)
	target.Server, err = validateServer(target.Server, *demo)
	if err != nil {
		return err
	}
	switch command {
	case "web":
		return c.Open(target.Server)
	case "sessions":
		var sessions struct {
			Data []struct {
				ID    string `json:"id"`
				Title string `json:"title"`
			} `json:"data"`
		}
		if err = c.request(ctx, "GET", target.Server+"/api/session", target.Token, nil, &sessions); err != nil {
			return err
		}
		for _, item := range sessions.Data {
			fmt.Fprintf(c.Out, "%s\t%s\n", safe(item.ID), safe(item.Title))
		}
		return nil
	}
	if target.Engine == "pi" {
		if command == "doctor" {
			var info any
			if err := c.request(ctx, "GET", target.Server+"/api/info", target.Token, nil, &info); err != nil {
				return err
			}
			fmt.Fprintln(c.Out, "Identity and gateway OK. Pi Durable. Workspace "+safe(target.Workspace)+".")
			return nil
		}
		return c.piChat(ctx, target, *session, os.Stdin)
	}
	executable, err := findOpenCode(*binary)
	if err != nil {
		return err
	}
	// #nosec G204 -- Executable selected by the operator; fixed argv, no shell.
	probe := exec.CommandContext(ctx, executable, "--version")
	output, err := probe.Output()
	if err != nil {
		return errors.New("could not verify the OpenCode client binary")
	}
	if strings.TrimSpace(string(output)) != "opencode v"+target.Version {
		return errors.New("OpenCode client version does not match the gateway's approved version")
	}
	if command == "doctor" {
		for _, path := range []string{"/api/location", "/api/agent", "/api/model/default", "/api/vcs",
			"/api/integration", "/api/reference", "/api/shell", "/api/form", "/api/mcp", "/api/provider",
			"/api/command", "/api/skill", "/api/mcp/resource", "/api/experimental/migration/v1"} {
			var data any
			if err := c.request(ctx, "GET", target.Server+path, target.Token, nil, &data); err != nil {
				return fmt.Errorf("client catalog unavailable (%s): %w", path, err)
			}
		}
		fmt.Fprintf(c.Out, "Identity and gateway OK. OpenCode %s. Workspace %s.\n", safe(target.Version), safe(target.Workspace))
		return nil
	}
	if *session != "" && !regexp.MustCompile(`^[A-Za-z0-9_-]{1,160}$`).MatchString(*session) {
		return errors.New("invalid session ID")
	}
	childArgs := []string{"--server", target.Server}
	if *session != "" {
		childArgs = append(childArgs, "--session", *session)
	}
	// #nosec G204 -- Validated origin/session arguments to the operator-selected client, no shell.
	cmd := exec.Command(executable, childArgs...)
	cmd.Env = childEnvironment(os.Environ(), target.Token)
	managedConfig := filepath.Join(filepath.Dir(c.ConfigPath), "opencode")
	if err := os.MkdirAll(managedConfig, 0700); err != nil {
		return err
	}
	cmd.Env = append(cmd.Env, "OPENCODE_CONFIG_DIR="+managedConfig, "OPENCODE_CLIENT=KubbiAI")
	if *caFile != "" {
		absolute, e := filepath.Abs(*caFile)
		if e != nil {
			return e
		}
		cmd.Env = append(cmd.Env, "NODE_EXTRA_CA_CERTS="+absolute)
	}
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	return runTerminal(ctx, cmd)
}

func (c *client) revoke(origin, token string) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	_ = c.request(ctx, "POST", origin+"/kubbi/logout", token, nil, nil)
}

func childEnvironment(current []string, ticket string) []string {
	env := make([]string, 0, len(current))
	for _, v := range current {
		k, _, _ := strings.Cut(v, "=")
		allowed := map[string]bool{"PATH": true, "Path": true, "HOME": true, "USERPROFILE": true,
			"APPDATA": true, "LOCALAPPDATA": true, "SystemRoot": true, "SYSTEMROOT": true, "WINDIR": true,
			"COMSPEC": true, "TEMP": true, "TMP": true, "TERM": true, "COLORTERM": true, "LANG": true,
			"TERM_PROGRAM": true, "TERM_PROGRAM_VERSION": true, "WT_SESSION": true, "NO_COLOR": true}
		if allowed[k] || strings.HasPrefix(k, "LC_") || k == "HTTPS_PROXY" || k == "HTTP_PROXY" || k == "NO_PROXY" {
			env = append(env, v)
		}
	}
	return append(env, "OPENCODE_PASSWORD="+ticket, "OPENCODE_DISABLE_AUTOUPDATE=1")
}
func findOpenCode(given string) (string, error) {
	if given != "" {
		return filepath.Abs(given)
	}
	name := "opencode"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	if self, err := os.Executable(); err == nil {
		candidate := filepath.Join(filepath.Dir(self), name)
		if info, e := os.Stat(candidate); e == nil && !info.IsDir() {
			return candidate, nil
		}
	}
	found, err := exec.LookPath(name)
	if err != nil {
		return "", errors.New("OpenCode client not found; install the approved KubbiAI package")
	}
	return found, nil
}
func openBrowser(target string) error {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "windows":
		// #nosec G204 -- URL validated by login/origin checks; fixed OS handler, no command shell.
		cmd = exec.Command("rundll32.exe", "url.dll,FileProtocolHandler", target)
	case "darwin":
		// #nosec G204 -- URL validated by login/origin checks; fixed OS handler, no command shell.
		cmd = exec.Command("open", target)
	case "linux":
		// #nosec G204 -- URL validated by login/origin checks; fixed OS handler, no command shell.
		cmd = exec.Command("xdg-open", target)
	default:
		return errors.New("unsupported operating system")
	}
	if err := cmd.Start(); err != nil {
		return errors.New("open the link manually in your browser")
	}
	go func() { _ = cmd.Wait() }()
	return nil
}
func main() {
	c, err := newClient()
	if err == nil {
		err = c.run(context.Background(), os.Args[1:])
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error: "+safe(err.Error()))
		os.Exit(1)
	}
}
