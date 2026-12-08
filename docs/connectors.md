# Connectors & Tool Gateway

KubbiAI routes every external tool call — whether initiated from Chat, a saved dashboard, alert polling, or an autonomous agent run — through the **Tool Gateway** (`src/kubbiai/platform/integrations/application/tool_gateway.py`). This gives operators unified fair queuing, concurrency caps, adaptive backpressure, retries, human-in-the-loop write approvals, and outward-polling zone execution across both declarative YAML connectors and custom OpenAPI 3.x APIs.

---

## Two Ways to Connect Tools

### 1. Declarative YAML Connector Manifests

Built-in connectors live under `src/kubbiai/platform/integrations/manifests/` and are parsed at startup by a strict schema validator (`domain/manifest.py`) that rejects unknown keys so typos fail fast instead of at runtime.

| Manifest | ID | Category | Streams (Alerts) | Actions |
| --- | --- | --- | --- | --- |
| `elk.yaml` | `elk` | SIEM | Elastic Security alerts via PIT + `search_after` (OCSF class 2004) | `search` (multi-zone fan-out, closed-window cache, window/size/timeout guards) |
| `crowdstrike.yaml` | `crowdstrike` | EDR | CrowdStrike Falcon alerts via OAuth2 client credentials + token pagination (OCSF class 2004) | Alert ingestion & connection queries |
| `artex.yaml` | `artex` | Red Team & ASM | ARTEX Security findings via JWT `login_token` polling + real-time webhook push (OCSF class 2004) | 12 reads (Asset Graph, findings/lineage, MITM HTTP traffic, tasks, pending intercepts); 5 HITL writes (`start_finding_retest`, `update_finding_status`, `create_task`, `control_task`, `decide_intercept`) — see [`docs/artex.md`](artex.md) |
| `cloudflare.yaml` | `cloudflare` | WAF | Action-only | Reads: `zone_status`, `list_ip_rules`; Writes (HITL): `block_ip`, `delete_ip_rule` |
| `panos.yaml` | `panos` | Firewall | Action-only | Reads: `system_info`, `registered_ips`, `address_objects`, `security_rules`; Writes (HITL): `block_ip`, `unblock_ip`, `commit` (partial commit + async job polling) |
| `fortigate.yaml` | `fortigate` | Firewall | Action-only | Reads: `system_status`, `firewall_policies`, `banned_ips`; Writes (HITL): `ban_ip`, `unban_ip` |

#### Manifest Anatomy

Each YAML manifest declares typed, operator-reviewed blocks:

- **`config`:** Typed connection form fields (`url`, `string`, `secret`, `enum`) with optional regex `pattern`, defaults, hints, and dropdown `options`. Secret fields may only be referenced inside `auth` (never leaked into URLs or request payloads).
- **`auth`:** Supported types:
  - `api_key_header` (e.g., `Authorization: ApiKey ...`, `Authorization: Bearer ...`, or `X-PAN-KEY`)
  - `oauth2_client_credentials` (with automatic token refresh `refresh_skew_seconds` before expiry)
  - `login_token` (JSON login returning a bearer token field plus optional static headers)
- **`http`:** `timeout_seconds` (`1–120`), `retries` (`0–6`), `rate_limit` header parsing (`unix_seconds` or `seconds`), `success_when` body checks (e.g., handling APIs that return errors inside HTTP `200`), `error_code_path`, and `idempotency_header`.
- **`schedule` & `streams`:** Optional alert polling intervals (`every_seconds`, `lookback_seconds`, `first_run_seconds`), pagination (`none`, `token`, or Elasticsearch PIT `search_after`), cursor field, and declarative mapping into OCSF Detection Finding fields.
- **`limits`, `guards` & `signals`:** Default/min/max bounds for Tool Gateway knobs (`concurrency`, `per_user`, `per_team`, `queue_wait_seconds`, `writes_per_device`, `adaptive`), per-call parameter guards (e.g., `window_days`, `timeout_seconds`, `max_results`), and `signals.backpressure` HTTP status codes (default `[429, 503]`).
- **`actions`:** Typed read or write (`write: true`) actions with validated `params`, optional closed-window `cache`, multi-zone `fanout` merge config, and optional `then` polling loop for asynchronous jobs (such as PAN-OS commits).

