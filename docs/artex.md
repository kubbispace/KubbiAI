# ARTEX Security Integration (Hybrid Red Team, AppSec & SOC)

> **Native Dual-Graph + Hybrid Mode:** KubbiAI includes a native **Security Surface & Dual-Graph Engine** ([`docs/security-surface.md`](security-surface.md), Web UI at `/kubbi/app/superficie`) with a built-in Asset Graph, Exploration/Investigation Graph + Coverage Ledger, SHA-256 Evidence Store, Target/Scope Gate, and Prompt-Injection Data Envelope. Connecting [`BaaRai/ARTEX`](https://github.com/BaaRai/ARTEX) operates in **Hybrid mode**: ARTEX findings, webhooks, and `Sync ARTEX` (`POST /security/artex/sync`) feed directly into KubbiAI's native Asset Graph and Findings Registry.

KubbiAI integrates `BaaRai/ARTEX` as a first-class declarative connector (`src/kubbiai/platform/integrations/manifests/artex.yaml`) combining **OCSF Detection Finding ingestion** (polling + real-time webhooks) with **17 Tool Gateway actions** (12 read-only, 5 human-in-the-loop write actions) and **2 curated security skills**.

Running ARTEX in its own isolated Kubernetes namespace (or private network zone reached via `kubbiai tool-executor`) unites three workflows inside KubbiAI:

- **SOC Incident Investigation & Host Triage:** Correlate SIEM (Elastic), EDR (CrowdStrike), and Firewall/WAF (Cloudflare, PAN-OS, FortiGate) alerts against ARTEX's **Asset Graph** (`list_assets`, `finding_asset_tree`), open vulnerabilities (`list_findings`), and recorded MITM HTTP receipts (`search_traffic`, `get_traffic_exchange`). After applying a WAF or firewall block, request a HITL-approved `start_finding_retest` to prove mitigation objectively.
- **Red Team & AppSec Operations:** Launch target-gated, authorized assessment tasks (`create_task`), monitor outcomes (`list_tasks`, `get_task_outcome`), inspect exploration lineage (`get_finding_lineage`), pause runs (`control_task`), and review pending ARTEX intercept approvals (`list_pending_approvals`, `decide_intercept`) under KubbiAI's unified audit trail.
- **DevSecOps Remediation Loop:** Confirmed ARTEX findings open tracked KubbiAI Work Items with SLAs. Once engineers fix the root cause in a KubbiAI **Task Workspace** and deploy the pull request, trigger `start_finding_retest` (HITL) and synchronize status (`update_finding_status`) to close the loop with recorded HTTP proof.

---

## Architecture

```mermaid
flowchart LR
    subgraph KUBBI["KubbiAI Control Plane"]
        CHAT["SOC & Red Team Agents"]
        GW["Tool Gateway (ADR 0010)<br/>12 READ · 5 WRITE (HITL)"]
        INTAKE["Alert Intake (OCSF 2004)<br/>Polling + Real-Time Webhook"]
        BOARD["Work Boards & SLAs<br/>SOC · SecOps · Dev"]
    end

    subgraph ZONE["Private Edge / Zone (Optional)"]
        EXEC["kubbiai tool-executor<br/>Outbound-Only"]
    end

    subgraph ARTEX["Isolated Namespace: artex-sec"]
        PANEL["ARTEX Panel (:8787)<br/>REST API + Dual-Graph Engine"]
        RUNNER["artex-runner<br/>Kubernetes Sandbox Backend"]
        PODS["Disposable Task Pods<br/>artex-worker + artex-egress-proxy"]
    end

    CHAT --> GW
    GW --> EXEC
    EXEC -->|"HTTPS + Bearer JWT<br/>(login_token)"| PANEL
    PANEL --> RUNNER
    RUNNER -->|"NetworkPolicy + CEL Admission"| PODS
    PANEL -->|"GET /api/exploration/findings<br/>+ POST .../webhook"| INTAKE
    INTAKE --> BOARD
```

---

## Connector Capabilities (`artex.yaml`)

### Authentication
- Uses KubbiAI's native `login_token` flow against `POST /api/auth/login` with `{"username": "${config.username}", "password": "${secrets.password}"}` (ARTEX's built-in username defaults to `ARTEX`), extracting the JWT from `token` and caching it with automatic renewal on `401`.
- Credentials and the optional `webhook_secret` are encrypted at rest with Fernet and never returned to the browser.

### OCSF Finding Ingestion (Polling + Real-Time Webhook)
- **Polling stream (`findings`):** Reads `GET /api/exploration/findings?page=1&limit=200` and maps each finding into an OCSF Detection Finding (`class_uid 2004`), preserving severity, triage status, asset observables, verification state, and deep links back to ARTEX.
- **Real-time webhook push:** Configure an optional `webhook_secret` on the ARTEX connection in **Integrations → Alert sources**, then configure ARTEX's outbound webhook channel (**Notifications → Webhook**) to send `finding_created` and `finding_status_changed` events to:

```text
POST https://<kubbiai-host>/kubbi/platform/api/integrations/alert-sources/<source_id>/webhook
```

Headers:
```text
Content-Type: application/json
X-Webhook-Secret: <your-webhook-secret>
```

