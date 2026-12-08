# Native Security Surface & Dual-Graph Engine

KubbiAI ships a native **Security Surface & Dual-Graph Engine** (`src/kubbiai/platform/operations/domain/security_surface.py`, `application/security_surface.py`, `adapters/security_routes.py`, and Web UI at `/kubbi/app/superficie`) designed to unify **SOC incident investigation**, **host vulnerability triage**, **attack surface visibility**, and **DevSecOps remediation verification** inside one audited platform.

It operates **100% standalone** with KubbiAI's SIEM/EDR/WAF/Firewall connectors (Elastic Security, CrowdStrike Falcon, Cloudflare WAF, PAN-OS, FortiGate) and **optionally pairs in Hybrid mode** with an external [`BaaRai/ARTEX`](artex.md) instance.

---

## Core Architectural Pillars

### 1. Unified Asset Graph (*What exists?*)
- Stored in `platform_security_assets` and `platform_security_asset_edges` (`contains`, `resolves`, `exposes`, `serves`, `related`).
- Deterministic fingerprinting (`sha256(team_id:type:canonical_value)`) automatically merges assets discovered across **OCSF alert streams** (`ALERTS_RECEIVED` Outbox consumer), **manual registration**, **scope-authorized passive enrichment**, and **ARTEX hybrid sync**.
- **Controlled Passive Enrichment (`POST /security/assets/{id}/enrich`):** Strictly gated by the Target/Scope Gate; performs bounded DNS resolution (`socket.getaddrinfo`), TLS certificate inspection, and non-redirecting HTTP header/status inspection, automatically creating `resolves` IP edges and storing an immutable `dns_tls_snapshot` Evidence Receipt.

### 2. Investigation / Exploration Graph & Coverage Ledger (*What was checked, proven, and ruled out?*)
- Stored in `platform_investigations`, `platform_investigation_nodes`, and `platform_investigation_edges`.
- Every SOC incident, host triage, or AppSec review maintains an auditable DAG of typed nodes:
  - `goal`, `hypothesis`, `check`, `fact`, `finding`, `counterevidence`, `mitigation`, and `side_question`.
- **Coverage Ledger (`compute_coverage`):** Live progress metrics (`coverage_pct`, goals completed, hypotheses resolved, facts, counterevidence, open side-questions).
- **Operator Side-Questions:** An analyst or agent can post a `side_question` node (automatically setting the investigation to `waiting_operator`); answering it inline records the human decision and resumes the investigation without losing graph state.

### 3. Immutable SHA-256 Evidence Store & HITL Verification Retests
- Stored in `platform_evidence_receipts`, `platform_security_findings`, and `platform_finding_verifications`.
- Every Evidence Receipt (`http_exchange`, `dns_tls_snapshot`, `siem_query`, `edr_telemetry`, `waf_rule`, `code_diff`, `note`) automatically redacts sensitive headers (`Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, `X-Webhook-Secret`), strips hidden Unicode Bidi controls, and stores a canonical **SHA-256 digest**.
- Findings track **PoE (Proof-of-Evidence) level (`0..3`)**, explicit **Counterevidence**, linked **Work Items**, and **HITL-gated Verification Retests**:
  - Agents or analysts request verification (`POST /security/findings/{id}/verifications` → `pending_approval`).
  - Agents are strictly blocked from self-approving (`403 agents_cannot_approve`).
  - Only a human analyst can approve (`POST /security/verifications/{id}/approve`) or reject; approval runs scope-checked verification, records a new SHA-256 Evidence Receipt, and updates the finding status.

### 4. Runtime Guardrails
- **Target / Scope Gate (`platform_asset_scopes` + `POST /security/scopes/check`):** Fail-closed allowlist/denylist rules (`domain` wildcards, `cidr`, `host`, `url_prefix`). Explicit `DENY` rules and cloud metadata / link-local / loopback guards (`169.254.0.0/16`, `127.0.0.0/8`, `fe80::/10`) always win.
- **Prompt-Injection Data Envelope (`frame_untrusted_output`):** Wired into KubbiAI's Chat tool loop (`operations/application/chat.py`). Every external connector or Tool Gateway output is framed inside `<untrusted_tool_data>` with hidden Unicode Bidi overrides stripped before reaching the LLM.

---

## Native Agent Tools

KubbiAI automatically exposes 6 native Security Surface tools to Chat & SOC/AppSec agents (`agent_tools.py`):

| Tool | Mode | Purpose |
| --- | --- | --- |
| `security_query_assets` | `READ` | Query the unified Asset Graph by type, zone/edge, or keyword |
| `security_list_findings` | `READ` | Search findings with PoE level, anchored asset, and verification state |
| `security_get_investigation` | `READ` | Read an Investigation's Dual-Graph nodes, edges, Coverage Ledger, and receipts |
| `security_record_investigation_node` | Chat write | Append a structured `hypothesis`, `fact`, `counterevidence`, `mitigation`, or `side_question` node |
| `security_record_evidence` | Chat write | Persist a SHA-256 redacted Evidence Receipt anchored to an asset/finding/investigation |
| `security_request_verification` | HITL write | Queue a `pending_approval` verification retest awaiting explicit human approval |

---

## Hybrid Mode with ARTEX

When an ARTEX connector (`artex.yaml`) is configured in **Integrations → Alert sources**, KubbiAI operates in **Hybrid mode**:
- Incoming ARTEX findings (via polling or real-time webhook) automatically upsert assets, findings, and SHA-256 receipts in KubbiAI's native Security Surface.
- Clicking **Sync ARTEX** (`POST /security/artex/sync`) pulls live Asset Graph nodes and findings from ARTEX through KubbiAI's Tool Gateway directly into KubbiAI's native Dual-Graph.
- See [`docs/artex.md`](artex.md) and [`deploy/artex/docker-compose.kubbiai.yml`](../deploy/artex/docker-compose.kubbiai.yml) for deploying the optional isolated ARTEX engine alongside KubbiAI.