### 2. Custom OpenAPI 3.x Connectors

Teams can connect any internal or third-party REST API by uploading its **OpenAPI 3.x** specification (JSON or YAML) in **Integrations → Connectors** (`/kubbi/platform/api/connectors`):

- **Safe parsing:** YAML specs are loaded with a custom `NoAliases` `SafeLoader` (preventing YAML alias bombs), capped at **1 MB** and **300 operations**.
- **URL & SSRF guards:** Base URLs must use `https://` in production; loopback, link-local, unspecified, and multicast literal IPs are blocked.
- **Strict request validation:** Every path and query parameter is validated against its OpenAPI schema (types, enums, length <= 512, no control chars, no path traversal `.` / `..`). Header and cookie parameters belong exclusively to the gateway so callers/models cannot override credentials.
- **Auth & secret redaction:** Supports `bearer`, `basic`, and custom header auth schemes. Credentials are stored encrypted with Fernet and scrubbed (raw, base64, and URL-encoded forms) from any echoed response text.
- **Agent tool exposure:** Enabled operations are exposed to agents as `c<connector_id>__<operation_id>`. `GET`/`HEAD` are read-only; `POST`/`PUT`/`PATCH`/`DELETE` are write operations requiring human approval.
- **Unified gateway limits:** OpenAPI connectors share the same Tool Gateway fair queue and adaptive limiter under `kind = "openapi"` (defaults: `concurrency=8`, `per_user=3`, `per_team=30`, `queue_wait_seconds=120`).

---

## Tool Gateway Traffic Control

### 1. Pre-Queue Parameter Guards
Before a call even enters the queue, its parameters are validated against the connector's `guards` (for example, Elasticsearch `window_days`, `timeout_seconds`, and `max_results`). Over-broad queries are rejected immediately with a clear error telling the user or agent what to narrow.

### 2. Priority Lanes & Two-Level Fair Queuing
Queued calls wait in `platform_tool_calls`, coordinated across replicas by a short-lived database lease (10 seconds). `FairQueue` (`domain/fair_queue.py`) schedules calls per tool host in two stages:

