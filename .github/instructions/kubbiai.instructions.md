---
applyTo: "**"
---

# KubbiAI Development Instructions

## Architecture & Scope

KubbiAI is an open-source (Apache-2.0), Kubernetes-native AI agent and engineering/operations platform built as a modular monolith in Python (`src/kubbiai/`) with a React 19 + TypeScript + Tailwind CSS v4 SPA (`web/`), a Node 24+ durable agent runtime (`agent-service/`; images and CI on Node 26 LTS), and a static Go 1.26+ CLI (`cli/`).

- **Python support:** 3.12+ (container images and CI validate on Python 3.14).
- **Web UI:** Served at `/kubbi/app`; default language is English (`en`) with Brazilian Portuguese (`pt-BR`) i18n.
- **Platform API:** Served at `/kubbi/platform/api`.
- **Auth:** Standard OIDC (Authorization Code + PKCE + per-request RS256 JWKS verification) plus zero-dependency loopback synthetic demo mode (`make demo` / `make demo-stack`).
- **Modular monolith boundary:** Bounded contexts under `src/kubbiai/platform/` (`identity`, `work`, `integrations`, `knowledge`, `automation`, `operations`) import only from `platform/shared/` and their own layers (`domain`, `application`, `adapters`). Wire cross-context ports exclusively in `src/kubbiai/platform/app.py`.

## Codebase Map

| Area | Primary Sources |
| --- | --- |
| Composition root | `src/kubbiai/platform/app.py` |
| Identity, teams & directory | `src/kubbiai/platform/identity/` |
| Work spaces, Kanban, sprints, SLAs, intake & item chat | `src/kubbiai/platform/work/` |
| Tool Gateway, YAML manifests, OpenAPI connectors, zones, models & GitHub | `src/kubbiai/platform/integrations/` |
| Knowledge library, User Skills, curated 14-skill catalog & guardrails | `src/kubbiai/platform/knowledge/` |
| Automation runner, generator, budgets & heartbeats | `src/kubbiai/platform/automation/` |
| Streaming Chat, Write Approvals, Code Runs & Dashboards | `src/kubbiai/platform/operations/` |
| Shared DB, audit, outbox, worker, live SSE & SPA mount | `src/kubbiai/platform/shared/` |
| Core API, OIDC auth, policy & gateway | `src/kubbiai/api.py`, `auth.py`, `policy.py`, `gateway*.py`, `config.py` |
| Outward-polling cluster tool executor | `src/kubbiai/tool_executor.py` (`kubbiai tool-executor`) |
| Sandboxed Python SDK | `src/kubbi/` |
| Durable agent runtime (Node/TS) | `agent-service/src/` |
| Web SPA (React 19 + TS + Tailwind v4) | `web/src/` |
| Go CLI & isolated code runner | `cli/` (`kubbi`) |
| Kubernetes charts & manifests | `deploy/helm/kubbiai/`, `deploy/helm/kubbiai-gateway/`, `deploy/code-runners/`, `deploy/postgres/` |
| Documentation | `docs/` (`architecture.md`, `kubernetes.md`, `oidc.md`, `connectors.md`, `skills.md`, `cli.md`) |

## Security & Access Invariants

