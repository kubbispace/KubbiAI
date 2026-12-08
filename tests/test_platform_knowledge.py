"""Knowledge library: scopes, reviews, promotion, versions, ingestion of each format, secrets,
search and read (docs/arquitetura/contratos/conhecimento.md)."""

import io
import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import edit_policy
from tests.platform_fixtures import ADMIN, API, ORIGIN, OTHER, THIRD, build_env, organization

FOURTH = "demo-fourth"
K = "/knowledge"
RUNBOOK = """# Runbook DDoS

Procedimento do SOC para ataques volumétricos contra clientes da KubbiAI Cloud.

## Detecção

O alerta chega pelo Arbor quando o tráfego passa de 5 Gbps por mais de dois minutos.

## Mitigação

### Arbor

Ative a contramedida TMS do Arbor e redirecione o prefixo do cliente para a limpeza.

| Etapa | Responsável |
| --- | --- |
| Ativar TMS | Plantão SecOps |
| Avisar cliente | SOC |
"""


@pytest.fixture
def kb(environment):
    def add_fourth(policy):
        policy["identities"][FOURTH] = json.loads(json.dumps(policy["identities"][OTHER]))

    edit_policy(environment, add_fourth)
    env = build_env(environment, platform_curators=[FOURTH])
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        org = organization(env)
        # DevSec: third (tech lead) and other (dev); SecOps: admin (po), other and fourth (devs).
        env.post(
            ADMIN,
            f"/teams/{org['devsec']['id']}/members",
            {"subject": OTHER, "display_name": "B", "role": "dev"},
        )
        env.post(
            ADMIN,
            f"/teams/{org['secops']['id']}/members",
            {"subject": FOURTH, "display_name": "D", "role": "dev"},
        )
        env.org = org
        yield env


def create(env, subject, **body):
    response = env.post(
        subject,
        K + "/resources",
        {"kind": "document", "title": "Runbook DDoS", "content_md": RUNBOOK, **body},
    )
    env.settle()
    return response


def upload(env, subject, name, content, **fields):
    response = env.client.post(
        API + K + "/resources",
        files={"file": (name, content)},
        data={
            "kind": "document",
            "title": name,
            "scope": "personal",
            **{k: str(v) for k, v in fields.items()},
        },
        headers=env.headers(subject),
    )
    env.settle()
    return response


def search(env, subject, q, **params):
    return env.get(subject, K + "/search", params={"q": q, **params}).json()["data"]


def found(env, subject, q, **params) -> set[int]:
    """Resources among the hits (search answers per section, so one resource may come back twice)."""
    return {r["resource_id"] for r in search(env, subject, q, limit=50, **params)}


def test_scopes_keep_teams_and_people_apart(kb):
    devsec, secops = kb.org["devsec"]["id"], kb.org["secops"]["id"]
    personal = create(kb, OTHER, scope="personal", title="Minhas notas de DDoS").json()
    assert personal["status"] == "active"
    team = create(kb, OTHER, scope="team", team_id=devsec, title="Runbook DDoS do DevSec").json()
    assert team["status"] == "pending"
    rid = team["id"]
    # Pending: the author and the team's tech lead see it; another team does not.
    assert kb.get(THIRD, f"{K}/resources/{rid}").status_code == 200
    assert kb.get(FOURTH, f"{K}/resources/{rid}").status_code == 404
    assert kb.get(THIRD, f"{K}/resources/{personal['id']}").status_code == 404
    assert kb.get(ADMIN, f"{K}/resources/{personal['id']}").status_code == 200
    review = kb.get(THIRD, K + "/reviews", params={"status": "pending"}).json()["data"][0]
    assert review["can_decide"] and kb.post(THIRD, f"{K}/reviews/{review['id']}/approve").status_code == 200
    # Active team knowledge: team members find it; the other team never ranks it, whatever the query.
    assert found(kb, THIRD, "contramedida TMS Arbor") == {rid}
    assert found(kb, FOURTH, "contramedida TMS Arbor DevSec") == set()
    assert found(kb, OTHER, "contramedida TMS Arbor") == {personal["id"], rid}
    titles = {r["title"] for r in kb.get(FOURTH, K + "/resources").json()["data"]}
    assert titles == set()
    secops_doc = create(kb, FOURTH, scope="team", team_id=secops, title="Runbook SecOps").json()
    assert kb.get(THIRD, f"{K}/resources/{secops_doc['id']}").status_code == 404


