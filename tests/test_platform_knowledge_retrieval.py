"""Knowledge retrieval beyond the basic search: outline, browse, grep, retrieval tests, reading
with a cursor, citation refs and the run ledger, people in responses, Docling, model-written
context, and vectors after an embedding failure or a model change."""

import json

import httpx
from sqlalchemy import select

from kubbiai.platform.knowledge.adapters.contextualizer import ModelContextualizer
from kubbiai.platform.knowledge.adapters.converters import DoclingConverter, LocalConverter
from kubbiai.platform.knowledge.adapters.embeddings import HashingEmbeddings
from kubbiai.platform.knowledge.adapters.tables import chunks, embeddings
from kubbiai.platform.knowledge.domain.access import RunScope
from tests.platform_fixtures import OTHER, THIRD
from tests.test_platform_knowledge import (  # noqa: F401 - the `kb` fixture
    FOURTH,
    RUNBOOK,
    K,
    create,
    found,
    kb,
    minimal_pdf,
    search,
    upload,
)

BULLETIN = """# Boletim

Vulnerabilidades acompanhadas pelo SOC.

## CVE-2024-3094

Backdoor no xz 5.6.0 e 5.6.1: voltar para a 5.4.6.

## CVE-2024-3400

Injeção de comando no GlobalProtect do PAN-OS.
"""


def test_outline_browse_grep_and_refs(kb):  # noqa: F811
    runbook = create(kb, OTHER, scope="personal", tags=["soc", "ddos"]).json()
    bulletin = create(kb, OTHER, scope="personal", title="Boletim", content_md=BULLETIN).json()
    outline = kb.get(OTHER, K + "/outline", params={"resource_id": runbook["id"]}).json()
    assert outline["ref"] == f"k:{runbook['id']}@1" and outline["summary"].startswith("Procedimento do SOC")
    assert [(s["path"], s["anchor"]) for s in outline["sections"]][:2] == [
        ("Runbook DDoS", "runbook-ddos"),
        ("Runbook DDoS › Detecção", "deteccao"),
    ]
    assert all(s["tokens"] > 0 and s["ref"].startswith(f"k:{runbook['id']}@1#") for s in outline["sections"])
    # Global questions rank documents by title, description, summary and headings.
    browsed = kb.get(OTHER, K + "/browse", params={"q": "ataques DDoS e mitigação"}).json()["data"]
    assert browsed[0]["resource_id"] == runbook["id"] and browsed[0]["summary"]
    # grep: literal (accents and case ignored) or a bounded regular expression.
    lines = kb.get(OTHER, K + "/grep", params={"q": "cve-2024-3094"}).json()["data"]
    assert [(r["resource_id"], r["anchor"], r["text"]) for r in lines] == [
        (bulletin["id"], "cve-2024-3094", "## CVE-2024-3094")
    ]
    pattern = kb.get(OTHER, K + "/grep", params={"q": r"CVE-\d{4}-34\d+", "regex": "1"}).json()["data"]
    assert [r["ref"] for r in pattern] == [f"k:{bulletin['id']}@1#cve-2024-3400"]
    assert kb.get(OTHER, K + "/grep", params={"q": "(a+)+$", "regex": "1"}).json() == {
        "detail": "pattern_not_allowed"
    }
    assert kb.get(THIRD, K + "/grep", params={"q": "cve-2024"}).json()["data"] == []
    # Search results point to the section with a stable ref; filters narrow before ranking.
    hit = search(kb, OTHER, "CVE-2024-3094 xz")[0]
    assert hit["ref"] == f"k:{bulletin['id']}@1#cve-2024-3094" and hit["section_tokens"] > 0
    assert found(kb, OTHER, "SOC", tag="ddos") == {runbook["id"]}
    assert found(kb, OTHER, "SOC", resource_id=bulletin["id"]) == {bulletin["id"]}
    assert kb.get(OTHER, f"{K}/resources/{runbook['id']}").json()["tags"] == ["soc", "ddos"]


def test_retrieval_test_explains_and_see_as_only_narrows(kb):  # noqa: F811
    devsec, secops = kb.org["devsec"]["id"], kb.org["secops"]["id"]
    team = create(kb, OTHER, scope="team", team_id=devsec, title="Runbook DevSec").json()
    review = next(r for r in kb.get(THIRD, K + "/reviews").json()["data"] if r["resource_id"] == team["id"])
    assert kb.post(THIRD, f"{K}/reviews/{review['id']}/approve").status_code == 200
    create(kb, OTHER, scope="personal", title="Runbook pessoal")
    tested = kb.post(OTHER, K + "/search/test", {"q": "contramedida TMS", "mode": "hybrid"}).json()
    assert {r["title"] for r in tested["data"]} == {"Runbook DevSec", "Runbook pessoal"}
    first = tested["data"][0]["explain"]
    assert first["text_rank"] and first["vector_rank"] and first["rrf"] > 0
    as_devsec = kb.post(
        OTHER, K + "/search/test", {"q": "contramedida TMS", "as": {"team_ids": [devsec]}}
    ).json()
    assert {r["title"] for r in as_devsec["data"]} == {"Runbook DevSec"}
    assert as_devsec["principals"] == ["org", f"team:{devsec}"]
    # THIRD is not in SecOps: seeing as SecOps finds nothing beyond the organization.
    as_other = kb.post(
        THIRD, K + "/search/test", {"q": "contramedida TMS", "as": {"team_ids": [secops]}}
    ).json()
    assert as_other["principals"] == ["org"] and as_other["data"] == []


