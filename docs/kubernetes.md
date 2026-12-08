# Kubernetes Deployment Guide

KubbiAI is built to run in Kubernetes with least-privilege pod security contexts, read-only root filesystems, dropped Linux capabilities, and default-deny `NetworkPolicy` enforcement.

---

## Deployment Components

A production Kubernetes deployment consists of up to five workloads:

1. **PostgreSQL 17+** — Primary persistent database for the Platform API, Tool Gateway queues, work items, knowledge library, and audit trail (use a managed service like CloudNativePG, RDS, or Cloud SQL in production; `deploy/postgres/postgres.yaml` provides a single-replica StatefulSet for dev/pilot).
2. **KubbiAI Core API (`deploy/helm/kubbiai`)** — Central FastAPI service (`component: api`) plus automated schema migration Job (`kubbiai migrate`).
3. **KubbiAI Gateway & Runtime (`deploy/helm/kubbiai-gateway`)** — OIDC login gateway, Web SPA (`/kubbi/app`), Platform API (`/kubbi/platform/api`), and optional `agent-service` (`piPools`) durable runtime pods.
4. **Cluster Tool Executor Workers (`kubbiai tool-executor`)** — Stateless outward-polling Deployments installed in remote clusters or private network zones that host internal tools (SIEM, EDR, firewalls).
5. **Isolated Code Runners (`deploy/code-runners/`)** — Outward-polling runner pods (`pool.yaml`) creating zero-network job pods in a `restricted` namespace, optionally accelerated with `sigs.k8s.io/agent-sandbox` warm pools (`warm-pool.yaml`).

---

## Container Images

KubbiAI builds five container images from the repository root (also published to GHCR by `.github/workflows/publish_images.yml`):