1. **Priority lanes (highest to lowest):**
   - `deteccao` (automated platform alert polling — bounded only by the tool's concurrency ceiling)
   - `analista` (interactive human queries)
   - `dashboard` (saved dashboard refreshes)
   - `agente` (AI agent tool calls — guaranteed at least **1 anti-starvation slot** whenever capacity >= 2 so heavy interactive traffic never starves agents completely)
   - Callers can only lower their lane priority; an agent can never promote itself into the analyst or detection lane.
2. **Two-level stride scheduling inside each lane:**
   - First picks the **team** with the lowest accumulated virtual service time.
   - Then picks the **user** within that team with the lowest virtual service time.
   - Idle teams and users re-floor to the current minimum level upon re-entry so idling never banks priority credit.

### 3. Per-User, Per-Team & Write Caps
Each connector manifest declares safe `[min, max]` ranges for:
- `concurrency` — maximum simultaneous in-flight calls to a single tool host
- `per_user` — simultaneous calls per person (including their agents); excess waiting calls beyond `5 × per_user` are rejected with HTTP `429` + `Retry-After`
- `per_team` — simultaneous calls across a team
- `queue_wait_seconds` — maximum queue wait before returning `429 tool_busy:queue_timeout` with `Retry-After`
- `writes_per_device` — concurrent mutating operations per target device (default `1`, protecting single-commit management planes like firewalls)

Admins can tune values within the manifest's `[min, max]` bounds via **Integrations → Tool Limits** (`/kubbi/platform/api/integrations/tool-limits/{kind}`), apply derived presets (`conservador` = 0.5×, `padrao` = 1×, `alto` = 2× clamped to range), or enable **Observation (Shadow) Mode** to see what limits *would* have held without refusing read calls.

### 4. Adaptive Concurrency (`AdaptiveLimit`)
Per tool host (`kind:host/base_path`), `AdaptiveLimit` (`domain/adaptive.py`) dynamically adjusts available slots between `ceil(ceiling / 4)` and the admin's `ceiling`:
- **Immediate AIMD backoff:** Each `429`, `503`, or timeout cuts the limit by **10%** (`× 0.9`) immediately instead of waiting for a full window.
- **`Retry-After` host pause:** When a tool returns `Retry-After`, new calls to that host pause for the requested duration (capped at 60 seconds).
- **Latency gradient scaling (Gradient2):** In 1-second windows with >= 3 samples, if median RTT exceeds `1.5×` the long-run moving average, the limit scales down proportionally (never more than 50% in one window).
- **Busy-only recovery:** Calm windows add `+1` slot only when the host was at least half utilized (`inflight >= limit / 2`), preventing idle periods from over-inflating concurrency.
- **Caller errors ignored:** Client mistakes (e.g., HTTP `400` bad query syntax) do not shrink the ceiling.

### 5. Retries & Idempotency
- **Reads:** Retried up to **3 attempts** with exponential jittered backoff on backpressure (`429`/`503`), timeouts, unreachable hosts, or lost executors.
- **Writes:** Retried **only** when the downstream tool explicitly pushes back (`429`/`503`) and confirms it did not accept the request. After an ambiguous timeout, a write is **never** retried automatically. When a manifest declares `http.idempotency_header`, every retry of an approved write carries the exact same deterministic `Idempotency-Key`.

### 6. Multi-Zone Fan-Out
Read actions declaring `fanout` (such as `elk.search`) can target multiple zones in parallel (`edges: ["zone-1", "zone-2"]` or `edges: "todos"`, up to 20 zones at once). Each zone runs through its own queue, limits, and executor. Unavailable or busy zones are skipped without blocking healthy zones, and the merged response includes a `_clusters` status breakdown per zone.

---

## Human-in-the-Loop (HITL) Approval Gates

No AI model or automated agent can silently mutate external infrastructure:

1. Any action with `write: true` (or a non-`GET`/`HEAD` OpenAPI operation) is recorded in `platform_tool_calls` with status `pending_approval` and an audit event (`tool_write_requested`).
2. Pending approvals are listed via `GET /kubbi/platform/api/integrations/tools/calls/pending` (and rendered inline in Chat and the `kubbi` CLI).
3. Only the **requesting user** or a **platform administrator** can decide:
   - `POST /kubbi/platform/api/integrations/tools/calls/{call_id}/approve`
   - `POST /kubbi/platform/api/integrations/tools/calls/{call_id}/reject`
4. **Hard enforcement:** Requests carrying `X-Tool-Caller: agent` — as well as all MCP, sandbox, and runtime routes — are unconditionally rejected with `403 agents_cannot_approve`.
5. Upon human approval, the existing call row re-enters the fair queue under the device's `writes_per_device` lock, executes once, and records `tool_write_approved` in the audit log.

---

## Outward-Polling Cluster Tool Workers

When an Elasticsearch cluster, PAN-OS firewall, or FortiGate sits inside an isolated Kubernetes cluster or private datacenter unreachable from the central KubbiAI platform:

1. Register the zone in **Integrations → Zones** and bind the connection to that zone.
2. Run `kubbiai tool-executor` inside that zone:

```bash
# Single zone
kubbiai tool-executor \
  --zone zone-eu-1 \
  --platform https://kubbiai.example.com \
  --token-file /run/secrets/executor/token

# Multiple zones in one process (one token file per zone inside --token-dir)
kubbiai tool-executor \
  --zone zone-eu-1,zone-eu-2 \
  --platform https://kubbiai.example.com \
  --token-dir /run/secrets/executor-tokens
```

- **Zero inbound openings:** The worker opens outbound HTTPS connections only (`POST /kubbi/platform/executors/{zone}/claim` and `POST /kubbi/platform/executors/{zone}/calls/{call_id}`).
- **Stateless:** Queues, fairness, rate limits, approvals, and credentials live centrally in the platform.
- **Hot secret rotation:** Updating a mounted Kubernetes Secret file automatically reloads the bearer token without restarting the worker pod.
- **Offline detection:** If an executor stops polling, calls waiting for claim expire after 15 seconds (`CLAIM_SECONDS`) and fan-out queries mark the zone `executor_offline`.
