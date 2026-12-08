# `kubbi` CLI Reference

KubbiAI ships a single-binary **Go CLI** (`kubbi`, source in `cli/`) for Linux, macOS, and Windows. It handles browser OIDC login with PKCE, native OS credential vault storage (`go-keyring`), streaming AI chat with inline write approvals, session management, diagnostics, and isolated local or Kubernetes code runners.

> **Two CLIs in this repository:**
> - **`kubbi`** (Go, `cli/`) — End-user CLI and isolated code runner (`login`, `chat`, `sessions`, `web`, `doctor`, `runner`, `logout`).
> - **`kubbiai`** (Python, `src/kubbiai/cli.py`) — Server and operator CLI (`api`, `gateway`, `migrate`, `gateway-migrate`, `tool-executor`, `sandbox`, `pi-runtime`, `init-demo`).

---

## Building & Packaging `kubbi`

Build locally (requires Go 1.26+):

```bash
make cli
# Output: .local/bin/kubbi
```

Or build directly with Go:

```bash
go -C cli build -o ../.local/bin/kubbi .
```

Cross-compile a static binary for Windows or Linux:

```bash
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go -C cli build -trimpath -ldflags "-s -w" -o ../.local/kubbi.exe .
CGO_ENABLED=0 GOOS=linux   GOARCH=amd64 go -C cli build -trimpath -ldflags "-s -w" -o ../.local/kubbi .
```

Build distributable ZIP archives (binary, dependency licenses, checksums) into `dist/cli/`:

```bash
uv run python scripts/package_cli.py --target linux-amd64
uv run python scripts/package_cli.py --target windows-amd64
```

---

## Configuration & Global Flags

After signing in, `kubbi` saves non-secret defaults (`server`, `workspace`, `demo`, `ca_file`) in your user config directory (`~/.config/kubbiai/config.json` on Linux, `0600` permissions). Access tickets are stored separately in the native OS keyring (never in `config.json`).

### Environment Variables

| Variable | Description |
| --- | --- |
| `KUBBIAI_CONFIG` | Override path to `config.json` |
| `KUBBIAI_SERVER` | Default HTTPS gateway origin (overridden by `--server`) |
| `KUBBIAI_WORKSPACE` | Default authorized workspace ID (overridden by `--workspace`) |

### Common Flags

| Flag | Description |
| --- | --- |
| `--server <url>` | HTTPS origin of the KubbiAI gateway (HTTP permitted only on loopback with `--demo`) |
| `--workspace <id>` | Authorized workspace ID (auto-selected when you have only one workspace) |
| `--ca-file <path>` | Additional custom PEM CA bundle for internal PKI |
| `--demo` | Allow HTTP loopback gateway (`http://127.0.0.1:8081`) for local demo mode |
| `--no-browser` | Print the login URL instead of automatically opening a browser |
| `--no-store` | Keep credentials in memory only (revoked automatically when the command exits) |

---

## Commands

```text
usage: kubbi [chat|login|logout|sessions|web|doctor|runner] [flags]
```

### `kubbi login` / `kubbi logout`

Authenticate with your KubbiAI gateway via browser OIDC + PKCE loopback handoff and store the opaque ticket in your OS credential vault:

```bash
kubbi login --server https://kubbiai.example.com
```

Headless/SSH login (prints URL to open on another device) or ephemeral session:

```bash
kubbi login --server https://kubbiai.example.com --no-browser --no-store
```

Sign out and revoke the local ticket:

```bash
kubbi logout --server https://kubbiai.example.com
```

---

### `kubbi chat`

Start a new interactive streaming conversation (or resume an existing session with `--session`):

```bash
kubbi chat --server https://kubbiai.example.com
kubbi chat --session ses_01JXYZ...
```

Inside an interactive `kubbi chat` session:
- Type any message and press Enter to stream the agent's response and tool output.
- Press `Ctrl+C` or type **`/interrupt`** to stop the current turn.
- Type **`/approvals`** to list pending write actions awaiting your decision.
- Type **`/approve <id>`** or **`/reject <id>`** to approve or reject a write action (uses your authenticated CLI ticket; the model cannot invoke this).
- Type **`/exit`** or **`/quit`** to leave the chat.

