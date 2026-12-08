"""Spin up a self-contained local Kubernetes cluster for KubbiAI (k3d + PostgreSQL 19 + Dex OIDC).

Never modifies ~/.kube/config: writes an isolated kubeconfig to .local/k8s/kubeconfig.yaml.

Usage:
    python scripts/local_k8s.py up       # Create k3d cluster + Postgres 19 + Dex OIDC + Helm charts
    python scripts/local_k8s.py status   # Show pods, PVCs, Ingress, and access details
    python scripts/local_k8s.py down     # Delete the local k3d cluster and kubeconfig
"""

from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

REPO = Path(__file__).resolve().parent.parent
LOCAL_DIR = REPO / ".local"
BIN_DIR = LOCAL_DIR / "bin"
STATE_DIR = LOCAL_DIR / "k8s"
KUBECONFIG = STATE_DIR / "kubeconfig.yaml"

CLUSTER = "kubbiai"
NS = "kubbiai"
K3D_VERSION = "v5.9.0"
HELM_VERSION = "v4.3.3"

GW_HOST = "kubbiai.127.0.0.1.nip.io"
IDP_HOST = "idp.127.0.0.1.nip.io"
GW_PORT = 8443
IDP_PORT = 9443
GW_URL = f"https://{GW_HOST}:{GW_PORT}"
IDP_URL = f"https://{IDP_HOST}:{IDP_PORT}"

PG_PASS = "kubbiai-local-pg-2026"
PG_DSN = f"postgresql+psycopg://kubbiai:{PG_PASS}@kubbiai-postgres.{NS}.svc.cluster.local:5432/kubbiai"
OIDC_CLIENT_ID = "kubbiai-web"
OIDC_CLIENT_SECRET = "kubbiai-local-oidc-secret"


def _dex_sub(user_id: str, connector_id: str = "local") -> str:
    """Deterministic Dex OIDC `sub` claim (protobuf encoding of user_id + connector_id)."""
    u, c = user_id.encode(), connector_id.encode()
    raw = b"\x0a" + bytes([len(u)]) + u + b"\x12" + bytes([len(c)]) + c
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


ALICE_SUB = _dex_sub("alice-kubbiai")
BOB_SUB = _dex_sub("bob-kubbiai")


def _arch() -> tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "amd64"
    if system not in ("linux", "darwin"):
        raise SystemExit(f"Unsupported OS for automated local k3d setup: {system}")
    return system, arch


def _ensure_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    # The pinned version is part of the name: bumping K3D_VERSION/HELM_VERSION downloads it again.
    local_bin = BIN_DIR / f"{name}-{K3D_VERSION if name == 'k3d' else HELM_VERSION}"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    os_name, arch = _arch()
    if name == "k3d":
        url = f"https://github.com/k3d-io/k3d/releases/download/{K3D_VERSION}/k3d-{os_name}-{arch}"
        print(f"Downloading k3d {K3D_VERSION} into {local_bin}...")
        with httpx.Client(follow_redirects=True, timeout=120) as client:
            resp = client.get(url)
            resp.raise_for_status()
            local_bin.write_bytes(resp.content)
        local_bin.chmod(0o755)
        return str(local_bin)
    if name == "helm":
        url = f"https://get.helm.sh/helm-{HELM_VERSION}-{os_name}-{arch}.tar.gz"
        print(f"Downloading helm {HELM_VERSION} into {local_bin}...")
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "helm.tar.gz"
            with httpx.Client(follow_redirects=True, timeout=120) as client:
                resp = client.get(url)
                resp.raise_for_status()
                archive.write_bytes(resp.content)
            with tarfile.open(archive, "r:gz") as tar:
                member = tar.getmember(f"{os_name}-{arch}/helm")
                extracted = tar.extractfile(member)
                assert extracted is not None
                local_bin.write_bytes(extracted.read())
        local_bin.chmod(0o755)
        return str(local_bin)
    raise SystemExit(f"Required tool `{name}` not found in PATH. Please install it first.")


def _env() -> dict[str, str]:
    return {**os.environ, "KUBECONFIG": str(KUBECONFIG)}