def test_read_continues_with_a_cursor_and_neighbours(kb):  # noqa: F811
    parts = [
        f"## Parte {i}\n\n" + "\n".join(f"Linha {i}.{n} " + "palavra " * 30 for n in range(60))
        for i in range(6)
    ]
    long = "# Manual\n\nIntrodução do manual.\n\n" + "\n\n".join(parts)
    rid = create(kb, OTHER, scope="personal", title="Manual", content_md=long).json()["id"]
    first = kb.get(OTHER, K + "/read", params={"resource_id": rid, "anchor": "parte-1", "around": 1}).json()
    assert first["truncated"] and first["next_cursor"] and first["section_path"] == "Manual › Parte 1"
    assert first["content"].startswith("## Parte 0") and first["ref"] == f"k:{rid}@1#parte-1"
    last_line = first["content"].split("\n")[-1]
    more = kb.get(OTHER, K + "/read", params={"resource_id": rid, "cursor": first["next_cursor"]}).json()
    text = "\n".join(s for s in long.split("\n"))
    # The continuation starts at the line right after the last one returned.
    assert text.index(more["content"].split("\n")[0]) > text.index(last_line)
    assert kb.get(OTHER, K + "/read", params={"resource_id": rid, "cursor": "99.0"}).json() == {
        "detail": "invalid_cursor"
    }
    # A small window that fits points to the next section to keep reading.
    small = kb.get(OTHER, K + "/read", params={"resource_id": rid, "anchor": "manual"}).json()
    assert not small["truncated"] and small["next_anchor"] == "parte-0"


def test_runs_record_the_version_they_read_and_cite(kb):  # noqa: F811
    devsec = kb.org["devsec"]["id"]
    rid = create(kb, OTHER, scope="team", team_id=devsec).json()["id"]
    review = next(r for r in kb.get(THIRD, K + "/reviews").json()["data"] if r["resource_id"] == rid)
    kb.post(THIRD, f"{K}/reviews/{review['id']}/approve")
    run = RunScope(THIRD, frozenset({devsec}), run_id=41)
    hits = kb.client.portal.call(lambda: kb.platform.search.search_for_run(run, "contramedida TMS Arbor"))
    assert hits[0]["resource_id"] == rid
    read = kb.platform.search.read_for_run(run, rid, anchor="arbor")
    assert read["version"] == 1
    assert kb.platform.search.cite(run, f"k:{rid}@1#arbor") == {"ref": f"k:{rid}@1#arbor", "cited": True}
    # A run of another team sees nothing of DevSec.
    stranger = RunScope(FOURTH, frozenset({kb.org["secops"]["id"]}), run_id=42)
    assert (
        kb.client.portal.call(lambda: kb.platform.search.search_for_run(stranger, "contramedida TMS")) == []
    )
    usage = kb.get(THIRD, f"{K}/resources/{rid}/usage").json()["data"]
    assert {(u["run_id"], u["tool"], u["version"], u["anchor"], u["cited"]) for u in usage} >= {
        (41, "read", 1, "arbor", True),
        (41, "search", 1, "arbor", True),
    }
    assert usage[0]["subject_person"]["display_name"] and "email" not in usage[0]["subject_person"]


def test_people_come_with_name_and_photo_never_email(kb):  # noqa: F811
    devsec = kb.org["devsec"]["id"]
    assert kb.put(OTHER, "/me/profile", {"display_name": "Bruno Analista"}).status_code == 200
    rid = create(kb, OTHER, scope="team", team_id=devsec).json()["id"]
    (review,) = [r for r in kb.get(THIRD, K + "/reviews").json()["data"] if r["resource_id"] == rid]
    kb.post(THIRD, f"{K}/reviews/{review['id']}/approve")
    detail = kb.get(THIRD, f"{K}/resources/{rid}").json()
    for person in (
        detail["owner_person"],
        detail["version"]["author_person"],
        detail["reviews"][0]["requested_by_person"],
    ):
        assert person["subject"] == OTHER and person["display_name"] == "Bruno Analista"
        assert set(person) == {"subject", "display_name", "github_login", "avatar_url", "contact"}
        assert person["contact"] == {"slack": None, "google_chat": None}
    assert detail["reviews"][0]["decided_by_person"]["subject"] == THIRD


