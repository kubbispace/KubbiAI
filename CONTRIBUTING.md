# Contributing to KubbiAI

Thank you for your interest in contributing to KubbiAI! All contributions are licensed under the **Apache License 2.0** (see [LICENSE](LICENSE), Section 5).

---

## Prerequisites

Install the following toolchains before developing locally:

- **Python 3.12+** and [`uv`](https://docs.astral.sh/uv/) (CI tests against Python 3.14)
- **Node 24.19+** (`npm`)
- **Go 1.26+**
- Optional: **Docker** or **Podman** (for local container code runners and image builds), **Helm 3.17+** (for chart linting/templating)

## Local Setup

```bash
# 1. Install locked Python, Node, and web dependencies and build the agent runtime
make setup

# 2. Install local pre-commit hooks (Ruff, Bandit, Biome, Go fmt/vet)
make hooks

# 3. Launch the zero-dependency local demo stack
make demo
```

The Web UI is served at `http://127.0.0.1:8081/kubbi/app` and the Platform API at `http://127.0.0.1:8081/kubbi/platform/api`.

---

## Repository Layout

| Directory | Language / Framework | Purpose |
| --- | --- | --- |
| `src/kubbiai/` | Python (FastAPI, SQLAlchemy, Pydantic) | Core API, OIDC gateway, Tool Executor worker, sandbox server |
| `src/kubbiai/platform/` | Python (Modular Monolith) | Bounded contexts: `identity`, `work`, `integrations`, `knowledge`, `automation`, `operations`, `shared` |
| `src/kubbi/` | Python | Sandboxed helper SDK exposed inside code execution environments |
| `web/` | React 19, TypeScript, Tailwind CSS v4, Vitest | Frontend SPA (`en` default + `pt-BR` i18n) |
| `agent-service/` | TypeScript, Node 24, Pi Durable | Durable session runtime for AI conversations |
| `cli/` | Go 1.26+ | `kubbi` user CLI and isolated code runner |
| `deploy/` | Helm 3, Kubernetes YAML | Charts (`deploy/helm/kubbiai`, `deploy/helm/kubbiai-gateway`), PostgreSQL, code-runner pools |
| `tests/` | Pytest | Unit, integration, authorization, and contract tests |

---

## Architectural & Code Standards

### Bounded Contexts (`src/kubbiai/platform/`)
- Keep contexts decoupled: `identity`, `work`, `integrations`, `knowledge`, `automation`, and `operations` may import only from `shared` and their own layers (`domain`, `application`, `adapters`).
- Wire cross-context ports exclusively in the composition root (`src/kubbiai/platform/app.py`).
- Keep pure business logic in `domain/` with zero database or HTTP dependencies.

### Security & Reliability Invariants
- **Never allow model self-approval:** Write actions on connectors or tools must always require an explicit human approval recorded in the database. Never allow MCP, sandbox, or `X-Tool-Caller: agent` paths to approve writes.
- **No secret leakage:** Secrets must stay encrypted at rest (Fernet), loaded from mounted files or secret stores, and redacted from logs, error messages, and tool outputs.
- **Safe I/O & SQL:** Use parameterized SQL queries and list-based subprocess arguments (never shell interpolation). Avoid blocking HTTP or filesystem scans on the async event loop.
- **Minimal `# nosec` suppressions:** Suppress only a specific rule with a concrete local justification; never disable whole rule families.

### Web UI (`web/`) & Internationalization
- **Keep screens concise:** Prefer short headings and single-sentence hints over explanatory paragraphs. Put contextual help inside `InfoTip` tooltips/popovers and full guides in `docs/`.
- **Design for scale:** Any list that grows with an organization (teams, users, items, connectors, zones, skills, dashboards) must use search and pagination or incremental loading.
- **i18n first:** Add user-facing strings to both English (`en`, default) and Brazilian Portuguese (`pt-BR`) locale bundles.

---

## Running Checks and Tests

Before opening a pull request, run the standard local checks:

```bash
make check && make test
```

What these commands verify:
- `make check` — Ruff lint & format (Python), Go format & `go vet`, Biome lint (TypeScript/JavaScript), and `tsc` type checking (`agent-service` and `web`).
- `make test` — Pytest suite (with local fixtures or PostgreSQL via `KUBBI_TEST_DATABASE_URL`), Go tests with `-race`, Node `agent-service` tests, and `web` Vitest tests.

Additional checks run in CI (available locally):

```bash
make sast           # Bandit (Python) and gosec (Go)
make duplicates     # Code duplication threshold check (jscpd <= 0.5%)
make coverage       # Python branch coverage (minimum 70%)
make workflow-lint  # actionlint on .github/workflows/*.yml
make quality        # Runs check, workflow-lint, sast, duplicates, and coverage
make dast           # Authenticated ZAP baseline + HTTP security probes on an ephemeral loopback stack
```

If you modify Helm charts under `deploy/helm/`, validate them locally:

```bash
helm lint deploy/helm/kubbiai
helm lint deploy/helm/kubbiai-gateway
```

> **Note:** PostgreSQL tests must target only a disposable test database (for example `kubbiai_test`). Never run tests against production credentials or external services.

---

## Pull Request Process

1. **Fork and branch** from `main` using a descriptive branch name (e.g., `feat/my-connector`, `fix/oidc-jwks-rotation`).
2. **Write behavioral tests** proving the contract: authorization boundaries, cache invalidation, idempotency, retries, cancellation, or guardrails.
3. **Update documentation** in `docs/` when adding or changing configuration variables, CLI flags, API endpoints, or Helm chart values.
4. **Verify locally** with `make check && make test` (and `make dast` if you touched HTTP middleware, cookies, OIDC, or authorization boundaries).
5. **Open a Pull Request** describing:
   - What changed and why
   - How you verified it (commands run and test scope)
   - Any known limitations or follow-up work
