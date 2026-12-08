# Deploying ARTEX Alongside KubbiAI (Kubernetes)

This directory contains a hardened Helm values overlay for deploying [`BaaRai/ARTEX`](https://github.com/BaaRai/ARTEX) in a **dedicated, isolated Kubernetes namespace (`artex-sec`)** alongside KubbiAI (Kubernetes `>= 1.31` with a NetworkPolicy-enforcing CNI such as Cilium or Calico).

> **Security boundary:** Never deploy ARTEX in the same namespace or database as KubbiAI. Keep `ARTEX_SANDBOX=required` and `ARTEX_RUNNER_BACKEND=kubernetes` enabled so every worker command runs in a disposable pod behind its own `artex-egress-proxy` with `ValidatingAdmissionPolicy` enforcement.

## 1. Create the Isolated Namespace and Secret

```bash
kubectl create namespace artex-sec

kubectl -n artex-sec create secret generic artex-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
  --from-literal=ARTEX_RUNNER_TOKEN="$(openssl rand -hex 32)" \
  --from-literal=ARTEX_SECRET_KEY="$(openssl rand -hex 32)"
```

Optionally include an LLM API key (`OPENAI_API_KEY` or `ANTHROPIC_API_KEY`) or point ARTEX at your organization's internal OpenAI-compatible gateway inside `values-kubbiai.yaml`.

## 2. Install ARTEX Using Its Official Helm Chart + KubbiAI Overlay

```bash
git clone --depth 1 https://github.com/BaaRai/ARTEX.git /tmp/artex-chart

helm upgrade --install artex /tmp/artex-chart/deploy/helm/artex \
  --namespace artex-sec \
  --values deploy/artex/values-kubbiai.yaml \
  --set images.tag="<pinned-release-tag>" \
  --atomic
```

Retrieve the one-time setup token to initialize the panel password:

```bash
kubectl -n artex-sec logs deployment/artex-panel | grep "Setup token"
```

## 3. Connect ARTEX in KubbiAI

1. Open **KubbiAI → Integrations → Alert sources → ARTEX Security → Connect**.
2. Set **ARTEX Panel URL**:
   - Same cluster (central): `https://artex-panel.artex-sec.svc.cluster.local:8787` (via internal TLS proxy/mesh) or reach it from a private zone via `kubbiai tool-executor`.
   - Remote private cluster/DMZ: select the zone's **Edge** (`kubbiai tool-executor` runs outbound-only inside that cluster).
3. Enter username `ARTEX`, your initialized panel password, and an optional **Webhook secret**.
4. In **ARTEX → Notifications → Webhook**, paste the KubbiAI webhook URL shown in the connection's `<InfoTip>` popover and set the `X-Webhook-Secret` header.
5. Configure **Limits & queue** (`conservador` preset recommended for production environments).
