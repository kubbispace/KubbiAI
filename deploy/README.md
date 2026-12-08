# Deploying KubbiAI on Kubernetes with Helm

KubbiAI runs on any standard Kubernetes cluster (1.28+) using Helm 3. All components run non-root with read-only root filesystems, dropped Linux capabilities, and optional Kubernetes NetworkPolicies.

> **Want to test on a local Kubernetes cluster first?** Run `make k8s-up` from the repository root. It creates an isolated `k3d` cluster (without touching `~/.kube/config`) with PostgreSQL 19 (pgvector), an open-source Dex OIDC provider, Traefik HTTPS Ingress, and both KubbiAI Helm charts. Use `make k8s-status` to inspect it and `make k8s-down` to remove it.

## Architecture Overview

| Component | Chart / Manifest | Purpose |
| --- | --- | --- |
| **KubbiAI API** | `deploy/helm/kubbiai` (`api.enabled: true`) | Core REST API, policy enforcement, OIDC JWT verification, job queue, and audit log (backed by PostgreSQL) |
| **KubbiAI Gateway + Agent Runtimes** | `deploy/helm/kubbiai-gateway` | Web SPA (`/kubbi/app`), Platform API (`/kubbi/platform/api`), OIDC sign-in (`/kubbi/auth/start`, `/kubbi/login`), approvals (`/kubbi/approvals`), workspaces (`/kubbi/workspaces`), Pi Durable agent pools, and isolated per-user sandboxes |
| **Cluster / Zone Tool Executor** | `deploy/helm/kubbiai` (`toolExecutor.enabled: true`) | Stateless outbound-only worker (`kubbiai tool-executor`) deployed inside private Kubernetes clusters or network zones to execute Tool Gateway connector calls locally |
| **Code Execution Runners** | `deploy/code-runners/pool.yaml` (+ optional `warm-pool.yaml`) | Network-isolated Kubernetes pod runner (`kubbi runner --isolation=kubernetes`) for AI-generated Python/Bash jobs in a restricted `kubbiai-jobs` namespace |
| **PostgreSQL** | `deploy/postgres/postgres.yaml` (or managed DB) | Persistent database for KubbiAI API and optionally the Gateway |

---

## Prerequisites

- Kubernetes 1.28+ and Helm 3.14+
- An Ingress controller (such as `ingress-nginx` or Gateway API) with TLS termination
- PostgreSQL 15+ (managed service, CloudNativePG, or the included single-instance manifest for dev/staging)
- A standard OpenID Connect (OIDC) Identity Provider (Keycloak, Authentik, Dex, Okta, Auth0, Microsoft Entra ID, Google Workspace, etc.)
- Container images built and pushed to your registry (run `make images` locally, or trigger `.github/workflows/publish_images.yml` to publish to GHCR):
  - `ghcr.io/kubbispace/kubbiai:0.1.0` (`Dockerfile`)
  - `ghcr.io/kubbispace/kubbiai-pi:0.1.0` (`Dockerfile.pi`, pass `--build-arg BASE_IMAGE=<kubbiai-image>`)
  - `ghcr.io/kubbispace/kubbiai-code-runner:0.1.0` (`Dockerfile.runner`)
  - `ghcr.io/kubbispace/kubbiai-sandbox:0.1.0` (`Dockerfile.sandbox`)

---

## 1. Provision Namespace and PostgreSQL

Create the `kubbiai` namespace and PostgreSQL credentials (skip the StatefulSet if you already have managed PostgreSQL):

```bash
kubectl create namespace kubbiai

kubectl -n kubbiai create secret generic kubbiai-postgres \
  --from-literal=POSTGRES_USER=kubbiai \
  --from-literal=POSTGRES_PASSWORD='CHANGE_ME_STRONG_PASSWORD' \
  --from-literal=POSTGRES_DB=kubbiai

kubectl apply -f deploy/postgres/postgres.yaml
```

Create the application database connection Secret consumed by the KubbiAI API chart:

```bash
kubectl -n kubbiai create secret generic kubbiai-database \
  --from-literal=KUBBI_DATABASE_URL='postgresql+psycopg://kubbiai:CHANGE_ME_STRONG_PASSWORD@kubbiai-postgres:5432/kubbiai'
```

Use TLS (`?sslmode=verify-full`) for external or managed PostgreSQL instances. Do not use SQLite with multiple replicas in production.

---

## 2. Configure OIDC and Policy

