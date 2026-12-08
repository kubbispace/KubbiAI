"""Offline validation of KubbiAI's pure Kubernetes manifests and Helm charts."""

import ssl
from pathlib import Path

import yaml

from kubbiai.tool_executor import _resolve_verify

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
CHARTS = (DEPLOY / "helm" / "kubbiai", DEPLOY / "helm" / "kubbiai-gateway")


def test_helm_charts_have_valid_metadata_and_values():
    for chart in CHARTS:
        meta = yaml.safe_load((chart / "Chart.yaml").read_text())
        assert meta["apiVersion"] == "v2"
        assert meta["name"] == chart.name
        assert meta["version"] == "0.1.0"
        values = yaml.safe_load((chart / "values.yaml").read_text())
        assert isinstance(values, dict) and values


def test_kubbiai_chart_ships_oidc_and_cluster_tool_executor():
    chart = DEPLOY / "helm" / "kubbiai"
    values = yaml.safe_load((chart / "values.yaml").read_text())
    assert "oidc" in values
    assert "toolExecutor" in values
    executor_tpl = (chart / "templates" / "tool-executor.yaml").read_text()
    assert "kubbiai" in executor_tpl and "tool-executor" in executor_tpl
    assert "readOnlyRootFilesystem: true" in executor_tpl
    assert "subPath:" not in executor_tpl
    assert (chart / "templates" / "ingress.yaml").is_file()
    assert (chart / "values-dev.yaml").is_file()
    assert (chart / "values-prod.yaml").is_file()


def test_plain_kubernetes_manifests_parse_cleanly():
    for path in (
        DEPLOY / "postgres" / "postgres.yaml",
        DEPLOY / "code-runners" / "pool.yaml",
        DEPLOY / "code-runners" / "warm-pool.yaml",
    ):
        docs = [d for d in yaml.safe_load_all(path.read_text()) if d is not None]
        assert docs, f"No YAML documents in {path}"
        for doc in docs:
            assert "apiVersion" in doc and "kind" in doc


def test_deploy_directory_contains_only_generic_oss_configuration():
    for chart in CHARTS:
        values = yaml.safe_load((chart / "values.yaml").read_text())
        assert "iam" not in values
        assert "securityWorkers" not in values
        assert "tks" not in values
    assert (DEPLOY / "README.md").is_file()


def test_tool_executor_honors_custom_ca_bundle(monkeypatch, tmp_path):
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    ca_file = tmp_path / "ca.pem"
    ca_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setenv("KUBBI_CA_BUNDLE", str(ca_file))
    ctx = _resolve_verify(True)
    assert isinstance(ctx, ssl.SSLContext)
    assert _resolve_verify(False) is False
