# KubbiAI Architecture

KubbiAI is a Kubernetes-native AI agent and engineering/operations platform built as a **modular monolith** in Python (`src/kubbiai/`) paired with a React 19 + TypeScript SPA (`web/`), a durable Node/TypeScript agent runtime (`agent-service/`), and a single-binary Go CLI (`cli/`).

---

## High-Level Topology

```text
   Web SPA (/kubbi/app)               kubbi CLI (Linux / macOS / Windows)
           │                                          │
           └───────────────────┬──────────────────────┘
                               ▼  HTTPS (OIDC + PKCE + CSRF/Origin)
                  ┌──────────────────────────────────────────┐
                  │         KubbiAI Gateway & Platform       │
                  │     FastAPI + SQLAlchemy + Outbox/SSE    │
                  │                                          │
                  │  ┌──────────┐  ┌──────────┐  ┌────────┐  │
                  │  │ identity │  │   work   │  │ knowl. │  │
                  │  └──────────┘  └──────────┘  └────────┘  │
                  │  ┌──────────────┐  ┌──────────┐  ┌────┐  │
                  │  │ integrations │  │automation│  │ops │  │
                  │  └──────────────┘  └──────────┘  └────┘  │
                  └──────┬─────────────┬──────────────┬──────┘
                         │             │              │
             PostgreSQL ◄┘             │              └► agent-service (Node/TS)
             (transactional            │                 Pi Durable runtime
              state + outbox)          │
                                       │
                  ┌────────────────────┴────────────────────┐
                  ▼ Outbound HTTPS polling                  ▼ Outbound HTTPS polling
        ┌──────────────────────────┐             ┌──────────────────────────┐
        │  Cluster Tool Workers    │             │  Isolated Code Runners   │
        │  kubbiai tool-executor   │             │  kubbi runner            │
        │  (stateless zone pods -> │             │  (K8s warm pool / pods   │
        │   SIEM, EDR, Firewalls)  │             │   or local containers)   │
        └──────────────────────────┘             └──────────────────────────┘
```

### Runtime Components

| Component | Source | Responsibilities |
| --- | --- | --- |
| **Gateway & Platform API** | `src/kubbiai/gateway*.py`, `src/kubbiai/api.py`, `src/kubbiai/platform/` | OIDC login/callback, Fernet-encrypted sessions, CSRF/Origin checks, `/kubbi/platform/api` REST & SSE endpoints, Model Proxy, Tool Gateway dispatcher, SPA serving (`/kubbi/app`) |
| **Web SPA** | `web/` (built to `src/kubbiai/static/app`) | React 19 + TypeScript + Tailwind CSS v4 single-page app with English (`en`) default and Portuguese (`pt-BR`) i18n |
| **Durable Agent Runtime** | `agent-service/` | Node 26 + TypeScript server built on `@earendil-works/pi-durable` providing persistent conversations, compaction, concurrent workspace isolation, and crash recovery |
| **Cluster Tool Workers** | `src/kubbiai/tool_executor.py` (`kubbiai tool-executor`) | Stateless outward-polling workers deployed inside private datacenters or isolated Kubernetes zones to execute granted tool calls |
| **Isolated Code Runners** | `cli/` (`kubbi runner`, `kubbi sandbox-server`) | Outward-polling executors that run AI-generated Python and Bash in zero-network, non-root sandboxes (Kubernetes warm pools, cold job pods, or local Podman/Docker containers) |
| **Sandboxed Python SDK** | `src/kubbi/` | Helper library (`kubbi`) inside workspace sandboxes for chained catalog reads and dashboard publishing over short-lived execution tickets |

---

## Modular Monolith & Bounded Contexts

The platform application lives under `src/kubbiai/platform/` and is structured into six bounded contexts plus a `shared` kernel. Each context uses a three-layer hexagonal layout:

- `domain/` — Pure business rules, dataclasses, validators, and state machines (no SQLAlchemy, no FastAPI, no network I/O).
- `application/` — Use-case services and abstract `Protocol` ports.
- `adapters/` — SQLAlchemy tables/repositories, FastAPI routes, Pydantic schemas, and external HTTP clients.