---

### `kubbi sessions`

List existing sessions in your authorized workspace (outputs `<session_id>\t<title>`):

```bash
kubbi sessions
```

---

### `kubbi web`

Open your authorized KubbiAI workspace directly in the default web browser:

```bash
kubbi web
```

---

### `kubbi doctor`

Verify authentication, gateway reachability, workspace binding, and runtime health:

```bash
kubbi doctor
```

---

### `kubbi runner`

Execute AI-generated Python and Bash scripts from Chat in an isolated sandbox. `kubbi runner` connects **outbound only** via long polling to the platform.

#### Personal Workstation Mode (Container Isolation)
Run jobs locally on your laptop using **Podman** or **Docker** (`--engine auto` detects automatically). Every job runs in a fresh container with `--network=none`, read-only rootfs, user `nobody`, dropped capabilities, and strict CPU/memory/PID caps. Bare host execution is never allowed for personal runners.

```bash
kubbi runner \
  --server https://kubbiai.example.com \
  --name my-workstation \
  --engine auto \
  --slots 2
```

#### Kubernetes Cluster Pool Mode
In Kubernetes (`deploy/code-runners/pool.yaml`), pass a pool token file generated by an admin (`--token-file`) so the runner authenticates without a user login:

```bash
kubbi runner \
  --server https://kubbiai.example.com \
  --token-file /run/secrets/code-runner/token \
  --isolation kubernetes \
  --k8s-namespace kubbiai-jobs \
  --image ghcr.io/<org>/kubbiai-sandbox:0.1.0 \
  --slots 8
```

Optional runner flags:
- `--runtime-class gvisor` — Run job pods under a hardened Kubernetes `RuntimeClass` (such as gVisor or Kata).
- `--warm-pool code-sandbox` — Claim pre-warmed single-use pods from an `agent-sandbox` `SandboxWarmPool` (`deploy/code-runners/warm-pool.yaml`) for sub-second startup.
- `--isolation process` — Available *only* with `--token-file` inside an already-sandboxed cluster pod.
- `--once` — Exit after completing one job (useful in tests or ephemeral workers).
- `--workspaces N` — Also serve up to N task workspaces at once for the item's AI ([design](task-workspaces.md); Kubernetes only, 0 = none).
- `--workspace-namespace kubbiai-workspaces` — Namespace for workspace pods (default: `--k8s-namespace`); see `deploy/code-runners/workspaces.yaml`.
- `--workspace-image`, `--egress-ca-configmap`, `--microvm-runtime-class` — The default workspace image, the ConfigMap with the egress proxy's CA (`ca.crt`), and the RuntimeClass for workspaces that need a container engine.

#### `kubbi sandbox-server` (Internal)
Used as the container entrypoint inside `SandboxWarmPool` pods (`kubbi sandbox-server --listen=:8888`). Accepts exactly one job from the cluster `code-runner` and refuses all subsequent requests before pod teardown.

#### `kubbi workspace-server` (Internal)
The entrypoint of task workspace pods (`kubbi workspace-server --root /workspace --listen :8889`). Serves the agent's tools (`exec`, `read`, `write`, `edit`, `glob`, `grep`, `changes`) to the cluster runner only, with a per-pod bearer token (`KUBBI_WORKSPACE_TOKEN`); every path stays inside the checkout, symbolic links included.

#### `kubbi egress-proxy` (Internal)
The task workspaces' only way out (`kubbi egress-proxy --token-file … --listen :3128`). Reads HTTPS with its own CA (`--egress-ca-cert`, `--egress-ca-key`) to apply each workspace's host, method and path rules from the platform, refuses private addresses, and reports blocked connections.

---

### `kubbi version`

Print the CLI version:

```bash
kubbi --version
```

---

## Local Demo Example

With `make demo` running in terminal 1:

```bash
make cli
.local/bin/kubbi doctor   --server http://127.0.0.1:8081 --demo --no-store
.local/bin/kubbi sessions --server http://127.0.0.1:8081 --demo --no-store
.local/bin/kubbi chat     --server http://127.0.0.1:8081 --demo --no-store
```