def _sh(cmd: list[str], *, input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(cmd, env=_env(), input=input_text, text=True, capture_output=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    return res


def _kubectl(*args: str, input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return _sh(["kubectl", *args], input_text=input_text, check=check)


def _generate_ca_and_certs(out: Path):
    """Generates an RFC 5280 strict-X509 local dev CA and TLS server certificates."""
    now = datetime.datetime.now(datetime.UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KubbiAI Local Dev CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    (out / "ca.pem").write_bytes(ca_pem)

    def issue(filename: str, dns_names: list[str]):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_names[0])])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subj)
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=True,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(d) for d in dns_names]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
            )
            .sign(ca_key, hashes.SHA256())
        )
        (out / f"{filename}.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM) + ca_pem)
        (out / f"{filename}.key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )

    issue("kubbiai-tls", [GW_HOST, f"kubbiai-gw-gateway.{NS}.svc.cluster.local"])
    issue("dex-tls", [IDP_HOST, f"dex.{NS}.svc.cluster.local"])


def _bcrypt_hash(password: str) -> str:
    res = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "alpine:3.25",
            "sh",
            "-c",
            f"apk add --no-cache -q apache2-utils && htpasswd -bnBC 10 '' '{password}' | tr -d ':\\n'",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    hashed = res.stdout.strip()
    if not hashed.startswith("$2"):
        raise RuntimeError(f"Failed to generate bcrypt hash: {hashed!r}")
    return hashed


def _apply_secret_files(name: str, files: dict[str, Path], *, secret_type: str = "generic"):
    cmd = ["kubectl", "-n", NS, "create", "secret", secret_type, name]
    if secret_type == "tls":
        cmd += [f"--cert={files['tls.crt']}", f"--key={files['tls.key']}"]
    else:
        for key, path in files.items():
            cmd.append(f"--from-file={key}={path}")
    cmd += ["--dry-run=client", "-o", "yaml"]
    _kubectl("apply", "-f", "-", input_text=_sh(cmd).stdout)


def _apply_secret_literals(name: str, literals: dict[str, str]):
    cmd = ["kubectl", "-n", NS, "create", "secret", "generic", name]
    for key, value in literals.items():
        cmd.append(f"--from-literal={key}={value}")
    cmd += ["--dry-run=client", "-o", "yaml"]
    _kubectl("apply", "-f", "-", input_text=_sh(cmd).stdout)


def cmd_up(skip_build: bool = False):
    for required in ("docker", "kubectl"):
        if not shutil.which(required):
            raise SystemExit(f"`{required}` is required in PATH.")
    k3d = _ensure_tool("k3d")
    helm = _ensure_tool("helm")
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Create isolated k3d cluster if not already running.
    clusters = _sh([k3d, "cluster", "list", "-o", "json"]).stdout
    exists = any(c.get("name") == CLUSTER for c in json.loads(clusters or "[]"))
    if not exists:
        print(f"[1/7] Creating isolated local k3d cluster `{CLUSTER}` (leaves ~/.kube/config untouched)...")
        _sh(
            [
                k3d,
                "cluster",
                "create",
                CLUSTER,
                "--servers",
                "1",
                "--port",
                f"{GW_PORT}:443@loadbalancer",
                "--port",
                f"{IDP_PORT}:{IDP_PORT}@loadbalancer",
                "--kubeconfig-update-default=false",
                "--wait",
            ]
        )
    else:
        print(f"[1/7] Reusing existing local k3d cluster `{CLUSTER}`...")

    KUBECONFIG.write_text(_sh([k3d, "kubeconfig", "get", CLUSTER]).stdout)
    KUBECONFIG.chmod(0o600)
    _kubectl(
        "-n",
        "kube-system",
        "rollout",
        "status",
        "deploy/coredns",
        "deploy/local-path-provisioner",
        "--timeout=90s",
    )
    _kubectl(
        "-n", "kube-system", "wait", "--for=condition=complete", "job/helm-install-traefik", "--timeout=90s"
    )

    # 2. Build (unless skipped) and import local Docker images into k3d.
    if not skip_build:
        print("[2/7] Building local KubbiAI images (kubbiai:0.1.0, kubbiai-pi:0.1.0)...")
        subprocess.run(
            ["docker", "build", "-q", "-t", "kubbiai:0.1.0", "-f", "Dockerfile", "."], cwd=REPO, check=True
        )
        subprocess.run(
            [
                "docker",
                "build",
                "-q",
                "-t",
                "kubbiai-pi:0.1.0",
                "--build-arg",
                "BASE_IMAGE=kubbiai:0.1.0",
                "-f",
                "Dockerfile.pi",
                ".",
            ],
            cwd=REPO,
            check=True,
        )
    print("      Importing images into k3d...")
    _sh([k3d, "image", "import", "-c", CLUSTER, "kubbiai:0.1.0", "kubbiai-pi:0.1.0"])

    # 3. Namespace + local Dev CA & TLS certs.
    print("[3/7] Creating namespace `kubbiai` and local Dev CA / TLS certificates...")
    _generate_ca_and_certs(STATE_DIR)
    ns_manifest = (
        f"apiVersion: v1\nkind: Namespace\nmetadata:\n  name: {NS}\n"
        f"  labels:\n    kubernetes.io/metadata.name: {NS}\n"
    )
    _kubectl("apply", "-f", "-", input_text=ns_manifest)
    _apply_secret_files("kubbiai-ca", {"ca.pem": STATE_DIR / "ca.pem"})
    _apply_secret_files(
        "kubbiai-tls",
        {"tls.crt": STATE_DIR / "kubbiai-tls.crt", "tls.key": STATE_DIR / "kubbiai-tls.key"},
        secret_type="tls",
    )
    _apply_secret_files(
        "dex-tls",
        {"tls.crt": STATE_DIR / "dex-tls.crt", "tls.key": STATE_DIR / "dex-tls.key"},
        secret_type="tls",
    )

    # 4. PostgreSQL 19 (with pgvector) StatefulSet from deploy/postgres/postgres.yaml.
    print("[4/7] Deploying PostgreSQL 19 StatefulSet (deploy/postgres/postgres.yaml)...")
    _apply_secret_literals(
        "kubbiai-postgres",
        {"POSTGRES_USER": "kubbiai", "POSTGRES_PASSWORD": PG_PASS, "POSTGRES_DB": "kubbiai"},
    )
    _apply_secret_literals(
        "kubbiai-database",
        {"KUBBI_DATABASE_URL": PG_DSN, "KUBBI_GATEWAY_DATABASE_URL": PG_DSN},
    )
    _kubectl("apply", "-f", str(REPO / "deploy/postgres/postgres.yaml"))
    ready = _kubectl(
        "-n", NS, "rollout", "status", "statefulset/kubbiai-postgres", "--timeout=180s", check=False
    )
    if ready.returncode != 0:
        logs = _kubectl("-n", NS, "logs", "statefulset/kubbiai-postgres", "--tail=20", check=False).stdout
        if "database files are incompatible" in logs:
            # The volume keeps the data of another PostgreSQL major (e.g. 17 before the move to 19).
            raise SystemExit(
                "PostgreSQL's volume was created by another major version. Local data cannot be "
                "upgraded in place: run `make k8s-down` (deletes the local cluster and its data), "
                "then `make k8s-up`."
            )
        raise SystemExit("PostgreSQL did not become ready:\n" + logs)

    # 5. Open-source Dex OIDC Identity Provider (TLS + PKCE + local test users).
    print("[5/7] Deploying Dex open-source OIDC provider (TLS on port 9443)...")
    pw_hash = _bcrypt_hash("kubbiai123")
    dex_yaml = f"""
apiVersion: v1
kind: ConfigMap
metadata:
  name: dex-config
  namespace: {NS}
data:
  config.yaml: |
    issuer: {IDP_URL}
    storage:
      type: memory
    web:
      https: 0.0.0.0:{IDP_PORT}
      tlsCert: /etc/dex/tls/tls.crt
      tlsKey: /etc/dex/tls/tls.key
    oauth2:
      skipApprovalScreen: true
    enablePasswordDB: true
    staticPasswords:
      - email: "alice@kubbiai.local"
        hash: "{pw_hash}"
        username: "Alice Chen"
        userID: "alice-kubbiai"
      - email: "bob@kubbiai.local"
        hash: "{pw_hash}"
        username: "Bob Silva"
        userID: "bob-kubbiai"
    staticClients:
      - id: {OIDC_CLIENT_ID}
        secret: {OIDC_CLIENT_SECRET}
        name: "KubbiAI Platform"
        redirectURIs:
          - "{GW_URL}/kubbi/callback"
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: dex
  namespace: {NS}
  labels:
    app.kubernetes.io/name: dex
spec:
  replicas: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: dex
  template:
    metadata:
      labels:
        app.kubernetes.io/name: dex
    spec:
      containers:
        - name: dex
          image: ghcr.io/dexidp/dex:v2.46.1
          args: ["dex", "serve", "/etc/dex/config.yaml"]
          ports:
            - name: https
              containerPort: {IDP_PORT}
          volumeMounts:
            - name: config
              mountPath: /etc/dex/config.yaml
              subPath: config.yaml
            - name: tls
              mountPath: /etc/dex/tls
              readOnly: true
      volumes:
        - name: config
          configMap:
            name: dex-config
        - name: tls
          secret:
            secretName: dex-tls
---
apiVersion: v1
kind: Service
metadata:
  name: dex
  namespace: {NS}
  labels:
    app.kubernetes.io/name: dex
spec:
  type: LoadBalancer
  selector:
    app.kubernetes.io/name: dex
  ports:
    - name: https
      port: {IDP_PORT}
      targetPort: {IDP_PORT}
---
apiVersion: v1
kind: Service
metadata:
  name: traefik-8443
  namespace: kube-system
spec:
  selector:
    app.kubernetes.io/instance: traefik-kube-system
    app.kubernetes.io/name: traefik
  ports:
    - name: websecure
      port: {GW_PORT}
      targetPort: websecure
"""
    _kubectl("apply", "-f", "-", input_text=dex_yaml)
    _kubectl("-n", NS, "rollout", "restart", "deployment/dex")
    _kubectl("-n", NS, "rollout", "status", "deployment/dex", "--timeout=120s")

    # Map local nip.io hostnames inside CoreDNS so pods reach Dex & Traefik on identical HTTPS URLs.
    dex_ip = _kubectl("-n", NS, "get", "svc", "dex", "-o", "jsonpath={.spec.clusterIP}").stdout.strip()
    traefik_ip = _kubectl(
        "-n", "kube-system", "get", "svc", "traefik-8443", "-o", "jsonpath={.spec.clusterIP}"
    ).stdout.strip()
    cm = json.loads(_kubectl("-n", "kube-system", "get", "cm", "coredns", "-o", "json").stdout)
    lines = [
        ln for ln in cm["data"].get("NodeHosts", "").splitlines() if IDP_HOST not in ln and GW_HOST not in ln
    ]
    lines += [f"{dex_ip} {IDP_HOST}", f"{traefik_ip} {GW_HOST}"]
    cm["data"]["NodeHosts"] = "\n".join(lines) + "\n"
    _kubectl("apply", "-f", "-", input_text=json.dumps(cm))
    _kubectl("-n", "kube-system", "rollout", "restart", "deployment/coredns")
    _kubectl("-n", "kube-system", "rollout", "status", "deployment/coredns", "--timeout=60s")

    for _ in range(30):
        try:
            r = httpx.get(
                f"{IDP_URL}/.well-known/openid-configuration", verify=str(STATE_DIR / "ca.pem"), timeout=3.0
            )
            if r.status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    else:
        raise RuntimeError(f"Dex OIDC discovery did not become ready at {IDP_URL}")

    # 6. Policy ConfigMap & Secrets.
    print("[6/7] Installing KubbiAI Helm charts (`deploy/helm/kubbiai` + `deploy/helm/kubbiai-gateway`)...")
    policy = {
        "identities": {
            ALICE_SUB: {
                "kind": "human",
                "grants": [
                    {
                        "tenant": "team-a",
                        "edge": "zone-local",
                        "roles": ["analyst", "auditor"],
                        "tools": ["inventory.host", "elk.logs", "cloudflare.block_ip"],
                    }
                ],
            },
            BOB_SUB: {
                "kind": "human",
                "grants": [
                    {
                        "tenant": "team-a",
                        "edge": "zone-local",
                        "roles": ["analyst"],
                        "tools": ["inventory.host", "elk.logs"],
                    }
                ],
            },
        },
        "assets": [
            {
                "id": "cluster-local-01",
                "tenant": "team-a",
                "edge": "zone-local",
                "label": "Local k3d Cluster",
                "hostname": "k3d-kubbiai-server-0",
                "inventory_id": "k3d-local-01",
                "ip_address": "172.21.0.2",
            }
        ],
    }
    _kubectl(
        "apply",
        "-f",
        "-",
        input_text=json.dumps(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "kubbiai-policy", "namespace": NS},
                "data": {"policy.json": json.dumps(policy, indent=2)},
            }
        ),
    )

    if _kubectl("-n", NS, "get", "secret", "kubbiai-gateway-secret", check=False).returncode != 0:
        _apply_secret_literals(
            "kubbiai-gateway-secret",
            {"encryption-key": Fernet.generate_key().decode(), "oidc-client-secret": OIDC_CLIENT_SECRET},
        )
    if _kubectl("-n", NS, "get", "secret", "kubbiai-ws-alice", check=False).returncode != 0:
        _apply_secret_literals(
            "kubbiai-ws-alice",
            {"server-password": secrets.token_hex(16), "mcp-key": secrets.token_hex(16)},
        )
    _apply_secret_literals("kubbiai-model-team-a", {"model-key": "configure-real-provider-in-ui"})

    api_values = f"""
image:
  repository: kubbiai
  tag: "0.1.0"
  pullPolicy: Never
api:
  enabled: true
  replicas: 1
oidc:
  issuer: {IDP_URL}
  jwksUrl: {IDP_URL}/keys
  audience: {OIDC_CLIENT_ID}
  clientId: {OIDC_CLIENT_ID}
  subjectClaim: sub
toolGateway:
  backend: direct
  policyConfigMap: kubbiai-policy
  zone: zone-local
database:
  existingSecret: kubbiai-database
  secretKey: KUBBI_DATABASE_URL
tls:
  secretName: kubbiai-ca
migrations:
  enabled: true
  mode: helm
networkPolicy:
  enabled: true
  ingress:
    - from:
        - podSelector:
            matchLabels:
              role: gateway
      ports:
        - protocol: TCP
          port: 8080
  egress:
    - to:
        - podSelector:
            matchLabels:
              app.kubernetes.io/name: kubbiai-postgres
      ports:
        - protocol: TCP
          port: 5432
    - to:
        - podSelector:
            matchLabels:
              app.kubernetes.io/name: dex
      ports:
        - protocol: TCP
          port: {IDP_PORT}
"""
    (STATE_DIR / "kubbiai-values.yaml").write_text(api_values)
    _sh(
        [
            helm,
            "upgrade",
            "--install",
            "kubbiai",
            str(REPO / "deploy/helm/kubbiai"),
            "-n",
            NS,
            "-f",
            str(STATE_DIR / "kubbiai-values.yaml"),
            "--wait",
            "--timeout",
            "180s",
        ]
    )

    gw_values = f"""
image:
  repository: kubbiai
  tag: "0.1.0"
  pullPolicy: Never
piImage:
  repository: kubbiai-pi
  tag: "0.1.0"
publicUrl: {GW_URL}
apiUrl: http://kubbiai-api.{NS}.svc.cluster.local:8080
gatewaySecret: kubbiai-gateway-secret
caSecret: kubbiai-ca
oidc:
  issuer: {IDP_URL}
  jwksUrl: {IDP_URL}/keys
  audience: {OIDC_CLIENT_ID}
  clientId: {OIDC_CLIENT_ID}
  subjectClaim: sub
  confidential: true
  authorizationUrl: {IDP_URL}/auth
  tokenUrl: {IDP_URL}/token
  scopes: "openid profile email"
toolGateway:
  backend: direct
  policyConfigMap: kubbiai-policy
  platformAdmins:
    - {ALICE_SUB}
database:
  existingSecret: kubbiai-database
  secretKey: KUBBI_GATEWAY_DATABASE_URL
model:
  enabled: true
  url: https://api.openai.com/v1
  name: openai/gpt-4o-mini
piPools:
  - id: team-a
    modelSecret: kubbiai-model-team-a
workspaces:
  - id: alice-ws
    subject: {ALICE_SUB}
    assetId: cluster-local-01
    isolationGroup: team-a
    publicUrl: {GW_URL}
    secret: kubbiai-ws-alice
ingress:
  enabled: true
  className: traefik
  hosts:
    - host: {GW_HOST}
      paths:
        - path: /
          pathType: Prefix
  tls:
    - secretName: kubbiai-tls
      hosts:
        - {GW_HOST}
networkPolicy:
  enabled: true
  gatewayIngress:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: kube-system
      ports:
        - protocol: TCP
          port: 8081
  gatewayEgress:
    - to:
        - podSelector:
            matchLabels:
              app.kubernetes.io/component: api
      ports:
        - protocol: TCP
          port: 8080
    - to:
        - podSelector:
            matchLabels:
              app.kubernetes.io/name: kubbiai-postgres
      ports:
        - protocol: TCP
          port: 5432
    - to:
        - podSelector:
            matchLabels:
              app.kubernetes.io/name: dex
      ports:
        - protocol: TCP
          port: {IDP_PORT}
    - ports:
        - protocol: TCP
          port: 443
        - protocol: TCP
          port: {GW_PORT}
"""
    (STATE_DIR / "gateway-values.yaml").write_text(gw_values)
    _sh(
        [
            helm,
            "upgrade",
            "--install",
            "kubbiai-gw",
            str(REPO / "deploy/helm/kubbiai-gateway"),
            "-n",
            NS,
            "-f",
            str(STATE_DIR / "gateway-values.yaml"),
            "--wait",
            "--timeout",
            "180s",
        ]
    )

    print("[7/7] KubbiAI is running on your local Kubernetes cluster!\n")
    cmd_status()