| Context | Path | Responsibilities |
| --- | --- | --- |
| **`identity`** | `platform/identity/` | People directory, teams, roles, org membership, notifications, and GitHub account linking |
| **`work`** | `platform/work/` | Team spaces, work items/cards, Kanban boards, backlog, sprints/planning, intake forms, alert intake, SLAs, workflow automation rules, templates, saved views, collaboration, and per-item AI conversations |
| **`integrations`** | `platform/integrations/` | Tool Gateway, YAML connector manifests, OpenAPI 3.x connectors, alert source polling (OCSF Detection Findings), cluster zone registry (`edges`), model provider catalog & proxy, and GitHub App PR automation (the App created in the platform via manifest, team repository links: [github.md](github.md)) |
| **`knowledge`** | `platform/knowledge/` | Document library, PDF/DOCX/Markdown conversion (local or optional Docling Serve), hybrid/vector search index, contextualization, **User-Owned Skills**, 14-skill curated catalog, deterministic content guardrails, and **Memory** ([memory.md](memory.md)) |
| **`automation`** | `platform/automation/` | Autonomous agent runner, response generator, token budgets, scheduled heartbeats, and stage-specific execution skills |
| **`operations`** | `platform/operations/` | Streaming Chat (`Chat`), write approvals (`WriteApprovals`), isolated code execution (`CodeRuns`), and saved/shared HTML dashboards (`Dashboards`) |
| **`shared`** | `platform/shared/` | Unit-of-work database wrapper, Fernet cipher helpers, audit log, transactional outbox (`SqlOutbox` / `OutboxConsumer`), background `Worker`, SSE `LiveFeed`, object storage, SPA mount, and common `Actor`/error/event primitives |

### Composition Root & Ports/Adapters

`src/kubbiai/platform/app.py` is the **sole composition root**:
- Bounded contexts never import from one another directly. They depend only on `platform/shared/` and narrow interfaces declared in their own `application/ports.py`.
- `Platform._wire()` connects ports across contexts (for example, injecting read-only `ToolGateway` access into `Dashboards`, progressive skill hooks into `Chat`, and `AlertIntake` into `work`).
- `Platform._subscribe()` registers asynchronous handlers on `OutboxConsumer` for domain events (`RUN_REQUESTED`, `RUN_FINISHED`, `PLAN_READY`, `ALERTS_RECEIVED`, `KNOWLEDGE_INGEST`, `WORK_ITEM_EVENT`, `WORK_INTAKE_SUBMITTED`, and GitHub webhook deliveries).
- A background `Worker` runs a 30-second sweep (`Platform.tick()`) for stale run recovery, scheduled heartbeats, embedding backfill, alert source polling, expired dashboard/snapshot/live-event pruning, code-job sweeps, SLA checks, and recurring templates.

---

## Tool Gateway & Cluster Tool Workers

Every external tool call — whether from Chat, a saved dashboard, alert polling, or an agent run — flows through `ToolGateway` (`platform/integrations/application/tool_gateway.py`):

1. **Pre-queue parameter guards:** Requests violating configured time windows, result limits, or timeouts are rejected immediately before entering the queue.
2. **Database-backed queue with leased dispatcher:** Calls enqueue into `platform_tool_calls`. One replica holds a short database dispatch lease at a time so multi-replica deployments coordinate safely without a separate message broker.
3. **Priority lanes & fair queuing:**
   - Lanes (highest to lowest): detections (`deteccao`) → human analysts (`analista`) → dashboard refreshes (`dashboard`) → AI agents (`agente`). Agents always retain at least one anti-starvation slot when capacity permits.
   - Inside each lane, `FairQueue` runs two-level stride scheduling: fair share across teams first, then across users within each team, re-flooring idle participants so they cannot bank priority.
4. **Adaptive concurrency & per-host protection:** `AdaptiveLimit` maintains a dynamic ceiling per tool host (combining AIMD backoff on `429`/`503`/timeouts with Gradient2 median-vs-long-RTT scaling and `Retry-After` pauses) bounded between `ceil(ceiling / 4)` and the operator's ceiling.
5. **Human-in-the-loop write approvals:** Any action marked `write: true` (or mutating OpenAPI operation) stops in `pending_approval`. Only the requesting human or an administrator can approve or reject it; agent/MCP/sandbox paths are rejected with `403 agents_cannot_approve`.
6. **Outward-polling cluster workers:** When a connection belongs to a remote network zone, the platform never dials inward. Instead, a stateless `kubbiai tool-executor` pod running in that zone polls `POST /kubbi/platform/executors/{zone}/claim` over HTTPS, runs the granted action with the exact same manifest runtime (`run_action`), and posts the result to `/kubbi/platform/executors/{zone}/calls/{call_id}`.