| Image | Dockerfile | Purpose |
| --- | --- | --- |
| `kubbiai` | `Dockerfile` | Python 3.14 API, Gateway, built Web SPA (`/kubbi/app`), and `kubbiai tool-executor` |
| `kubbiai-runtime` | `Dockerfile.pi` | Node 26 + `agent-service` durable runtime (`pi-runtime`) |
| `kubbiai-runner` | `Dockerfile.runner` | Distroless Go binary running `kubbi runner` |
| `kubbiai-sandbox` | `Dockerfile.sandbox` | Pinned Python 3.12 data-science libraries (`numpy`, `pandas`, `matplotlib`, `scipy`, `openpyxl`, `pyyaml`, `tabulate`) + `kubbi sandbox-server` |
| `kubbiai-workspace` | `Dockerfile.workspace` | Task workspaces: Debian slim, git, compilers, mise (installs each repository's toolchain at prepare time) + `kubbi workspace-server` |

```bash
docker build -t ghcr.io/<org>/kubbiai:0.1.0 .
docker build -f Dockerfile.pi -t ghcr.io/<org>/kubbiai-runtime:0.1.0 .
docker build -f Dockerfile.runner -t ghcr.io/<org>/kubbiai-runner:0.1.0 .
docker build -f Dockerfile.sandbox -t ghcr.io/<org>/kubbiai-sandbox:0.1.0 .
docker build -f Dockerfile.workspace -t ghcr.io/<org>/kubbiai-workspace:0.1.0 .
```

---

## Step 1: Namespace & PostgreSQL

Create the target namespace:

```bash
kubectl create namespace kubbiai
```

For production, provision a managed PostgreSQL 17+ database with TLS enabled. For dev/pilot clusters, adapt `deploy/postgres/postgres.yaml`:

```bash
kubectl -n kubbiai create secret generic kubbiai-postgres \
  --from-literal=POSTGRES_USER=kubbiai \
  --from-literal=POSTGRES_PASSWORD='<strong-random-password>' \
  --from-literal=POSTGRES_DB=kubbiai
```

Create the database connection Secret used by the API and migration Job:

```bash
kubectl -n kubbiai create secret generic kubbiai-database \
  --from-literal=KUBBI_DATABASE_URL='postgresql+psycopg://kubbiai:<password>@kubbiai-postgres.kubbiai.svc.cluster.local:5432/kubbiai?sslmode=require'
```

> **Important:** Never expose PostgreSQL to tool executors or code sandboxes. Restrict ingress to port `5432` to the API and migration pods only. Do not use SQLite with multiple replicas or shared volumes in production.

---

## Step 2: OIDC, Encryption & Policy Secrets

Generate a Fernet encryption key (used by the gateway to encrypt session tokens and connector credentials at rest) and create the gateway Secret:

```bash
FERNET_KEY=$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')

kubectl -n kubbiai create secret generic kubbiai-gateway-secret \
  --from-literal=encryption-key="$FERNET_KEY" \
  --from-literal=oidc-client-secret='<your-oidc-client-secret>'
```

If you mount static JWKS public keys instead of fetching `KUBBI_JWKS_URL` dynamically:

```bash
kubectl -n kubbiai create secret generic kubbiai-jwks \
  --from-file=jwks.json=./jwks.json
```

Create the operator-managed policy ConfigMap from `config/policy.example.json`:

```bash
kubectl -n kubbiai create configmap kubbiai-policy \
  --from-file=policy.json=./policy.json
```

> Never mount ConfigMaps with `subPath` if you expect Kubernetes to project updates automatically into running pods.

---

## Step 3: Install Helm Charts

### Core API (`deploy/helm/kubbiai`)

Create `values-api.yaml` (store outside Git if it contains environment-specific details):

```yaml
component: api
replicas: 2
image:
  repository: ghcr.io/<org>/kubbiai
  tag: "0.1.0"
  pullPolicy: IfNotPresent

authProvider: oidc
issuer: https://idp.example.com/realms/kubbiai
jwksUrl: https://idp.example.com/realms/kubbiai/protocol/openid-connect/certs
# Or mount a static JWKS Secret instead of jwksUrl:
# jwksSecret: kubbiai-jwks
audience: kubbiai
subjectClaim: sub # use "oid" for Microsoft Entra ID

policyConfigMap: kubbiai-policy
databaseSecret: kubbiai-database
toolBackend: direct
toolExecutor:
  enabled: false # enable to also deploy in-cluster zone executors via this chart
  zones: []
  tokenSecret: ""

migrations:
  enabled: true
  mode: helm # or "argocd" for sync-wave ordering

resources:
  requests: {cpu: 200m, memory: 256Mi}
  limits: {cpu: "1", memory: 1Gi}

networkPolicy:
  enabled: true
  ingress:
    - from:
        - podSelector:
            matchLabels: {role: gateway}
      ports:
        - {protocol: TCP, port: 8080}
  egress:
    - to:
        - podSelector:
            matchLabels: {app.kubernetes.io/name: kubbiai-postgres}
      ports:
        - {protocol: TCP, port: 5432}
```

Validate and install:

```bash
helm lint deploy/helm/kubbiai -f values-api.yaml
helm upgrade --install kubbiai deploy/helm/kubbiai \
  --namespace kubbiai \
  -f values-api.yaml
```

### Gateway, Web SPA & Agent Runtime (`deploy/helm/kubbiai-gateway`)

Create `values-gateway.yaml`:

```yaml
image:
  repository: ghcr.io/<org>/kubbiai
  tag: "0.1.0"
runtimeEngine: pi
piImage:
  repository: ghcr.io/<org>/kubbiai-runtime
  tag: "0.1.0"

publicUrl: https://kubbiai.example.com
apiUrl: http://kubbiai.kubbiai.svc.cluster.local:8080

authProvider: oidc
issuer: https://idp.example.com/realms/kubbiai
jwksUrl: https://idp.example.com/realms/kubbiai/protocol/openid-connect/certs
# Or mount a static JWKS Secret instead of jwksUrl:
# jwksSecret: kubbiai-jwks
audience: kubbiai
subjectClaim: sub

policyConfigMap: kubbiai-policy
gatewaySecret: kubbiai-gateway-secret

oidc:
  clientId: kubbiai-web
  confidential: true
  authorizationUrl: https://idp.example.com/realms/kubbiai/protocol/openid-connect/auth
  tokenUrl: https://idp.example.com/realms/kubbiai/protocol/openid-connect/token
  scopes: "openid profile email"

model:
  enabled: true
  url: https://models.example.com/v1
  name: gpt-4.1

networkPolicy:
  enabled: true
  gatewayIngress:
    - from:
        - namespaceSelector:
            matchLabels: {kubernetes.io/metadata.name: ingress-nginx}
      ports:
        - {protocol: TCP, port: 8081}
```

Validate and install:

```bash
helm lint deploy/helm/kubbiai-gateway -f values-gateway.yaml
helm upgrade --install kubbiai-gateway deploy/helm/kubbiai-gateway \
  --namespace kubbiai \
  -f values-gateway.yaml
```

### Ingress & SSE Proxy Settings
Route HTTPS traffic for `publicUrl` to the gateway Service (port `8081`). Because Chat, live work updates, and investigations use Server-Sent Events (SSE):
- **Disable response buffering and proxy caching** (e.g., `nginx.ingress.kubernetes.io/proxy-buffering: "off"`).
- **Keep read timeouts well above the 15-second SSE heartbeat** (for example `360s`).
- Terminate TLS at your Ingress controller or Gateway API listener and configure HSTS.

---

## Step 4: Deploy Cluster Tool Executor Workers

For tools inside private Kubernetes zones or segmented datacenters (Elasticsearch, PAN-OS, FortiGate), deploy a stateless `kubbiai tool-executor` Deployment inside that zone.

1. In KubbiAI (**Integrations → Zones**), register the zone (for example `zone-eu-1`) and generate its executor token.
2. Store the token in a Kubernetes Secret inside the target zone cluster:

```bash
kubectl -n kubbiai-zone create secret generic kubbiai-executor-token \
  --from-literal=token='<zone-executor-token>'
```

3. Deploy the stateless worker (initiates outbound HTTPS only; zero open inbound ports):

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: kubbiai-tool-executor
  namespace: kubbiai-zone
spec:
  replicas: 2
  selector:
    matchLabels: {app.kubernetes.io/name: kubbiai-tool-executor}
  template:
    metadata:
      labels: {app.kubernetes.io/name: kubbiai-tool-executor}
    spec:
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        runAsGroup: 10001
        seccompProfile: {type: RuntimeDefault}
      containers:
        - name: executor
          image: ghcr.io/<org>/kubbiai:0.1.0
          args:
            - tool-executor
            - --zone=zone-eu-1
            - --platform=https://kubbiai.example.com
            - --token-file=/run/secrets/executor/token
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities: {drop: [ALL]}
          resources:
            requests: {cpu: 100m, memory: 128Mi}
            limits: {cpu: "1", memory: 512Mi}
          volumeMounts:
            - {name: token, mountPath: /run/secrets/executor, readOnly: true}
      volumes:
        - name: token
          secret: {secretName: kubbiai-executor-token, defaultMode: 0400}
```

- **Hot token rotation:** `kubbiai tool-executor` watches `mtime`/`size`/`inode` of `--token-file` (or `--token-dir/<zone>` when serving comma-separated zones such as `--zone=zone-1,zone-2`). Updating the Kubernetes Secret takes effect automatically without restarting pods.
- **Custom CA:** Mount your internal CA bundle and set `KUBBI_CA_BUNDLE=/run/tls/ca.pem`.

---

## Step 5: Deploy Isolated Code Runners

To run AI-generated Python and Bash scripts inside Kubernetes rather than on user laptops, apply `deploy/code-runners/pool.yaml`:

1. Generate a cluster pool token in KubbiAI (**Integrations → Code Execution → Generate token**) and save it as a Secret:

```bash
kubectl -n kubbiai create secret generic code-runner \
  --from-file=token=./runner-token
```

2. Update the image registry, `PLATFORM_ORIGIN`, `INGRESS_NAMESPACE`, and `API_SERVER_IP` placeholders in `deploy/code-runners/pool.yaml` and apply it:

```bash
kubectl apply -f deploy/code-runners/pool.yaml
```

What `pool.yaml` provisions:
- A dedicated `kubbiai-jobs` namespace enforcing **Pod Security Standard `restricted`**.
- A `ResourceQuota` capping concurrent job pods (`16` pods, `16` CPU, `8Gi` RAM by default).
- A **deny-all `NetworkPolicy`** (`code-jobs-no-network`) blocking all ingress and egress (including DNS) for job pods.
- A minimal namespace-scoped `Role` allowing the `code-runner` Deployment in `kubbiai` to manage only `pods`, `pods/log`, and `configmaps` in `kubbiai-jobs`.
- Optional `--runtime-class=gvisor` (or Kata Containers) for kernel-level isolation.

### Sub-Second Warm Pools (Optional)
If your cluster runs [`sigs.k8s.io/agent-sandbox`](https://github.com/kubernetes-sigs/agent-sandbox) with extensions enabled:

1. Apply `deploy/code-runners/warm-pool.yaml` after `pool.yaml`.
2. Add `--warm-pool=code-sandbox` to the `code-runner` container args (matching `--image` to the `SandboxTemplate` image).

Each warm sandbox runs `kubbi sandbox-server --listen=:8888`, accepts exactly **one** job from `code-runner` (permitted only by the `code-sandbox-from-runners` `NetworkPolicy`), and is destroyed immediately afterwards while the pool replenishes a fresh pod.

### Task Workspaces for the AI's Code (Optional)
Task workspaces let the item's AI read the repository while it writes the spec and plan, and write the approved plan's code, run the project's checks and open a draft pull request ([design](task-workspaces.md)). Without them, the spec and plan turns read code through the GitHub API and execution opens the plan-only pull request as before.

1. Apply `deploy/code-runners/workspaces.yaml` after `pool.yaml`. It creates the `kubbiai-workspaces` namespace (Pod Security `restricted`, its own `ResourceQuota` and `LimitRange`, deny-all `NetworkPolicy` except the egress proxy), the runner's `Role` there, and the egress proxy (`kubbi egress-proxy`) in `kubbiai`.
2. Create the proxy's CA (commands at the top of the manifest): a TLS Secret for the proxy and a `kubbiai-egress-ca` ConfigMap with the certificate for workspace pods.
3. Add `--workspaces=4` and `--workspace-namespace=kubbiai-workspaces` to the `code-runner` args (optionally `--workspace-image`).
4. Workspace pods have no DNS: set `KUBBI_GATEWAY_PLATFORM_WORKSPACE_PROXY` on the gateway to the `kubbiai-egress` Service's ClusterIP and port (`kubectl -n kubbiai get svc kubbiai-egress`).
5. Allowed hosts are managed on the **Network** page; detected toolchains per repository on **Environments**.

Plan approval (`approve_plan`) only appears while a runner with `--workspaces` is polling. A push to the AI's `kubbi/<key>` branch runs the repository's workflows with its secrets, like any contributor's push: keep deployment secrets in GitHub environments with required reviewers.

---

## NetworkPolicies & Health Checks

- **Default-deny policies:** Both Helm charts ship `networkpolicy.yaml` and optional `cilium.yaml` (`CiliumNetworkPolicy` FQDN egress rules for IdP, model providers, and optional sandbox egress allowlists). Ensure your cluster CNI enforces `NetworkPolicy` (e.g., Cilium, Calico).
- **TLS / mTLS:** Set `tls.secretName` (containing `ca.pem`) for custom CAs; enable `tls.mtls: true` (adding `client.pem` and `key.pem`) for mutual TLS between workers and the central API.
- **Health endpoints:**
  - `GET /healthz` — Liveness probe (process responsive).
  - `GET /readyz` — Readiness probe (database and policy loaded).