def test_review_rules_and_promotion(kb):
    devsec = kb.org["devsec"]["id"]
    team = create(kb, THIRD, scope="team", team_id=devsec, title="Guia do tech lead").json()
    (own,) = kb.get(THIRD, K + "/reviews", params={"status": "pending"}).json()["data"]
    # The tech lead wrote it: nobody decides their own request; a dev of the team cannot decide.
    assert kb.post(THIRD, f"{K}/reviews/{own['id']}/approve").json() == {"detail": "own_request"}
    assert kb.post(OTHER, f"{K}/reviews/{own['id']}/approve").status_code in (403, 404)
    assert kb.get(OTHER, f"{K}/resources/{team['id']}").status_code == 404

    personal = create(kb, OTHER, scope="personal", title="Atalhos do Arbor").json()
    pid = personal["id"]
    assert kb.post(OTHER, f"{K}/resources/{pid}/promote", {"to_scope": "organization"}).status_code == 422
    promotion = kb.post(OTHER, f"{K}/resources/{pid}/promote", {"to_scope": "team", "team_id": devsec})
    assert promotion.status_code == 201 and promotion.json()["status"] == "pending"
    # Until approved, it is still personal: the tech lead reads it to review, the team does not see it.
    assert kb.get(THIRD, f"{K}/resources/{pid}").json()["scope"] == "personal"
    assert pid not in found(kb, THIRD, "Arbor contramedida")
    assert (
        kb.post(THIRD, f"{K}/reviews/{promotion.json()['id']}/approve", {"comment": "ok"}).status_code == 200
    )
    assert kb.get(THIRD, f"{K}/resources/{pid}").json()["scope"] == "team"
    assert pid in found(kb, THIRD, "Arbor contramedida")

    to_org = kb.post(OTHER, f"{K}/resources/{pid}/promote", {"to_scope": "organization"}).json()
    # Organization: a curator decides; a tech lead (not curator, not admin) cannot.
    assert kb.post(THIRD, f"{K}/reviews/{to_org['id']}/approve").status_code in (403, 404)
    assert kb.post(FOURTH, f"{K}/reviews/{to_org['id']}/approve").status_code == 200
    assert pid in found(kb, FOURTH, "Arbor contramedida")
    rejected = create(kb, OTHER, scope="organization", title="Política rascunho").json()
    review = next(
        r for r in kb.get(FOURTH, K + "/reviews").json()["data"] if r["resource_id"] == rejected["id"]
    )
    assert (
        kb.post(FOURTH, f"{K}/reviews/{review['id']}/reject", {"comment": "fora do padrão"}).status_code
        == 200
    )
    assert kb.get(OTHER, f"{K}/resources/{rejected['id']}").json()["status"] == "rejected"
    assert kb.get(THIRD, f"{K}/resources/{rejected['id']}").status_code == 404