Recommended ARTEX `body_template` (compatible with ARTEX's `notify/webhook.go` default context):

```json
{
  "title": {{json .Title}},
  "batch": {{.Batch}},
  "count": {{.Count}},
  "sent_at": {{json .SentAt}},
  "items": [
{{- range $i, $it := .Items}}
{{- if $i}},{{end}}
    {
      "finding_id": {{$it.FindingID}},
      "name": {{json $it.Name}},
      "vulnclass": {{json $it.VulnClass}},
      "severity": {{json $it.Severity}},
      "summary": {{json $it.Summary}},
      "assets": {{json $it.Assets}},
      "detail_url": {{json $it.DetailURL}},
      "from_status": {{json $it.FromStatus}},
      "to_status": {{json $it.ToStatus}},
      "status_label": {{json $it.StatusLabel}}
    }
{{- end}}
  ]
}
```

Real-time webhooks and periodic polling share the exact same `external_id` (`finding_id`), so alerts deduplicate automatically without opening duplicate Work Items.

### Tool Gateway Actions

| Action ID | Mode | ARTEX Endpoint | Purpose |
| --- | --- | --- | --- |
| `list_assets` | `READ` | `GET /api/assets` | Query Asset Graph (domains, IPs, ports, URLs, services) via type or DSL |
| `asset_counts` | `READ` | `GET /api/assets/counts` | Asset inventory breakdown by node type |
| `list_findings` | `READ` | `GET /api/exploration/findings` | Search findings by severity, status, `vulnclass`, `asset_scope`, task, or query |
| `get_finding` | `READ` | `GET /api/exploration/findings/{id}` | Full Markdown report, anchored assets, traffic bindings, PoE level |
| `get_finding_lineage` | `READ` | `GET /api/exploration/findings/{id}/lineage` | Exploration Graph nodes and edges for finding provenance |
| `finding_asset_tree` | `READ` | `GET /api/exploration/findings/asset-tree` | Asset-grouped vulnerability tree for SOC impact mapping |
| `list_finding_retests` | `READ` | `GET /api/exploration/findings/{id}/retests` | Retest history and fix verification receipts |
| `search_traffic` | `READ` | `GET /api/traffic` | Search MITM proxy captured HTTP exchanges by host, method, status, or keyword |
| `get_traffic_exchange` | `READ` | `GET /api/traffic/exchange` | Raw captured HTTP request/response receipt |
| `list_tasks` | `READ` | `GET /api/tasks` | List active and completed assessment tasks |
| `get_task_outcome` | `READ` | `GET /api/tasks/{id}/outcome` | Retrieve task outcome summary |
| `list_pending_approvals` | `READ` | `GET /api/intercept/pending` | List worker tool calls paused at ARTEX intercept gates |
| `start_finding_retest` | `WRITE` (HITL) | `POST /api/exploration/findings/{id}/retests` | Trigger ARTEX Retester after code fix or WAF/firewall mitigation |
| `update_finding_status` | `WRITE` (HITL) | `PATCH /api/exploration/findings/{id}` | Synchronize finding triage status (`confirmed`, `fixed`, `false_positive`, etc.) |
| `create_task` | `WRITE` (HITL) | `POST /api/tasks` | Launch a target-gated (`target_gate: true`) authorized assessment task |
| `control_task` | `WRITE` (HITL) | `POST /api/tasks/{id}/control` | Pause or resume a task (`pause`, `resume`, `resume_planning`) |
| `decide_intercept` | `WRITE` (HITL) | `POST /api/intercept/pending/{id}/decide` | Approve (`allowed`) or deny (`denied`) a pending ARTEX intercept gate |

---

## Curated Skills

Install these built-in skills from **Knowledge → Skills Catalog** to guide SOC and AppSec/Red Team agents:

- `artex-soc-host-triage` — Correlates SIEM/EDR/Firewall alerts against ARTEX's Asset Graph and findings, then verifies WAF/firewall blocks via HITL-gated retests.
- `artex-redteam-remediation-loop` — Guides evidence validation, Task Workspace code fixes, post-deploy retests, and synchronized triage closure under strict authorization guardrails.

---

## Deployment & Isolation

See [`deploy/artex/README.md`](../deploy/artex/README.md) and [`deploy/artex/values-kubbiai.yaml`](../deploy/artex/values-kubbiai.yaml) for deploying ARTEX in a dedicated Kubernetes namespace (`artex-sec`) with:

- `ARTEX_SANDBOX=required` and `ARTEX_RUNNER_BACKEND=kubernetes` (no Docker socket mounted).
- Per-task disposable `artex-worker` and `artex-egress-proxy` pods constrained by Kubernetes `NetworkPolicy` and `ValidatingAdmissionPolicy`.
- Private-zone deployment behind `kubbiai tool-executor` (ADR 0011) so internal targets and the ARTEX panel never require public exposure.
- Optional isolated Ghidra static-analysis sidecar (`internal: true`, zero outbound internet egress) for defensive SOC artifact triage.

---

## Local Demo Mode

Running `kubbiai demo` automatically starts a synthetic ARTEX backend on `http://127.0.0.1:8092/artex`, connects it to the SecOps team with pre-seeded TEST-NET assets (`zone-3-app-api-09.kubbiai.example`, `zone-1-s3-gateway.kubbiai.example`, `zone-2-db-pg-07.kubbiai.example`), ingests sample findings into the SOC/SecOps board, and allows testing every READ action, HITL-gated WRITE approval, and real-time webhook delivery without external targets.