See [docs/connectors.md](docs/connectors.md) for manifest schemas, OpenAPI connectors, and tuning details.

---

## Progressive Skills & Knowledge

Skills are stored in the `knowledge` context (`kind="skill"`) with personal, team, or organization scope, overlaid by per-user enable/pause preferences (`platform_knowledge_user_skills`):

- **Curated catalog:** 14 MIT-licensed skills (adapted from `affaan-m/ecc@4adeee6`) are validated at startup with strict frontmatter parsing and content guardrails.
- **Content guardrails:** Every resource is scanned for secrets (`secrets.py`) and hidden Unicode / Trojan Source Bidi controls (`guards.py`). Skills and instructions are additionally checked for prompt-override, approval-bypass, secret-exfiltration, and remote pipe-to-shell directives.
- **Progressive disclosure in Chat:** Rather than stuffing every active skill into every turn, `Chat` injects a compact `<active_skills>` index (capped at 4,000 characters, ordered personal → team → organization). When relevant, the model calls `read_skill` to fetch one skill's Markdown body (capped at 12,000 characters) and logs usage.

See [docs/skills.md](docs/skills.md) for the catalog and API reference.

---

## Isolated Code Execution & Opaque-Origin Dashboards

### Isolated Code Runners
When Chat executes Python or Bash code (`CodeRuns`):
- Previous tool outputs are staged as read-only JSON files under `./dados`; scripts write artifacts (charts, CSVs) to `./saida`.
- **Cluster warm pool (`deploy/code-runners/warm-pool.yaml`):** Uses `sigs.k8s.io/agent-sandbox` (`SandboxTemplate`, `SandboxWarmPool`, `SandboxClaim`) running `kubbi sandbox-server`. Each warm pod serves **one job** and is deleted immediately after, achieving sub-second startups with zero network access (`NetworkPolicy` deny-all, `runAsUser: 65534`, read-only rootfs, optional `gVisor` `RuntimeClass`).
- **Cluster cold pods (`deploy/code-runners/pool.yaml`):** `kubbi runner --isolation kubernetes` spawns ephemeral Pods inside a Pod Security `restricted` namespace (`kubbiai-jobs`) capped by `ResourceQuota` and deny-all `NetworkPolicy`.
- **Task workspaces (`deploy/code-runners/workspaces.yaml`, [design](task-workspaces.md)):** for the item's AI, one pod per turn in `kubbiai-workspaces` with the repository cloned (one-hour, read-only token for that repository), its toolchain installed by mise, and `kubbi workspace-server` serving the agent's tools; the only way out is `kubbi egress-proxy` and its allowlist. The agent loop and every credential stay in the platform; a person's plan approval authorizes one fast-forward push to the item's `kubbi/<key>` branch and a draft pull request.
- **Local workstation runner:** Users can run `kubbi runner` locally with Podman or Docker; the runner enforces `--network=none`, read-only rootfs, `nobody`, dropped capabilities, and CPU/memory/PID limits (bare host execution is refused for personal runners).

### Opaque-Origin HTML Dashboards
- AI-generated HTML dashboards render in a sandboxed iframe with an opaque origin and a network-blocking CSP (`connect-src 'none'`, blocking external scripts, images, and fonts), isolating untrusted model HTML from session cookies and platform APIs.
- Saved dashboards store only their query specifications and layout definitions; every live view re-executes read-only queries through the Tool Gateway under the **viewing user's** permissions so sharing never leaks unauthorized data. Optional evidence snapshots freeze encrypted data for 90 days and open only for users authorized on every underlying connection.

---

## Model Gateway Proxy

All LLM inference from platform agents, Chat, and durable runtime pools routes through the platform's Model Gateway (`/kubbi/platform/model/`):
- Resolves the approved provider and model according to organizational policy.
- Issues short-lived per-run tickets so downstream agent runtimes never hold raw provider API keys.
- Tracks token usage per chat/item run and enforces request body limits (8.5 MB) and timeouts.