def test_versions_are_immutable_and_archive_keeps_history(kb):
    devsec = kb.org["devsec"]["id"]
    team = create(kb, OTHER, scope="team", team_id=devsec).json()
    first = kb.get(THIRD, K + "/reviews", params={"status": "pending"}).json()["data"][0]
    kb.post(THIRD, f"{K}/reviews/{first['id']}/approve")
    rid = team["id"]
    edited = RUNBOOK.replace("5 Gbps", "8 Gbps")
    assert kb.post(OTHER, f"{K}/resources/{rid}/versions", {"content_md": edited}).status_code == 201
    kb.settle()
    detail = kb.get(OTHER, f"{K}/resources/{rid}").json()
    # The new version waits for review; the approved one keeps answering.
    assert detail["current_version"] == 1 and "5 Gbps" in detail["version"]["content_md"]
    assert [(v["number"], v["status"]) for v in detail["versions"]] == [(2, "pending"), (1, "approved")]
    assert {r["version"] for r in search(kb, THIRD, "8 Gbps tráfego")} == {1}
    second = next(
        r
        for r in kb.get(THIRD, K + "/reviews", params={"status": "pending"}).json()["data"]
        if r["version"] == 2
    )
    kb.post(THIRD, f"{K}/reviews/{second['id']}/approve")
    assert kb.get(OTHER, f"{K}/resources/{rid}").json()["current_version"] == 2
    assert "5 Gbps" in kb.get(OTHER, f"{K}/resources/{rid}/versions/1").json()["content_md"]
    assert kb.post(OTHER, f"{K}/resources/{rid}/archive").json()["status"] == "archived"
    assert found(kb, THIRD, "Arbor contramedida") == set()
    assert len(kb.get(OTHER, f"{K}/resources/{rid}").json()["versions"]) == 2