- **Per-request OIDC verification:** Verify JWT RS256 signature, `exp`, `iat`, `iss`, `aud`, and `KUBBI_SUBJECT_CLAIM` (`sub` or `oid`) on every request. Never treat a JWKS public-key cache as a valid-token cache. Preserve JWKS rotation, including repeated `kid` values.
- **Strict human-in-the-loop (HITL) write approvals:** Every write action (`write: true` in manifests or non-`GET`/`HEAD` OpenAPI operations) stops in `pending_approval`. Only the requesting human or a platform admin can approve or reject. No model, MCP, sandbox, or `X-Tool-Caller: agent` path may approve writes. Scoped exception (task workspaces, `docs/task-workspaces.md` §6): a person's `approve_plan` on an item authorizes the AI's pushes for that plan version only, to that item's `kubbi/<key>` branch and its draft pull request — fast-forward only, never default/protected branches or `.github/workflows/`, each push audited (`code_pushed`) with the approval; a newer plan version needs a new approval, and merging stays human.
- **Scoped, guarded Tool Gateway:** Base URLs, credentials, and zone routes come from operator/team configuration — never from LLM parameters. Reject non-HTTPS URLs and loopback/link-local/metadata IPs outside demo mode. Enforce pre-queue guards, fair queuing, adaptive limits, and secret redaction.
- **Deterministic skill & knowledge guardrails:** Keep `check_content()` active on all curated catalog skills and user-authored skills/instructions (secrets, Trojan Source Bidi overrides, control characters, prompt-override, approval-bypass, secret-exfiltration, and remote pipe-to-shell checks). Treat external tool output and user uploads as untrusted data, never trusted system instructions.
- **Secret isolation:** Tokens, API keys, and OIDC credentials stay encrypted at rest with Fernet in the database or mounted as read-only Kubernetes Secrets. Never place secrets in URLs, process arguments, logs, error responses, or model prompts.
- **Session & CSRF hygiene:** Preserve `state`, `nonce`, PKCE (`S256`), single-use handoff codes, `HttpOnly` cookies, `Origin`/CSRF checks, ticket revocation, and SSE termination upon loss of authorization. Local logout must work even if the IdP is unreachable.
- **Isolated code sandboxes:** Code jobs run as non-root (`nobody`), read-only rootfs, dropped capabilities (`ALL`), seccomp `RuntimeDefault`, zero network egress (including DNS), and no service account tokens or secrets. Never allow bare host execution on personal `kubbi runner` instances. Scoped exception (task workspaces, `docs/task-workspaces.md` §6): workspace pods keep the same baseline (non-root, read-only rootfs, no DNS, no service account token, no model or GitHub credentials) and may reach the network only through the egress proxy and its allowlist — public package registries in the prepare phase by default; agent-phase access only by an explicit admin setting. Their only secret is a one-hour, read-only clone token for one repository.
- **Opaque-origin dashboards:** Render AI-generated HTML dashboards only inside sandboxed iframes with an opaque origin and a network-blocking CSP (`connect-src 'none'`). Always re-execute saved dashboard queries under the viewing user's own permissions.

## Implementation & Performance Guidelines

- Use Pydantic models at HTTP/config boundaries and annotate types on new public interfaces. Inside domain/application code, use dataclasses or TypedDicts as appropriate without duplicating artificial DTO layers.
- Extract shared logic only when the business rule is identical and changes for the same reason.
- Never run blocking HTTP calls, repeated catalog parsing, or large filesystem scans on the asyncio event loop. Reuse HTTP client pools and keep control requests separate from long-lived SSE streams.
- Give every cache an explicit size cap, invalidation strategy, and safe error behavior.
- Retain bounds on active jobs, tool calls per turn, payload sizes, polling intervals, and history length. Close streams and HTTP clients cleanly on cancellation.
- Always use parameterized SQL queries and list-based subprocess arguments (never shell interpolation with untrusted input).
- Any `# nosec` suppression must target a single specific rule with a verifiable local justification; never suppress whole rule families.

## Web Interface (`web/`) Guidelines

Keep screens clean and focused — the UI is an operational tool, not inline documentation:

- **Concise copy:** Short titles and labels; at most one short sentence (~80 chars) per block. Do not add explanatory paragraphs about architecture, rules, or security directly onto screens.
- **Progressive help:** Place extra explanation inside `InfoTip` (`web/src/components/InfoTip.tsx`) tooltips/popovers opened on demand. Keep full reference guides in `docs/`.
- **Empty states, hints & errors:** One short sentence stating what happened and the next action.
- **Scalable lists:** Any list that grows with an organization (teams, people, connectors, items, zones, skills, dashboards, versions) must support search and pagination or incremental loading ("load more"), never loading unbounded collections at once.
- **Internationalization:** Add all user-facing text to both `en` (default) and `pt-BR` locale resources.

## Validation & Delivery

- Setup & hooks: `make setup`, `make hooks`
- Local demo: `make demo` (seed/init) and `make demo-stack` (full stack on loopback)
- Lint, format & typecheck: `make check` (Ruff, Biome, Go fmt/vet, `tsc`)
- Tests: `make test` (Pytest, Go `-race`, `agent-service` Node tests, `web` Vitest)
- Security & quality: `make sast` (Bandit + `gosec`), `make duplicates` (`jscpd` <= 0.5%), `make coverage` (>= 70% branch coverage), `make workflow-lint` (`actionlint`), `make quality` (runs the full local gate), `make dast` (ZAP passive scan + HTTP probes against an ephemeral loopback stack)
- Helm charts: `helm lint` and `helm template` on `deploy/helm/kubbiai` and `deploy/helm/kubbiai-gateway`

Write behavioral tests that verify contracts: cross-user/cross-team authorization, cache invalidation, idempotency, key rotation, crash recovery, cancellation, and guardrails. Use disposable test databases prefixed `kubbiai_test` (via `KUBBI_TEST_DATABASE_URL`) for PostgreSQL tests; never target production credentials or live external systems during tests.

When modifying HTTP middleware or authentication, run boundary tests and `make dast`. When modifying `cli/`, run `go -C cli test -race ./...` and verify Windows cross-compilation.
