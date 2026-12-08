# KubbiAI

**Open-source, Kubernetes-native AI agent and engineering/operations platform.**

KubbiAI combines a governed Tool Gateway, outward-polling Kubernetes cluster workers, user-owned skills with deterministic guardrails, a team work & AI pipeline, streaming Chat, opaque-origin HTML dashboards, and isolated Python/Bash code execution into a single modular monolith backed by PostgreSQL.

- **License:** Apache-2.0 (`LICENSE`)
- **Stack:** Python 3.12+ (FastAPI + SQLAlchemy), React 19 + TypeScript + Tailwind CSS v4 (English default, i18n with `en` & `pt-BR`), Node 24+ durable agent runtime (`agent-service`), Go 1.26+ user & code-runner CLI (`kubbi`), Kubernetes Helm charts (`deploy/helm/kubbiai`, `deploy/helm/kubbiai-gateway`).
- **Routes:** Web UI at `/kubbi/app`, Platform API at `/kubbi/platform/api`.

---

## Core Capabilities

### 1. Tool Gateway, Remote MCP Servers & Kubernetes Cluster Workers (`kubbiai tool-executor`)
Connect teams to operational tools through declarative YAML manifests (**Elastic Security / Elasticsearch**, **CrowdStrike Falcon**, **Cloudflare WAF**, **Palo Alto PAN-OS**, **Fortinet FortiGate**), custom **OpenAPI 3.x** specs, or **Remote MCP Servers (Streamable HTTP)**:
- **Governed Remote MCP Servers:** register personal, team, or organization Remote MCP endpoints (`POST /connectors/{id}/discover` via `initialize` + `tools/list`), with Fernet-encrypted credentials, HTTPS/SSRF validation, credential redaction, and safe-by-default classification (only `readOnlyHint: true` tools run directly; all other MCP tools require explicit human approval).
- **Fair queuing & priority lanes:** detections > human analysts > dashboard refreshes > AI agents (with a reserved anti-starvation slot for agents) and two-level stride scheduling across teams and users.
- **Rate limits & adaptive concurrency:** per-connector, per-team, and per-user caps plus an AIMD + Gradient2 adaptive ceiling that backs off immediately on `429`/`503`/timeouts and respects `Retry-After`.
- **Retries with idempotency:** read calls retry with jitter; write actions carry a stable `Idempotency-Key` and never replay blindly after an ambiguous timeout.
- **Strict human-in-the-loop (HITL) approvals:** every write action enters `pending_approval` and requires an explicit human decision — no model, MCP, or sandbox path can self-approve.
- **Stateless outward-polling workers:** deploy `kubbiai tool-executor` inside isolated Kubernetes zones or private datacenters. Workers initiate outbound HTTPS only, claim granted calls for their zone, and support hot token rotation with zero restarts.