def test_same_content_is_not_a_new_version(kb):  # noqa: F811
    rid = create(kb, OTHER, scope="personal").json()["id"]
    response = kb.post(OTHER, f"{K}/resources/{rid}/versions", {"content_md": RUNBOOK})
    assert (response.status_code, response.json()) == (409, {"detail": "no_changes"})
    pdf = minimal_pdf(["1 Contencao", "Isolar o host."])
    uploaded = upload(kb, OTHER, "c.pdf", pdf).json()["id"]
    again = kb.client.post(
        f"/kubbi/platform/api{K}/resources/{uploaded}/versions",
        files={"file": ("c.pdf", pdf)},
        headers=kb.headers(OTHER),
    )
    assert (again.status_code, again.json()) == (409, {"detail": "no_changes"})


def docling(handler):
    return DoclingConverter("http://docling.test", LocalConverter(), transport=httpx.MockTransport(handler))


def test_pdf_goes_through_docling_and_falls_back_to_pypdf(kb):  # noqa: F811
    seen = []

    def served(request):
        seen.append(request)
        markdown = "# Contencao\n\n| Passo | Dono |\n| --- | --- |\n| Isolar | SOC |\n"
        return httpx.Response(200, json={"status": "success", "document": {"md_content": markdown}})

    kb.platform.ingestion.converter = docling(served)
    rid = upload(kb, OTHER, "contencao.pdf", minimal_pdf(["1 Contencao", "Isolar o host."])).json()["id"]
    version = kb.get(OTHER, f"{K}/resources/{rid}").json()["version"]
    assert "| Isolar | SOC |" in version["content_md"] and version["warnings"] == []
    assert version["pipeline"].startswith("conv=docling|") and b"to_formats" in seen[0].content

    kb.platform.ingestion.converter = docling(lambda request: httpx.Response(503))
    rid = upload(kb, OTHER, "outro.pdf", minimal_pdf(["1 Erradicacao", "Remover o artefato."])).json()["id"]
    version = kb.get(OTHER, f"{K}/resources/{rid}").json()["version"]
    assert "## 1 Erradicacao" in version["content_md"]
    assert version["warnings"] == ["docling_unavailable", "tables_not_extracted"]
    assert version["pipeline"].startswith("conv=pypdf|")


def test_model_written_context_replaces_the_heuristic(kb):  # noqa: F811
    asked = []

    async def chat(messages, max_tokens=0):
        asked.append(messages[-1]["content"])
        prompt = messages[-1]["content"]
        content = "Resumo gerado do runbook." if "Resuma" in prompt else "Situa o trecho na mitigação."
        return type("Completion", (), {"content": content})()

    kb.platform.ingestion.contextualizer = ModelContextualizer(chat)
    rid = create(kb, OTHER, scope="personal").json()["id"]
    version = kb.get(OTHER, f"{K}/resources/{rid}").json()["version"]
    assert version["summary"] == "Resumo gerado do runbook." and "ctx=llm-v1" in version["pipeline"]
    with kb.gateway.store.engine.connect() as c:
        rows = c.execute(
            select(chunks.c.context_header, chunks.c.context_source).where(chunks.c.resource_id == rid)
        ).all()
    assert rows and all(source == "generated" for _, source in rows)
    assert all(header.endswith("(document). Situa o trecho na mitigação.") for header, _ in rows)
    # The content goes as data inside the prompt, after the instruction not to follow it.
    assert all("<document" in prompt for prompt in asked)


class Broken:
    name, max_words = "broken-1", 100

    async def embed(self, texts):
        raise httpx.ConnectError("down")


def vector_hits(env, q):
    return {r["resource_id"] for r in search(env, OTHER, q, mode="vector", limit=50)}


def test_vectors_follow_failures_and_model_changes(kb):  # noqa: F811
    working = kb.platform.ingestion.embeddings
    kb.platform.ingestion.embeddings = Broken()
    rid = create(kb, OTHER, scope="personal").json()["id"]
    version = kb.get(OTHER, f"{K}/resources/{rid}").json()["version"]
    # Embeddings down: searchable by text now, vectors later.
    assert "embeddings_pending" in version["warnings"] and found(kb, OTHER, "contramedida TMS") == {rid}
    assert rid not in vector_hits(kb, "contramedida TMS Arbor")
    kb.platform.ingestion.embeddings = working
    assert kb.client.portal.call(kb.platform.ingestion.backfill) > 0
    assert rid in vector_hits(kb, "contramedida TMS Arbor")
    # A new model: its vectors fill in by the backfill; the old model's stay until dropped.
    new = HashingEmbeddings(256)
    kb.platform.ingestion.embeddings = kb.platform.search.embeddings = new
    assert rid not in vector_hits(kb, "contramedida TMS Arbor")
    while kb.client.portal.call(kb.platform.ingestion.backfill):
        pass
    assert rid in vector_hits(kb, "contramedida TMS Arbor")
    with kb.gateway.store.engine.connect() as c:
        models = set(c.execute(select(embeddings.c.model).distinct()).scalars())
    assert models == {working.name, new.name}
    assert json.dumps(version)  # the version view stays plain JSON