def minimal_pdf(lines: list[str]) -> bytes:
    stream = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(f"({line}) '" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> "
        "/Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("Politica de acesso", 0)
    document.add_heading("Contas privilegiadas", 1)
    document.add_paragraph("Contas de administrador exigem MFA e revisao trimestral.")
    rows = document.add_table(rows=2, cols=2)
    rows.cell(0, 0).text, rows.cell(0, 1).text = "Conta", "Revisao"
    rows.cell(1, 0).text, rows.cell(1, 1).text = "root", "trimestral"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


OPENAPI = {
    "openapi": "3.0.3",
    "info": {"title": "Cloudflare WAF", "version": "4"},
    "paths": {
        "/v4/zones/demo/firewall/access_rules/rules/{ip}": {
            "get": {"operationId": "getIpAccessRule", "summary": "Inspect a Cloudflare WAF IP rule"},
            "delete": {"operationId": "deleteIpAccessRule", "summary": "Remove a Cloudflare WAF IP rule"},
        }
    },
}
FORMATS = [
    ("notas.txt", b"Rotacionar as chaves do cofre a cada 90 dias.", "Rotacionar as chaves"),
    ("guia.md", RUNBOOK.encode(), "## Mitigação"),
    (
        "pagina.html",
        b"<!doctype html><html><body><h1>Escalonamento</h1><p>Plantao 24x7.</p>"
        b"<table><tr><th>Nivel</th><th>Prazo</th></tr><tr><td>N1</td><td>15 min</td></tr></table>"
        b"</body></html>",
        "| Nivel | Prazo |",
    ),
    (
        "api.json",
        json.dumps(OPENAPI).encode(),
        "## DELETE /v4/zones/demo/firewall/access_rules/rules/{ip} — deleteIpAccessRule",
    ),
    (
        "api.yaml",
        b"openapi: 3.0.3\ninfo: {title: Cloudflare WAF, version: '4'}\n"
        b"paths:\n  /v4/x:\n    get: {operationId: listX}\n",
        "## GET /v4/x — listX",
    ),
    (
        "contencao.pdf",
        minimal_pdf(["1 Contencao", "Isolar o host pelo EDR.", "2 Erradicacao", "Remover o artefato."]),
        "## 1 Contencao",
    ),
    ("politica.docx", docx_bytes(), "| Conta | Revisao |"),
]


@pytest.mark.parametrize(("name", "content", "expected"), FORMATS, ids=[f[0] for f in FORMATS])
def test_each_format_is_ingested_into_structured_markdown(kb, name, content, expected):
    created = upload(kb, OTHER, name, content)
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    assert kb.get(OTHER, f"{K}/ingestion/{rid}").json()["status"] == "ready"
    version = kb.get(OTHER, f"{K}/resources/{rid}").json()["version"]
    assert expected in version["content_md"], version["content_md"]
    assert version["outline"] and all("path" in o and "anchor" in o for o in version["outline"])


def test_secrets_and_bad_files_are_refused_with_the_line(kb):
    leaked = "# Notas\n\nacesso ao bucket\nchave AKIAABCDEFGHIJKLMNOP usada no job\n"
    refused = kb.post(
        OTHER, K + "/resources", {"kind": "document", "title": "x", "scope": "personal", "content_md": leaked}
    )
    assert refused.json() == {"detail": "secret_detected:line:4:aws_access_key"}
    uploaded = upload(kb, OTHER, "deploy.txt", b"passo 1\npasso 2\ntoken ghp_" + b"a" * 36 + b"\n")
    assert uploaded.status_code == 201
    state = kb.get(OTHER, f"{K}/ingestion/{uploaded.json()['id']}").json()
    assert state["status"] == "failed" and state["reason"] == "secret_detected:line:3:github_token"
    assert kb.get(OTHER, f"{K}/resources/{uploaded.json()['id']}").json()["status"] == "rejected"
    assert upload(kb, OTHER, "x.bin", b"\x00\x01\x02binary").json() == {"detail": "unsupported_type"}
    assert upload(kb, OTHER, "big.txt", b"a" * (20 * 1024 * 1024 + 1)).json() == {"detail": "too_large"}
    skill = kb.post(
        OTHER, K + "/resources", {"kind": "skill", "title": "s", "scope": "personal", "content_md": "# s"}
    )
    assert skill.json() == {"detail": "description_required"}


def test_search_points_to_sections_and_read_returns_them(kb):
    rid = create(kb, OTHER, scope="personal").json()["id"]
    hits = search(kb, OTHER, "como ativar a contramedida TMS no Arbor")
    assert hits[0]["section_path"] == "Runbook DDoS › Mitigação › Arbor" and hits[0]["anchor"] == "arbor"
    assert hits[0]["version"] == 1 and "TMS" in hits[0]["snippet"]
    read = kb.get(OTHER, K + "/read", params={"resource_id": rid, "anchor": "arbor"}).json()
    # A small document comes back whole: the table is never cut.
    assert read["section_path"] == "Runbook DDoS › Mitigação › Arbor" and not read["truncated"]
    assert "| Ativar TMS | Plantão SecOps |" in read["content"]
    long = "# Manual\n\n" + "\n\n".join(f"## Parte {i}\n\n" + ("palavra " * 400) for i in range(12))
    big = create(kb, OTHER, scope="personal", title="Manual", content_md=long).json()["id"]
    part = kb.get(OTHER, K + "/read", params={"resource_id": big, "anchor": "parte-3", "around": 1}).json()
    assert (
        part["section_path"] == "Manual › Parte 3"
        and "## Parte 2" in part["content"]
        and "## Parte 5" not in part["content"]
    )
    assert kb.get(THIRD, K + "/read", params={"resource_id": rid}).status_code == 404


def test_the_library_list_comes_a_page_at_a_time(kb):
    for n in range(3):
        assert create(kb, OTHER, scope="personal", title=f"Runbook {n}").status_code == 201
    first = kb.get(OTHER, K + "/resources", params={"limit": 2, "scope": "personal"}).json()
    assert (len(first["data"]), first["total"], first["next_offset"]) == (2, 3, 2)
    rest = kb.get(OTHER, K + "/resources", params={"limit": 2, "offset": 2, "scope": "personal"}).json()
    assert (len(rest["data"]), rest["next_offset"]) == (1, None)
    assert {r["title"] for r in first["data"] + rest["data"]} == {"Runbook 0", "Runbook 1", "Runbook 2"}