def cmd_status():
    if not KUBECONFIG.is_file():
        print("Local k3d cluster is not initialized. Run: make k8s-up")
        return
    print(_kubectl("-n", NS, "get", "pods,pvc,ingress,svc").stdout)
    print(f"KubbiAI Web UI : {GW_URL}/kubbi/app")
    print("OIDC Login     : alice@kubbiai.local / kubbiai123 (admin) | bob@kubbiai.local / kubbiai123")
    print(f"Local Dev CA   : {STATE_DIR / 'ca.pem'}")
    print(f"Kubeconfig     : export KUBECONFIG={KUBECONFIG}")


def cmd_down():
    # The same k3d `up` uses (downloaded when missing): a cluster is never left behind silently.
    k3d = _ensure_tool("k3d")
    clusters = json.loads(_sh([k3d, "cluster", "list", "-o", "json"]).stdout or "[]")
    if any(c.get("name") == CLUSTER for c in clusters):
        _sh([k3d, "cluster", "delete", CLUSTER])
        print(f"Local k3d cluster `{CLUSTER}` removed.")
    else:
        print(f"No local k3d cluster `{CLUSTER}`.")
    if KUBECONFIG.is_file():
        KUBECONFIG.unlink()


def main():
    parser = argparse.ArgumentParser(description="Manage a local KubbiAI Kubernetes cluster (k3d).")
    sub = parser.add_subparsers(dest="action", required=True)
    up_p = sub.add_parser("up", help="Create local k3d cluster with Postgres 19, Dex OIDC, and KubbiAI")
    up_p.add_argument("--skip-build", action="store_true", help="Reuse existing local Docker images")
    sub.add_parser("status", help="Show local cluster pods, PVCs, and access URLs")
    sub.add_parser("down", help="Delete the local k3d cluster")
    args = parser.parse_args()
    if args.action == "up":
        cmd_up(skip_build=args.skip_build)
    elif args.action == "status":
        cmd_status()
    elif args.action == "down":
        cmd_down()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