### 2. User-Owned Skills & Curated Catalog
Every user manages their own active skill set (`My Skills`) alongside team and organization knowledge:
- **15 curated skills** (14 MIT-licensed adapted from [`affaan-m/ecc@4adeee6`](https://github.com/affaan-m/ecc) plus `meeting-to-spec`) covering guardrails, security review, OWASP perimeter auditing, MCP/supply-chain hygiene, verification loops, TDD, structured code review, search-first engineering, ADRs, PostgreSQL/REST/Docker patterns, operator approval loops, agent evaluations, and meeting-to-spec generation.
- **Per-user enable/pause & personal copies:** install catalog skills with one click, fork any visible team/org skill into an editable personal copy, or pause any skill for yourself without affecting teammates.
- **Deterministic content guardrails:** every skill and knowledge resource is scanned for secrets, hidden Unicode / Trojan Source Bidi controls, prompt-override directives, approval-bypass attempts, secret-exfiltration instructions, and remote pipe-to-shell commands.
- **Progressive loading in Chat:** only a compact `<active_skills>` index is injected into the prompt; the full Markdown body is loaded on demand via `read_skill`.

### 3. Work, Meetings & AI Pipeline
- Team spaces, Kanban boards, backlog, sprints, SLAs, intake forms, alert intake (OCSF Detection Findings), workflow automations, GitHub App PR automation, and per-item AI conversations backed by a transactional outbox.
- **Google Meet Recordings & Transcripts ([docs/meetings.md](docs/meetings.md)):** per-user least-privilege Google OAuth (`drive.meet.readonly`), native Google transcripts (zero audio CPU), optional BYO OpenAI-compatible audio transcription fallback, lightweight FFmpeg keyframe extraction (`-skip_frame nokey`), automatic Knowledge Library indexing, and read-only multimodal `inspect_meeting_frame` tool so Chat agents can visually inspect exact video timestamps (Figma, diagrams, screen shares).

### 4. Streaming Chat, Dashboards & Isolated Code Execution
- **Streaming Chat:** live SSE turns with scoped tool execution, library search, progressive skills, and inline write approval cards.
- **Isolated Code Runners:** execute AI-generated Python and Bash in zero-network, read-only, non-root sandboxes — either on a Kubernetes pool (cold pods or sub-second `sigs.k8s.io/agent-sandbox` warm pools) or locally on a user's workstation via `kubbi runner` (Podman/Docker).
- **Opaque-Origin HTML Dashboards:** AI-generated interactive dashboards rendered in a sandboxed iframe with an opaque origin and a network-blocking CSP (`connect-src 'none'`). Saved dashboards support team sharing, versioning, live refresh through the viewer's own tool permissions, and optional 90-day encrypted evidence snapshots.

### 5. Standard OIDC & Zero-Dependency Local Demo
- Works out of the box with any standard OIDC provider (**Keycloak**, **Google Workspace**, **Okta**, **Auth0**, **Microsoft Entra ID**, **Dex**) using Authorization Code + PKCE and per-request RS256 JWKS verification.
- Includes a zero-dependency synthetic demo mode (`make demo`) with loopback OIDC, synthetic models, and simulated connectors so you can explore the full platform locally in under a minute.

---

## Installation & Quickstart

Run `make help` anytime to list every available command. Choose the setup that fits your goal:

| Mode | Best for | Command | Requirements |
| --- | --- | --- | --- |
| **Local Demo** | Exploring the full UI & workflows in 2 minutes (5 personas, Cloudflare WAF, Remote MCP, SIEM/EDR) | `make setup && make demo && make demo-stack` | Python 3.12+ (`uv`), Node 24+, Go 1.26+ |
| **Local Kubernetes** | Testing real **PostgreSQL 19** (pgvector), **Dex OIDC (TLS)**, **Traefik Ingress**, **NetworkPolicies**, and both **Helm charts** locally | `make k8s-up` | Docker, `kubectl`, Python 3.12+ (`uv`) |
| **Production Kubernetes** | Deploying on EKS, GKE, AKS, or self-managed clusters with your own PostgreSQL & OIDC IdP | See [deploy/README.md](deploy/README.md) | Kubernetes 1.28+, Helm 3.14+, PostgreSQL 15+, OIDC IdP |

### Option 1 — Local Demo (Zero Kubernetes / Zero Docker)

```bash
git clone https://github.com/kubbispace/KubbiAI.git
cd KubbiAI
make setup
make demo
make demo-stack
```

`make demo` initializes the synthetic local database and keys, and `make demo-stack` launches the full stack (API, OIDC gateway, Web SPA, durable agent runtime, zone worker, and local synthetic identity provider). Once running:
1. Open **`http://127.0.0.1:8081/kubbi/app`** in your browser and sign in via the local synthetic identity provider (e.g. **Alice Chen** — admin, **Fernanda Lima** — PO, **Bob Silva** — Dev, **Diego Ferraz** — SecOps, **Rafael Tanaka** — SOC).
2. Explore **Chat**, **Work**, **My Skills** (14 curated skills), **Dashboards**, **Connectors** (pre-connected **Cloudflare WAF** + **KubbiAI SRE MCP Server**), and **Cluster Zones**.
3. Switch the UI language anytime between **English (`en`, default)** and **Portuguese (`pt-BR`)**.

To connect with the Go CLI in another terminal:

```bash
make cli
.local/bin/kubbi login --server http://127.0.0.1:8081 --demo --no-store
.local/bin/kubbi chat  --server http://127.0.0.1:8081 --demo --no-store
```

> **Note:** Demo mode uses synthetic credentials on loopback (`127.0.0.1`) only. Never expose `--demo` on a non-loopback network.

### Option 2 — Full Local Kubernetes Cluster (`make k8s-up`)

Want to run the real production Helm charts, PostgreSQL 19 (pgvector) StatefulSet, Traefik HTTPS Ingress, NetworkPolicies, and an open-source OIDC provider (**Dex**) locally? One command handles everything in an isolated `k3d` cluster (and **never modifies `~/.kube/config`**):

```bash
git clone https://github.com/kubbispace/KubbiAI.git
cd KubbiAI
make setup
make k8s-up
```

What `make k8s-up` installs automatically (downloading `k3d` and `helm` into `.local/bin/` if not already in your `PATH`):
- Isolated `k3d` Kubernetes cluster with kubeconfig at `.local/k8s/kubeconfig.yaml`
- Local container builds (`kubbiai:0.1.0`, `kubbiai-pi:0.1.0`) imported directly into the cluster
- **PostgreSQL 19** (pgvector) StatefulSet ([deploy/postgres/postgres.yaml](deploy/postgres/postgres.yaml)) with bound PVC
- **Dex** open-source OIDC Identity Provider (`ghcr.io/dexidp/dex`) with local dev TLS CA (`.local/k8s/ca.pem`)
- Both Helm charts ([deploy/helm/kubbiai](deploy/helm/kubbiai) and [deploy/helm/kubbiai-gateway](deploy/helm/kubbiai-gateway)) with `NetworkPolicy`, `readOnlyRootFilesystem: true`, and Traefik HTTPS Ingress

Once ready:
- **Web UI:** `https://kubbiai.127.0.0.1.nip.io:8443/kubbi/app`
- **OIDC Login (Dex):** `alice@kubbiai.local` / `kubbiai123` (admin) or `bob@kubbiai.local` / `kubbiai123`
- **Inspect or tear down:**

```bash
make k8s-status   # Show pods, PVCs, Ingress, Services, and URLs
make k8s-down     # Delete the local k3d cluster cleanly
```

---

## Architecture Overview

KubbiAI is built as a **modular monolith** in Python (`src/kubbiai/platform/`) paired with a React SPA (`web/`), a durable Node/TypeScript agent runtime (`agent-service/`), and a single-binary Go CLI (`cli/`).

```text
   Browser (/kubbi/app)          kubbi CLI (Linux / macOS / Windows)
           │                                     │
           └──────────────┬──────────────────────┘
                          ▼  HTTPS (OIDC + PKCE + CSRF/Origin)
              ┌─────────────────────────────────────┐
              │       KubbiAI Gateway & Platform    │
              │       (FastAPI Modular Monolith)    │
              │  identity · work · integrations ·   │
              │  knowledge · automation · operations│
              └──────┬──────────┬───────────┬───────┘
                     │          │           │
         PostgreSQL ◄┘          │           └► agent-service (Node/TS)
                                │              Durable session runtime
                                │
             ┌──────────────────┴──────────────────┐
             ▼  Outbound HTTPS polling             ▼  Outbound HTTPS polling
   ┌─────────────────────────┐          ┌─────────────────────────┐
   │  Cluster Tool Workers   │          │  Isolated Code Runners  │
   │  kubbiai tool-executor  │          │  kubbi runner           │
   │  (zone pods -> SIEM /   │          │  (K8s warm pool / pods  │
   │   EDR / Firewalls)      │          │   or local container)   │
   └─────────────────────────┘          └─────────────────────────┘
```

| Path | Role |
| --- | --- |
| `src/kubbiai/platform/` | Modular monolith bounded contexts (`identity`, `work`, `integrations`, `knowledge`, `automation`, `operations`, `shared`) wired exclusively in `app.py` |
| `src/kubbiai/gateway*.py` | OIDC login/callback, encrypted sessions, CSRF/Origin checks, workspace proxy, MCP & sandbox endpoints |
| `src/kubbiai/tool_executor.py` | Stateless outward-polling zone worker (`kubbiai tool-executor`) |
| `src/kubbi/` | Sandboxed Python SDK (`kubbi`) for chained read queries & dashboards |
| `web/` | React 19 + TypeScript + Tailwind CSS v4 SPA (`en` default + `pt-BR` i18n) built into `src/kubbiai/static/app` |
| `agent-service/` | TypeScript/Node durable agent runtime (`@earendil-works/pi-durable`) |
| `cli/` | Static Go CLI (`kubbi`) for login, interactive chat, sessions, diagnostics, and isolated code runners |
| `deploy/` | Helm charts (`deploy/helm/kubbiai`, `deploy/helm/kubbiai-gateway`), PostgreSQL StatefulSet, and Kubernetes code-runner manifests |

See [docs/architecture.md](docs/architecture.md) for the full design and bounded-context breakdown, or [docs/flows.md](docs/flows.md) ([PT-BR](docs/flows.pt-BR.md)) for Mermaid flow diagrams and the editable Excalidraw canvas ([`docs/diagrams/kubbiai-flow.excalidraw.md`](docs/diagrams/kubbiai-flow.excalidraw.md) / [PT-BR](docs/diagrams/kubbiai-flow.pt-BR.excalidraw.md) for Obsidian, and [`docs/diagrams/kubbiai-flow.excalidraw`](docs/diagrams/kubbiai-flow.excalidraw) / [PT-BR](docs/diagrams/kubbiai-flow.pt-BR.excalidraw) for excalidraw.com).

---

## Kubernetes Deployment

KubbiAI ships Helm charts and hardened Kubernetes manifests with non-root security contexts, read-only root filesystems, dropped Linux capabilities, and default-deny `NetworkPolicy` templates:

```bash
# Install the central API and PostgreSQL migrations
helm upgrade --install kubbiai deploy/helm/kubbiai \
  --namespace kubbiai --create-namespace \
  -f values-api.yaml

# Install the OIDC gateway, Web SPA, and durable agent runtime pools
helm upgrade --install kubbiai-gateway deploy/helm/kubbiai-gateway \
  --namespace kubbiai \
  -f values-gateway.yaml

# Optional: deploy isolated code-runner pools (cold pods + optional warm pool)
kubectl apply -f deploy/code-runners/pool.yaml
kubectl apply -f deploy/code-runners/warm-pool.yaml
```

For private datacenters or isolated cluster zones, run a stateless tool worker that polls outbound over HTTPS:

```bash
kubbiai tool-executor \
  --zone zone-eu-1 \
  --platform https://kubbiai.example.com \
  --token-file /run/secrets/kubbiai-executor/token
```

See [docs/kubernetes.md](docs/kubernetes.md) for Helm values, secrets, PostgreSQL, Cluster Tool Workers, Code Runners, and NetworkPolicies.

---

## OIDC Authentication

KubbiAI authenticates users via standard OpenID Connect (Authorization Code + PKCE) and validates RS256 JWT signatures against your IdP's JWKS on every request. Register `https://<your-gateway-host>/kubbi/callback` as the redirect URI and configure:

- `KUBBI_AUTH_PROVIDER=oidc`
- `KUBBI_ISSUER`, `KUBBI_AUDIENCE`, `KUBBI_SUBJECT_CLAIM` (`sub` for Keycloak/Google/Okta/Auth0/Dex; `oid` for Microsoft Entra ID)
- `KUBBI_JWKS_URL` (or mounted `KUBBI_JWKS_FILE`)
- `KUBBI_GATEWAY_OIDC_CLIENT_ID`, `KUBBI_GATEWAY_OIDC_CLIENT_SECRET_FILE`, `KUBBI_GATEWAY_AUTHORIZATION_URL`, `KUBBI_GATEWAY_TOKEN_URL`

Provider-specific setup guides (Keycloak, Google Workspace, Okta, Microsoft Entra ID, Auth0, Dex) are in [docs/oidc.md](docs/oidc.md).

---

## Tool Gateway, Skills & CLI

- **Tool Gateway, Remote MCP & Connectors:** Declarative YAML manifests (`elk`, `crowdstrike`, `cloudflare`, `panos`, `fortigate`), custom OpenAPI 3.x uploads, Remote MCP Servers (Streamable HTTP), fair queuing, adaptive concurrency, multi-zone fan-out, and HITL write approvals — see [docs/connectors.md](docs/connectors.md).
- **My Skills & Guardrails:** 14 curated MIT skills, per-user toggles and personal copies, deterministic content guardrails, progressive loading in Chat — see [docs/skills.md](docs/skills.md).
- **Memory:** personal, team, product and organization memories that every AI turn starts with; the AI proposes what it learned after a turn and a person approves it — see [docs/memory.md](docs/memory.md).
- **Go CLI (`kubbi`):** `kubbi login`, `kubbi chat`, `kubbi sessions`, `kubbi web`, `kubbi doctor`, `kubbi runner`, `kubbi logout` — see [docs/cli.md](docs/cli.md).

---

## Development & Quality Checks

```bash
make help       # List every Makefile target
make setup      # Install locked Python, Node, and agent-service dependencies
make demo-stack # Run the zero-Docker local demo stack on http://127.0.0.1:8081
make images     # Build all 4 production Docker images locally
make k8s-up     # Spin up a local k3d cluster with Postgres 19, Dex OIDC, and Helm charts
make k8s-status # Show pods, PVCs, Ingress, and URLs for the local k3d cluster
make k8s-down   # Delete the local k3d cluster
make check      # Ruff (lint + format), Biome, Go fmt/vet, TypeScript typecheck
make test       # Pytest, Go tests (-race), agent-service tests, web Vitest tests
make quality    # Full local quality suite: check, workflow-lint, SAST (Bandit + gosec), jscpd, coverage
make hooks      # Install local pre-commit hooks
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines and [SECURITY.md](SECURITY.md) for vulnerability disclosure.

---

## Documentation

| Document | Description |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Modular monolith contexts, ports/adapters, Tool Gateway, Cluster Workers, progressive skills, sandboxes |
| [docs/kubernetes.md](docs/kubernetes.md) | Helm charts (`deploy/helm/kubbiai*`), OIDC secrets, PostgreSQL, Cluster Workers, Code Runners, NetworkPolicies |
| [docs/github.md](docs/github.md) | Connecting GitHub from the platform: the App via manifest, organization or personal installs, each person's GitHub, team repositories |
| [docs/oidc.md](docs/oidc.md) | Standard OIDC configuration for Keycloak, Google Workspace, Okta, Microsoft Entra ID, Auth0, and Dex |
| [docs/connectors.md](docs/connectors.md) | YAML connector manifests, OpenAPI 3.x connectors, fair queuing, adaptive concurrency, retries, and approvals |
| [docs/skills.md](docs/skills.md) | User-owned skills, 14-skill curated catalog, content guardrails, and progressive loading in Chat |
| [docs/memory.md](docs/memory.md) | Memories by person, team, product and organization; what each AI turn starts with; learning after a turn with human review |
| [docs/cli.md](docs/cli.md) | `kubbi` Go CLI commands (`login`, `sessions`, `chat`, `runner`, `doctor`) and configuration |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Developer workflow, coding standards, UI/i18n conventions, and PR checklist |
| [SECURITY.md](SECURITY.md) | Security model, invariants, and responsible vulnerability reporting |

---

## License & Attributions

KubbiAI is licensed under the **Apache License 2.0** — see [LICENSE](LICENSE).

Third-party open-source attributions:
- **Curated Skills Catalog (14 skills):** Adapted from [`affaan-m/ecc@4adeee6`](https://github.com/affaan-m/ecc), licensed under the **MIT License**. Each skill retains its upstream origin and MIT license metadata in frontmatter.
- **Durable Agent Runtime:** Built on [`@earendil-works/pi-durable`](https://www.npmjs.com/package/@earendil-works/pi-durable) and `@earendil-works/pi-ai`.
- **Kubernetes Warm Sandboxes:** Compatible with [`sigs.k8s.io/agent-sandbox`](https://github.com/kubernetes-sigs/agent-sandbox).