1. Register an OIDC client in your Identity Provider with callback URL `https://<your-gateway-host>/kubbi/callback`.
2. Note the exact **Issuer URL**, **JWKS URL**, **Authorization URL**, **Token URL**, **Client ID**, **Audience**, and **Client Secret** (if confidential).
3. Publish your workspace & grant policy ConfigMap (starting from `config/policy.example.json`):

```bash
kubectl -n kubbiai create configmap kubbiai-policy \
  --from-file=policy.json=config/policy.example.json
```

> **Note:** Mount ConfigMaps as directories (never `subPath`) so Kubernetes projects updates atomically without requiring pod restarts.

---

## 3. Install the KubbiAI API (`deploy/helm/kubbiai`)

Two ready-to-adapt values files are provided:
- [`deploy/helm/kubbiai/values-dev.yaml`](helm/kubbiai/values-dev.yaml) — development / staging defaults
- [`deploy/helm/kubbiai/values-prod.yaml`](helm/kubbiai/values-prod.yaml) — production defaults with TLS Ingress, NetworkPolicy, and multi-replica API

Install or upgrade with Helm:

```bash
helm upgrade --install kubbiai deploy/helm/kubbiai \
  --namespace kubbiai \
  -f deploy/helm/kubbiai/values-prod.yaml \
  -f /secure/kubbiai-overrides.yaml
```

By default, a `pre-install,pre-upgrade` Helm hook Job runs `kubbiai migrate` before pods roll out. Set `migrations.mode: argocd` when managing releases with ArgoCD (`sync-wave: 1` for migrations, `sync-wave: 2` for the API Deployment).

### OIDC Configuration Reference

| Value | Description |
| --- | --- |
| `oidc.issuer` | Exact OIDC issuer URL (verified against JWT `iss`) |
| `oidc.jwksUrl` | Standard OIDC JWKS endpoint URL (recommended) |
| `oidc.audience` | Expected JWT `aud` claim (default: `kubbiai`) |
| `oidc.clientId` | Registered OIDC client ID |
| `oidc.subjectClaim` | JWT claim identifying users (`sub` or `oid`) |
| `oidc.existingSecret` | Optional Secret with static `jwks.json` (fallback when `oidc.jwksUrl` is empty) |

---

## 4. Install the KubbiAI Gateway & Agent Runtimes (`deploy/helm/kubbiai-gateway`)

Create the gateway encryption key (Fernet key) and OIDC client secret:

```bash
ENCRYPTION_KEY=$(python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')

kubectl -n kubbiai create secret generic kubbiai-gateway-secrets \
  --from-literal=encryption-key="$ENCRYPTION_KEY" \
  --from-literal=oidc-client-secret='CHANGE_ME_OIDC_SECRET'
```

Create per-pool LLM API key secrets (`model-key`) and per-workspace credential secrets (`server-password`, `mcp-key`), then install the gateway chart:

```bash
helm upgrade --install kubbiai-gateway deploy/helm/kubbiai-gateway \
  --namespace kubbiai \
  -f /secure/kubbiai-gateway-values.yaml
```

> **Tip for `WaitForFirstConsumer` StorageClasses (EKS, GKE, AKS, k3s):** Set `model.name` in `provider/model` format (e.g. `openai/gpt-4o-mini`). If deploying initially with `model.enabled: false`, also set `persistence.retain: true` and `persistence.createRuntimeWhenDisabled: false` so `helm install --wait` does not block waiting for an unused 0-replica PVC to bind. For in-cluster HTTP `apiUrl`, use the full Kubernetes Service DNS name (e.g. `http://kubbiai-api.kubbiai.svc.cluster.local:8080`).

The gateway exposes:
- `/kubbi/app` — KubbiAI Web SPA
- `/kubbi/platform/api` — Platform & Tool Gateway API
- `/kubbi/auth/start` & `/kubbi/login` — OIDC + CLI PKCE authentication
- `/kubbi/approvals` — Human approval queue for write actions
- `/kubbi/workspaces` — Authorized workspaces for Web and `kubbi` CLI

### Ingress & SSE Proxy Settings

Both `kubbiai` and `kubbiai-gateway` charts include an optional `networking.k8s.io/v1` `Ingress` template (`ingress.enabled: true`). Because KubbiAI streams live agent output and tool updates via Server-Sent Events (SSE), disable proxy buffering and raise read timeouts above the 300 s stream window:

```yaml
ingress:
  enabled: true
  className: nginx
  annotations:
    nginx.ingress.kubernetes.io/proxy-buffering: "off"
    nginx.ingress.kubernetes.io/proxy-read-timeout: "360"
    nginx.ingress.kubernetes.io/proxy-send-timeout: "360"
```

---

## 5. Deploy Cluster / Zone Tool Executors (`kubbiai tool-executor`)

Connector targets inside private Kubernetes clusters or segmented VPCs never need inbound firewall openings from the central KubbiAI control plane. Instead, deploy a stateless **`kubbiai tool-executor`** Deployment inside each target cluster or zone.

1. In the KubbiAI UI, register the zone and generate its zone token.
2. Store the token in a Kubernetes Secret inside the target cluster:

```bash
# Single zone (mounted at /run/executor/token):
kubectl -n kubbiai create secret generic kubbiai-executor-zone-a \
  --from-file=token=./zone-a.token

# Multiple zones in one worker (mounted at /run/executor/<zone>):
kubectl -n kubbiai create secret generic kubbiai-executor-zones \
  --from-file=zone-a=./zone-a.token \
  --from-file=zone-b=./zone-b.token
```

3. Install a zone-only Helm release (disabling `api.enabled` and enabling `toolExecutor.enabled`):

```bash
helm upgrade --install kubbiai-executor-zone-a deploy/helm/kubbiai \
  --namespace kubbiai --create-namespace \
  --set api.enabled=false \
  --set toolExecutor.enabled=true \
  --set toolExecutor.replicas=2 \
  --set 'toolExecutor.zones={zone-a}' \
  --set toolExecutor.platformUrl=https://kubbiai.example.com \
  --set toolExecutor.existingTokenSecret=kubbiai-executor-zone-a
```

Key properties of `templates/tool-executor.yaml`:
- Runs `kubbiai tool-executor --zone <zones> --platform <url> --token-file /run/executor/token` (or `--token-dir /run/executor` for multiple zones).
- Mounts the Secret directory without `subPath` so rotating the Kubernetes Secret automatically updates the active token with zero pod restarts.
- Enforces `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, `automountServiceAccountToken: false`, and an outbound-only `NetworkPolicy`.

---

## 6. Deploy Code Execution Runners (Optional)

To execute AI-generated Python and Bash jobs inside your Kubernetes cluster instead of (or alongside) users' local `kubbi runner` containers:

1. Generate a cluster pool token (`kbai_*`) in the KubbiAI UI under **Integrations → Code Execution → Generate token**.
2. Create the Secret in the `kubbiai` namespace:

```bash
kubectl -n kubbiai create secret generic code-runner --from-file=token=./token
```

3. Update `--server`, image tags, and the Kubernetes API server CIDR in `deploy/code-runners/pool.yaml`, then apply:

```bash
kubectl apply -f deploy/code-runners/pool.yaml
```

4. *(Optional, sub-second job starts)* Install [`sigs.k8s.io/agent-sandbox`](https://github.com/kubernetes-sigs/agent-sandbox), apply `deploy/code-runners/warm-pool.yaml`, and uncomment `--warm-pool=code-sandbox` in `deploy/code-runners/pool.yaml`:

```bash
kubectl apply -f deploy/code-runners/warm-pool.yaml
```

Job pods run in the `kubbiai-jobs` namespace under `PodSecurity: restricted` with a deny-all `NetworkPolicy` (no egress, no DNS, no ServiceAccount token).

---

## Security & Operations

- **Health probes**: `GET /healthz` verifies process liveness; `GET /readyz` verifies database connectivity and loaded policy.
- **Custom CA / mTLS**: Pass `tls.secretName` (holding `ca.pem`, and optionally `client.pem` + `key.pem` with `tls.mtls: true`) in `deploy/helm/kubbiai`, or `caSecret` in `deploy/helm/kubbiai-gateway`.
- **NetworkPolicies**: Enabled by default in production (`networkPolicy.enabled: true`). Requires a NetworkPolicy-capable CNI (Calico, Cilium, Antrea, etc.). When using Cilium, enable `networkPolicy.cilium.enabled: true` for exact-host FQDN egress allowlists.
- **Backups**: Back up PostgreSQL regularly and snapshot gateway/Pi Durable PVCs (`persistence.retain: true` prevents accidental PVC deletion during uninstall or GitOps pruning).
