# Task Workspaces: Running and Testing Any Repository

> **Status:** rollouts 1, 2 and 4 implemented (December 2026); rollout 3 (speed and coverage) is not.
> See [Implementation status](#12-implementation-status) for what was built, where, and how it differs
> from this design.

A task workspace is the place where an AI agent works on a card's code: an ephemeral, isolated pod with
the repository checked out, the exact toolchain the repository asks for, its dependencies installed,
its test services running, and the tools to read, edit, build and test. The result leaves as a branch
and a draft pull request; the workspace itself is always disposable.

It must work for **any** repository a KubbiAI user connects: Node, Go, Python, Java/Kotlin, .NET, Ruby,
Rust, polyglot repositories (a Python service with Node tooling), monorepos, private submodules, private
package registries, and integration tests that need databases or Docker.

---

## 1. Why

Today the card pipeline never sees code:

- The spec and plan turns receive the card text, the conversation, and only the **names** of the
  product's repositories (`platform/automation/domain/drafts.py`, `card_prompt`). They have no tools.
- Repository files reach KubbiAI only through the GitHub REST API, and only knowledge documents
  (`AGENTS.md`, `docs/`, at most 200 files of 256 KB per repository) for the Knowledge library.
- "Execution" commits the plan as a Markdown file on a branch and opens a draft PR
  (`integrations/adapters/github_client.py`, `open_draft_pr`). No code is written and nothing is tested.

The REST API stays the right tool for the Knowledge library and webhooks. It is not a way to develop:
one request per file, installation rate limits, truncated trees on large repositories, one commit per
written file, and no place to build or run tests. Every mature coding agent works on a real checkout
and gets its context by searching that checkout and running the project's own commands (see
[Prior art](#11-prior-art)).

## 2. Goals and non-goals

**Goals**

1. Any repository can be set up with its exact toolchain (`node 20.11.0` from `.nvmrc`, `go 1.25.0` from
   `go.mod`, Python from `.python-version`…) and its locked dependencies, without per-repository work
   from an operator.
2. The agent can run the project's real build, lint and test commands, including tests that need
   services.
3. Code, credentials and networks stay governed by the existing invariants: no secrets in the agent's
   environment, zero egress by default, human approval for writes.
4. Storage is reclaimed automatically at any scale (thousands of repositories and cards).
5. Fast starts: caches, prepared environments and warm pools, so a turn does not reinstall the world.

**Non-goals (for now)**

- Windows-only and macOS-only toolchains (Xcode, MSVC). Linux containers only.
- GPU workloads.
- Long-lived personal development environments (that is Codespaces/Coder territory). Workspaces exist
  for agent turns.

## 3. Overview

```text
 card turn ──► Workspace service (platform/operations) ──► SandboxClaim (agent-sandbox)
                     │                                          │
                     │ 1. resolve environment                   ▼
                     │ 2. prepare (clone, toolchain, deps) ┌──────────────────────────────┐
                     │ 3. agent turn                       │ workspace pod                │
                     │ 4. checks                           │  init: clone (scoped token)  │
                     │ 5. publish (diff → branch → PR)     │  main: kubbi sandbox-server  │
                     ▼                                     │        + repo toolchain      │
           agent loop (agent-service, Pi Durable)  ──exec/read/edit──►  /workspace (emptyDir)│
           model calls through the Model Gateway           │  sidecars: declared services │
                                                           └──────────────────────────────┘
```

Two principles carry the whole design:

- **The brain stays outside, the hands go inside.** The agent loop runs in `agent-service` (durable,
  already used by the platform) and calls workspace tools (`exec`, `read`, `write`, `edit`, `glob`,
  `grep`) on the pod through an extended `kubbi sandbox-server`. Model credentials, the GitHub token and
  the conversation never enter the pod. A crashed pod is replaced; a crashed loop resumes from its log.
- **The branch is the durable state; the workspace is cattle.** Every turn ends by publishing its
  changes. The next turn (a review comment, "request changes") starts a fresh workspace from the PR's
  head commit. Nothing per card needs to survive between turns, so cleanup is simple and safe.

## 4. Resolving the environment

The platform builds an **environment spec** for each repository (and sub-project in a monorepo):
base image, tools with exact versions, setup commands, services, checks, resources and network allowances.
Sources are applied in this order; a higher level wins for the fields it sets:

| Level | Source | Notes |
|---|---|---|
| 1 | Organization/team overrides in KubbiAI | Registry mirrors, CA bundle, resource class, extra allowed domains, version pins for a repository when the repository cannot be changed. |
| 2 | `.kubbi/workspace.yaml` in the repository | KubbiAI's own explicit file (schema in 4.2). |
| 3 | Existing ecosystem files | `.devcontainer/devcontainer.json` (`image`, known `features`, `onCreateCommand`/`updateContentCommand`, `forwardPorts`), `.cursor/environment.json` (`install`), `.openhands/setup.sh`. Read, not required. |
| 4 | Detection from standard files | Section 4.1. Most repositories stop here and need nothing else. |
| 5 | Agent-driven setup | When detection or setup fails, a setup turn with network lets the agent work out the commands; on success it proposes `.kubbi/workspace.yaml` in the PR and the platform keeps it as the repository's learned spec until a human merges or edits it. |
| 6 | Platform defaults | Current LTS toolchains in the universal image. |

### 4.1 Toolchain and dependency detection

Toolchains are installed with **[mise](https://mise.jdx.dev)**, which reads the common version files of
every ecosystem, installs exact versions with checksum verification, supports mirrors and offline use,
and handles several tools at once (polyglot repositories). Railpack, Railway's builder, uses mise the
same way. mise's idiomatic version files are off by default, so the platform enables them per tool.

Precedence inside level 4, highest first, applied the same way to every ecosystem:

1. `mise.toml` / `.tool-versions` (explicit multi-tool pins).
2. Exact pin files:

   | Ecosystem | Files |
   |---|---|
   | Node | `.nvmrc`, `.node-version`, `package.json` `devEngines.runtime` |
   | Go | `go.work`, then `go.mod`: the `toolchain goX.Y.Z` line, else a `go X.Y.Z` line with a patch number; `.go-version` |
   | Python | `.python-version`, `.python-versions`, `runtime.txt`, `Pipfile` `python_version` |
   | Java/Kotlin | `.java-version`, `.sdkmanrc`; Gradle/Maven wrappers pin the build tool |
   | .NET | `global.json` `sdk.version` |
   | Ruby | `.ruby-version`, `Gemfile` `ruby` |
   | Rust | `rust-toolchain.toml` / `rust-toolchain` |

3. Ranges, resolved to the **highest supported release that satisfies them** (not the lowest, which may
   be end-of-life): `package.json` `engines.node`, `pyproject.toml` `requires-python`, a `go 1.x` line
   without a patch, `Cargo.toml` `rust-version`, csproj `TargetFramework`, Maven
   `maven.compiler.release` and Gradle `toolchain.languageVersion` (the last two are KubbiAI additions;
   no existing tool reads them).
4. Platform default (level 6).

Package managers and install commands. Development dependencies are always included: the agent needs
test runners, linters and type checkers, so production-only flags (`--no-dev`, `--only main`, `--prod`,
`NODE_ENV=production`) are never used.

| Detected by | Install |
|---|---|
| `packageManager` / `devEngines.packageManager` in `package.json` | that manager at that version, installed by mise (Corepack is no longer shipped from Node 25) |
| `package-lock.json` / `npm-shrinkwrap.json` | `npm ci`; `npm install` only when there is no lockfile |
| `pnpm-lock.yaml` | `pnpm install --frozen-lockfile --prefer-offline` |
| `yarn.lock` (Yarn 1) / `.yarnrc.yml` (Berry) | `yarn install --frozen-lockfile` / `yarn install --immutable` |
| `bun.lock` / `bun.lockb` | `bun install --frozen-lockfile` |
| `go.mod` / `go.work` | `go mod download` (skipped with `vendor/`); `GOTOOLCHAIN=local` after mise installed the pinned toolchain |
| `uv.lock` | `uv sync --locked` with `UV_PYTHON_DOWNLOADS=never` (mise's Python) |
| `poetry.lock` / `pdm.lock` / `Pipfile.lock` | `poetry install` / `pdm install --check` / `pipenv install --dev --deploy` |
| `requirements*.txt` | `uv pip install -r` into a project virtualenv |
| `Gemfile.lock` | `bundle install` (Bundler from `BUNDLED WITH`) |
| `Cargo.lock` | `cargo fetch` |
| `gradlew` / `mvnw` | the wrapper's dependency resolution (`./gradlew dependencies`, `./mvnw -B dependency:go-offline`) |
| `*.csproj` / `*.sln` | `dotnet restore` |

Monorepos: detection runs per workspace package (npm/pnpm/yarn workspaces, `go.work`, Gradle/Maven
modules); the nearest configuration wins for a sub-project, as in mise.

Git submodules are cloned recursively with the same scoped token (section 6), so the GitHub App
installation must include the submodule repositories.

### 4.2 `.kubbi/workspace.yaml`

Everything is optional; most repositories never need this file. It exists for what detection cannot
know: setup steps beyond installing dependencies, services, and the commands that prove a change works.

```yaml
image: ghcr.io/acme/build-env:2026-11   # optional "bring your own" base image
tools:                                  # mise syntax; overrides detection
  node: 20.11.0
  python: "3.14"
  pnpm: 9.15.0
setup: |                                # heavy, idempotent; baked into prepared environments
  make deps
refresh: |                              # light; runs at the start of every turn after checkout
  pnpm install --frozen-lockfile --prefer-offline
services:                               # sidecars reachable on localhost
  - name: postgres
    image: postgres:19
    env: { POSTGRES_PASSWORD: test }
    ports: [5432]
    ready: pg_isready -h 127.0.0.1
checks:                                 # the gate a turn must pass before publishing
  - name: unit
    run: make test
  - name: lint
    run: pnpm lint
resources: medium                       # small | medium | large (operator-defined classes)
network:
  allow: [downloads.example.com]        # a request, not a grant: applies once a tech lead accepts it (6.1)
container_engine: false                 # true = needs Docker/Compose/Testcontainers (section 7)
```

When the file is absent, `checks` are proposed from what the repository already declares: `Makefile`
targets (`test`, `check`, `lint`), `package.json` scripts (`test`, `lint`, `typecheck`), `go test ./...`
and `go vet ./...`, pytest/tox/nox configuration, and `run:` steps of pull-request CI workflows. Inferred
commands are shown to the agent as hints with their source (the agent also reads `AGENTS.md`); only
declared or confirmed checks become the publish gate.

## 5. Images, caches and prepared environments

**Base images**

- **Universal image** (`kubbi-workspace`): Ubuntu LTS, mise, git, ripgrep, jq, build-essential and
  common native libraries (including `libatomic1` for Node 25+ native modules), with the current LTS of
  the main languages preinstalled so most repositories need no download at all.
- **Bring your own image**: `image:` in `.kubbi/workspace.yaml` or a devcontainer image. The workspace
  server and agent tools live in their own prefix (`/opt/kubbi`) and never shadow the repository's
  toolchain (the OpenHands approach).

**Shared caches** (per cluster, mounted into workspace pods):

| Cache | Content | Eviction |
|---|---|---|
| Toolchains | mise installs, immutable per `tool@version` (`MISE_SHARED_INSTALL_DIRS`), read-only in the agent phase | least recently used beyond a size cap |
| Dependencies | npm cache, pnpm store, Yarn cache, `GOMODCACHE` and Go build cache, uv/pip cache, `~/.m2`, `~/.gradle`, NuGet, Cargo registry | per repository and lockfile hash; 10 GiB per repository, entries unused for 7 days removed first (GitHub Actions cache rules) |
| Git objects | one bare mirror per repository, fetched before each clone | removed after 30 days without use |

Caches are content-addressed and safe to share for reading; writers either lock (Yarn 1) or write to a
per-pod layer that is promoted after a successful prepare.

**Prepared environments** (phase 3). For repositories whose setup is slow, the result of a successful
prepare is captured as an OCI image (built rootless with BuildKit, pushed to the cluster registry),
keyed by base image digest, environment spec hash, lockfile hashes and default-branch commit. Reuse is
tiered: exact key, then same environment spec (re-run `refresh`), then same base image. Rebuilds happen
when the spec or lockfiles change on the default branch, daily for active repositories, or on demand;
a failed build keeps the last good one, and at most two versions are kept (Codespaces prebuild default).
Images are portable across clusters and storage drivers; CSI volume snapshots are an optional backend.

## 6. Phases, network and credentials

| Phase | Runs | Network | Credentials |
|---|---|---|---|
| Clone | init container | GitHub only | GitHub App installation token restricted to the repository (and its submodules), read-only, about one hour; exists only in the init container |
| Prepare | toolchain install, `setup`, dependency install | egress proxy with the **package registries** preset (npm, PyPI, Go proxy and checksum DB, Maven Central, crates.io, RubyGems, NuGet, nodejs.org/dist, go.dev/dl, GitHub release downloads used by mise) plus organization mirrors | none in the pod; private registries are reached through in-cluster pull-through proxies that hold the upstream credentials (Verdaccio/Artifactory/Nexus for npm and Maven, devpi or a PyPI proxy, Athens or a GOPROXY) |
| Agent turn | agent tools through `kubbi sandbox-server` | **none by default**; an operator can allow the registries preset (optionally GET/HEAD only) and per-repository domains | none; the token, model keys and conversation stay outside |
| Checks | declared checks | as in the agent turn | none |
| Publish | platform side | n/a | the platform reads the diff from the pod, commits and pushes through the GitHub integration |

**Invariant change (accepted, December 2026).** KubbiAI's code sandboxes have zero network egress, DNS
included. Task workspaces keep that for the agent turn and checks by default, and relax it in exactly
one place: the prepare phase may reach public package registries over the internet, only through the
egress proxy and its allowlist, with no credentials in the pod. Organizations that run their own
mirrors point the allowlist at them instead. Any agent-phase allowance is an explicit operator setting.
The security invariants in `.github/instructions/kubbiai.instructions.md` gain this exception in the
same change that implements the prepare phase.

Rules carried over from the rest of KubbiAI and from prior art:

- Secrets are never written into the workspace, into prepared images or into logs. Devin documents
  secrets leaking into snapshots when written during setup; prepared environments are built without any.
- Repository configuration is untrusted input: mise runs with `MISE_SAFE`, `MISE_PARANOID` and
  `MISE_CEILING_PATHS`; a committed `mise.local.toml` is ignored; setup scripts run inside the sandbox
  with the same pod restrictions as the agent.
- Workspace pods keep the code-runner baseline: non-root, read-only root filesystem (with writable
  `/workspace`, `/tmp` and cache mounts), all capabilities dropped, seccomp `RuntimeDefault`, no service
  account token, gVisor where available, `NetworkPolicy` allowing only the egress proxy.
- Publishing pushes only to `kubbi/<card-key>` branches and opens or updates a **draft** PR; default
  and protected branches are never written, and history is never rewritten (no force push). Merging
  stays a human action in the code host.
- **The person's approval of the plan authorizes the pushes** of that card's turns to its `kubbi/`
  branch (decision, December 2026); pushes do not become separate approval cards. The approval is
  recorded with the plan version, every push is audited against it, and a new plan version needs a new
  approval. A human review that requests changes authorizes the follow-up turn on the same branch.
  The write-approval invariant in `.github/instructions/kubbiai.instructions.md` gains this scoped
  exception in the same change that implements publishing.

### 6.1 Managing the allowlist

**Who decides.** Both the platform and the teams, in layers, like GitHub's organization and repository
firewall settings for the Copilot agent:

| Level | Who | What they control |
|---|---|---|
| Organization | platform admin | Each setting has three states: on, off, or "teams decide". Prepare phase: the **package registries preset** (maintained and versioned by KubbiAI, shown read-only with its domains) and organization mirrors that replace public registries. Agent phase: off by default. Whether teams may add rules (yes, with admin approval, or no). The organization **deny list**, which always wins. The longest allowed duration of temporary rules. |
| Team | tech lead | Team rules and per-repository rules, within the organization's frame. Organization rules cannot be removed at this level. |
| Repository | maintainers, through `.kubbi/workspace.yaml` | Only **requests**: domains in `network.allow` show as pending until a tech lead accepts them, because repository content is untrusted and any pull request could add a domain. |
| Person | developer | No edits: sees the effective list and requests access from a blocked connection. |

Lists merge downwards, a deny at any level wins, and nothing set above can be removed below. The
defaults of a new installation: registries preset on for prepare, agent phase off, teams may add rules
for prepare only, and agent-phase rules need an admin.

**A rule** has: host, with an explicit "include subdomains" choice (a bare domain and its subdomains are
different entries); an optional URL prefix; methods (read-only `GET`/`HEAD`/`OPTIONS` by default, or
all); phase (prepare, agent or both); scope (repository, team or organization); duration (this run,
N days, or permanent); and a required reason. Validation rejects `*`, bare top-level domains, IP ranges
such as `0.0.0.0/0`, and private, link-local and metadata addresses. Wildcards on shared hosting and
storage suffixes where anyone can create a subdomain or bucket (`*.amazonaws.com`,
`*.blob.core.windows.net`, `*.r2.cloudflarestorage.com`, `*.workers.dev`, tunnel services) are refused
for teams and need a URL prefix or an admin. KubbiAI ships a built-in deny list of paste, file-sharing,
request-capture and tunnel services that only an admin can override.

**Blocked connections drive the list.** The egress proxy records every denied connection: host, port,
method, path, phase, the command or step that made it, card and run.

- **In the run:** the turn shows "2 connections blocked" next to its checks. Each entry has a **Request
  access** button that pre-fills the narrowest rule (exact host, URL prefix, read-only methods), the
  phase, the suggested scope (this repository) and a duration (this run, 7 days, permanent).
- **In the pull request:** the publish step lists blocked connections in the PR body or a comment, as
  the Copilot agent does.
- **On the repository:** an **Observed** tab aggregates blocked hosts with counts, first and last seen,
  and the step, and offers "allow the narrowest rule" to people who can grant it.

**Requests** go to whoever can grant the requested scope (tech lead for repository and team rules, admin
for organization rules or anything outside the frame) through KubbiAI's notifications. The approver
can narrow the rule and shorten the duration; every request keeps its status (pending, approved,
denied, expired), approver and expiry, like Cloudflare Access temporary authentication.

**Learning mode** (prepare phase only, admin-enabled, time-boxed): the first prepare of a new
repository allows everything outside the deny list and records it, then offers the observed hosts as
suggested rules to accept before switching to enforcement, as StepSecurity's audit mode does. The agent
phase never has a learning mode or a "full network for this command" escape hatch.

**Screens.** One **Network** page (`/rede`) that adapts to the person, with labels and one-line
hints, details in `InfoTip`, and every list searchable and paginated:

- *Organization policy* (admin): the registries preset, agent-phase mode, team rules, the longest
  temporary rule, learning mode and the deny list.
- *By repository* (everyone): pick a team and a repository to see what its workspaces reach, each entry
  with its source (Preset, Organization, Team, Repository, temporary until …), and the connections the
  proxy refused, with **Allow** (tech lead, admin) or **Request access** (developer).
- *Requests*: what the person may decide (tech lead, admin) or their own requests.
- *Rules*: search, add and remove within the person's layers.

The platform's own channels (model gateway, tool gateway, the clone and publish steps) never go through
the workspace allowlist; the Network screens say so in an `InfoTip`. Every rule change and decision goes
to the audit log with a diff.

## 7. Services and container engines

- **Sidecar services** (default): containers declared in `services:` run in the same pod and are
  reachable on `127.0.0.1`, like GitHub Actions service containers. This covers databases, caches,
  queues and emulators (PostgreSQL, MySQL, MongoDB, Redis, Kafka, LocalStack…) without Docker.
- **Container engine tier**: repositories that run `docker compose`, build images or use
  Testcontainers set `container_engine: true`. Their workspaces run under a micro-VM `RuntimeClass`
  (Kata Containers or Firecracker), where a Docker daemon inside the VM is safe; a privileged
  Docker-in-Docker pod is never used. Clusters without a micro-VM runtime report the tier as
  unavailable: the agent still works and states which checks it could not run, and the person can run
  those turns on their own computer with `kubbi runner` (which already requires Podman or Docker).

## 8. Lifecycle and cleanup

The workspace lives only during a turn. The card, the branch and the PR carry the state.

| State | What exists | Enter | Leave |
|---|---|---|---|
| Running | workspace pod and its `emptyDir`/ephemeral volume, shared caches mounted | a turn starts (plan approved, review comment, "request changes") | turn ends → **Parked**; deadline → **Failed** → Parked |
| Parked | branch, draft PR, transcript and check results in the database; **nothing in the cluster** | turn published | new turn → Running; 7 days without activity → Dormant; PR closed → Closed |
| Dormant | same as Parked; excluded from warm pools and prepared-image rebuilds | 7 days idle | activity → Running; 30 days → Archived |
| Closed | card history; branch kept during the grace period | PR merged or closed | merged: branch deleted at once; closed unmerged: branch deleted after 7 days (allows reopening) → Archived |
| Archived | database history only | timers | — |

**When everything passes and the PR is approved and merged:** the head branch is deleted immediately
(GitHub's automatic deletion, or the REST API when the setting is off), the card moves to done, any
per-card prepared image or warm volume is deleted, and shared caches are left to their own eviction.
There is no worktree to delete because none outlived its turn.

**Timers (defaults, configurable per organization)**

| Timer | Default | Basis |
|---|---|---|
| Turn hard deadline | 60 min (15–240) | Copilot coding agent's 59-minute cap |
| Idle inside a turn (no tool or model activity) | 30 min | Codespaces idle timeout |
| Failed workspace kept for debugging | 1 h | — |
| Parked → Dormant | 7 days | Actions cache "unused for 7 days" |
| Dormant → Archived | 30 days, notification one day before | Codespaces retention |
| Closed unmerged branch | 7 days | GitHub does nothing on close |
| Prepared environment versions | 2 per repository | Codespaces prebuild default |

**Mechanics**

1. **Database first.** A workspace row (`state`, `card_id`, `repo`, `head_sha`, `last_activity_at`,
   `deadline_at`, `deleting_at`) is written before anything is created in Kubernetes. Every object is
   labelled `kubbi.ai/workspace`, `kubbi.ai/card`, `kubbi.ai/team`, `kubbi.ai/repo`.
2. **Expiry inside the objects.** Each turn is one `SandboxClaim` with `lifecycle.shutdownTime` set to
   the deadline, `ttlSecondsAfterFinished: 0` and `shutdownPolicy: DeleteForeground`, so the
   agent-sandbox controller deletes the pod, its volumes and its service at the exact time without
   scanning. A bare `Sandbox` with the default `Retain` policy never frees its volumes, so the platform
   never relies on it.
3. **Lifecycle executor** (the existing 30 s platform sweep): one indexed query picks due rows,
   locks each, runs an idempotent transition, and writes an audit record (the Coder pattern).
4. **Webhooks for speed, polling for correctness.** `pull_request` (closed, reopened, synchronize),
   review and comment events drive transitions immediately; a daily batched poll of open cards repairs
   lost webhooks.
5. **Orphan sweeper** (every 15 min): lists claims, sandboxes, pods, PVCs, prepared images and volume
   snapshots by label and compares them with the database. A labelled object older than 15 minutes
   whose row is missing or finished is deleted; an active row whose objects disappeared is marked
   Failed and the next turn starts fresh. Deletes per tick are capped; failed deletes back off up to
   24 hours and then alert.
6. **Branch sweeper** (daily): lists `refs/heads/kubbi/*` and deletes refs whose card is archived and no
   open PR uses as head.
7. **Cache eviction** (hourly): size caps and least-recently-used order per cache in section 5; Go's
   build cache trims itself, `pnpm store prune` runs weekly.

**Quotas** (one namespace per team, so owner references and quotas stay within it):

- `ResourceQuota`: concurrent `sandboxclaims` (for example 10), `requests.ephemeral-storage`,
  `requests.storage`, `persistentvolumeclaims`, `count/volumesnapshots`.
- `LimitRange` with an ephemeral-storage default (for example 32 GiB per workspace); without it, quota
  ignores pods that set no request.
- Platform caps: concurrent turns per team and per repository, total cache bytes per team, prepared
  images per repository.

## 9. Rollout

1. **Read-only workspace for planning.** Clone plus read/glob/grep tools (no toolchain, no
   dependencies) for the spec and plan turns. This alone gives plans real file paths and tests, and
   proves clone, cleanup and quotas.
2. **Full workspace.** Detection (section 4.1), universal image, shared caches, sidecar services,
   declared and inferred checks, the agent writing code, and publish to a `kubbi/` branch with a draft
   PR. Lifecycle executor, orphan and branch sweepers.
3. **Speed and coverage.** Agent-driven setup with `.kubbi/workspace.yaml` proposals, prepared
   environment images, per-repository warm pools for busy repositories, and the micro-VM container
   engine tier.
4. **UI.** A repository "Environment" view: detected toolchain and its source, last prepare and its
   duration, checks, and overrides. Labels and one-line hints; details in `InfoTip`.

## 10. Open questions

1. **Agent tools inside the pod.** Extend `kubbi sandbox-server` with file and exec tools, or run an
   existing agent server in the pod and keep only the model outside.
2. **Registry proxies.** Ship default pull-through proxies in the Helm chart, or only document how to
   point the egress proxy at the organization's existing Artifactory/Nexus.
3. **Repository coverage report.** Run detection over every connected repository and show which ones
   need `.kubbi/workspace.yaml` before agents ever touch them (a paginated, searchable list).

## 11. Prior art

| Product | What KubbiAI takes |
|---|---|
| OpenAI Codex cloud ([cloud environments](https://learn.chatgpt.com/docs/environments/cloud-environments), [internet access](https://learn.chatgpt.com/docs/cloud/internet-access), [codex-universal](https://github.com/openai/codex-universal)) | Universal image with many versions per language; setup with internet and agent phase offline by default; registry allowlist preset; secrets only in setup or substituted by a proxy; cached environments invalidated by script, variable or secret changes. codex-universal's version switch takes major versions from variables and ignores repository version files; detection in 4.1 covers that gap. |
| GitHub Copilot coding agent ([environment](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/customize-the-agent-environment), [firewall](https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/customize-the-agent-firewall)) | Ephemeral environment per session; follow-up comments start a new session on the same branch; setup steps plus service containers; firewall for the agent only; 59-minute sessions. |
| Cursor background agents (`.cursor/environment.json`) | Idempotent `install`, a build snapshot of base image + clone + install refreshed when the default branch moves, last good snapshot kept on failure. |
| Devin ([blueprints](https://docs.devin.ai/onboard-devin/environment/blueprints.md)) | Separation of heavy `initialize`, incremental `maintenance` and `knowledge` (commands given as context, not run); warning about secrets baked into snapshots. |
| Google Jules ([environment](https://jules.google/docs/environment/)) | "Run and snapshot" of a setup script; Docker and Compose available in a VM. |
| OpenHands ([software-agent-sdk](https://github.com/OpenHands/software-agent-sdk)) | Agent server layered on any base image in its own prefix; image reuse tiers by lockfile and base image; `.openhands/setup.sh`. |
| GitHub Codespaces prebuilds and [dev containers](https://containers.dev) | `onCreate`/`updateContent` split, prebuilt images, two kept versions, devcontainer `features` as explicit overrides. |
| [Railpack](https://github.com/railwayapp/railpack) and [mise](https://mise.jdx.dev) | Version detection through mise's idiomatic files with mise sandboxed (`MISE_SAFE`, `MISE_PARANOID`, `MISE_CEILING_PATHS`); package manager detection order; install commands and cache directories per ecosystem. |
| Go [toolchains](https://go.dev/doc/toolchain) | The `toolchain` line beats `go`; install it and set `GOTOOLCHAIN=local`. |
| Network allowlists: GitHub Copilot [firewall](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-the-firewall) and [organization settings](https://blog.github.com/changelog/2026-04-03-organization-firewall-settings-for-copilot-cloud-agent/), Claude Code [sandboxing](https://code.claude.com/docs/en/sandboxing), Docker Sandboxes [network policies](https://docs.docker.com/ai/governance/organization/policies/network/), StepSecurity [Harden-Runner](https://docs.stepsecurity.io/harden-runner), Cloudflare Access [temporary authentication](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/temporary-auth/) | Three-state settings per level with lists that merge and deny that wins; URL prefixes and read-only methods; blocked hosts reported in the PR; audit mode that suggests a policy; time-boxed, approved requests. |
| [agent-sandbox](https://github.com/kubernetes-sigs/agent-sandbox), [Coder](https://coder.com/docs/admin/templates/managing-templates/schedule), GitHub Actions [cache](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching) | Claim expiry and foreground deletion; database-driven lifecycle executor with dormancy; 7-day/10 GiB cache eviction. |

## 12. Implementation status

**Built (December 2026)**

| Piece | Where |
|---|---|
| Environment detection (4.1) and `.kubbi/workspace.yaml` (4.2) | `platform/operations/domain/workspace_env.py` |
| Workspace lifecycle on the platform: request, claim (clone token minted then, read-only, one repository), ready, tool calls relayed, close, sweep | `platform/operations/application/workspaces.py`, `adapters/workspace_routes.py` |
| Cluster side: pod per workspace (clone and prepare init containers, workspace server, sidecar services), log tail on a failed prepare, orphan sweep | `cli/runner_workspaces.go` (`kubbi runner --workspaces N --workspace-namespace …`) |
| Agent tools inside the pod (`exec`, `read`, `write`, `edit`, `glob`, `grep`, `changes`), paths confined to the checkout | `cli/workspace_server.go` (`kubbi workspace-server`); answers open question 1 |
| Egress proxy: TLS interception with its own CA, host/method/path rules per workspace and phase, private addresses refused, blocked connections reported | `cli/egress_proxy.go` (`kubbi egress-proxy`) |
| Allowlist (6.1): preset, organization/team/repository rules, requests and approvals, blocked-connection suggestions, the Network page | `platform/operations/{domain,application,adapters}/egress*.py`, `web/src/pages/network/` |
| Rollout 1: spec and plan turns read the item's repositories (bounded research loop, each call a visible step), through a plan workspace or, without a runner, the GitHub API pinned to one commit | `automation/application/generator.py` (`_research`), `integrations/application/repository_code.py` |
| Rollout 2: plan approval (`approve_plan`, by the team's engineers or its tech lead), the code turn in a code workspace, declared or inferred checks with up to two fix rounds, one commit on `kubbi/<key>` through the Git Data API (fast-forward only) and a draft PR, audited with the approval (`code_pushed`); a review that requests changes appears in the item's conversation and starts a follow-up turn on the same branch | `work/application/workflow.py`, `automation/application/runner.py` (`_implement`), `integrations/application/github.py` (`publish_code`) |
| Cleanup: workspaces end with their turn (plus deadline, idle and queue limits in the 30 s sweep); merged `kubbi/` branches are deleted at once, unmerged ones 7 days after the PR closed unless an open PR still uses them | `operations/application/workspaces.py` (`sweep`), `integrations/application/github.py` (`sweep_branches`) |
| Rollout 4: the Environments page (detected toolchain and sources, installs, checks, last workspace), searchable and paged | `web/src/pages/environments/`, `GET /kubbi/platform/api/workspaces/environment` |
| Demo | the fake GitHub's repositories carry Node, Go and Python project files (`demo_assets/repos/project_files.json`); the demo model reads the code through the same tools, so the steps, the plan approval and the Environments page show without a real model |
| Image and manifests | `Dockerfile.workspace`; `deploy/code-runners/workspaces.yaml` (namespace, quota, LimitRange, network policies, RBAC, egress proxy) |

**Differences from the design above**

- **Plain pods, not agent-sandbox claims.** The runner creates one Pod and one Secret per workspace,
  with `activeDeadlineSeconds`, labels, and its own orphan sweep; the platform's sweep ends workspaces
  past their deadline. `SandboxClaim` with `shutdownTime` (section 8, item 2) remains a later option.
- **The agent loop runs in the platform's runner**, not in `agent-service`: bounded rounds and calls,
  older tool results shortened to fit the model's context. A platform restart fails the turn (the
  stale-run sweep) and the person retries; nothing is lost because the branch is the durable state.
- **The image** (`Dockerfile.workspace`) is Debian slim with git, compilers (with Python 3, which
  node-gyp needs to build npm's native modules), common native libraries, a headless Chromium
  (`chrome-headless`, set as `CHROME_BIN` and `PUPPETEER_EXECUTABLE_PATH`, so Karma and Puppeteer
  tests run with no display and download no browser),
  mise and the `kubbi` binary; no language is preinstalled, so every turn's prepare downloads its
  toolchain until shared caches exist.
- **Workspace pods have no DNS.** They reach the proxy by the Service's ClusterIP
  (`KUBBI_GATEWAY_PLATFORM_WORKSPACE_PROXY`); package managers send `CONNECT host` to the proxy, which
  resolves names itself.
- **Java** gets a truststore with the egress CA through `JAVA_TOOL_OPTIONS`, because it ignores
  `SSL_CERT_FILE`.
- **No per-card state.** Nothing outlives a turn except the branch, so the Parked/Dormant/Archived
  states of section 8 have nothing to clean yet; they apply once prepared environments exist.
- **The AI never changes CI workflows** (`.github/workflows/`): those files are refused at publish
  time, and the GitHub App has no `workflows` permission.

**Caveat: CI runs on the AI's branch.** A push to `kubbi/<key>` runs the repository's `pull_request`
and `push` workflows with the repository's secrets, as a person's push would. Keep deployment secrets
in GitHub environments with required reviewers, and treat the AI's draft PR like any contributor's.

**Not built yet:** shared caches and prepared environment images (section 5), warm pools,
agent-driven setup with `.kubbi/workspace.yaml` proposals, the micro-VM container engine tier beyond
setting the RuntimeClass, the repository coverage report (open question 3), and organization-wide
tool overrides in the UI (the platform reads `WorkspaceCode.overrides`, but nothing sets it yet).
