"""Knowledge rules without I/O: visibility, reviews, promotion, formats, structure and ranking."""

import json

import pytest

from kubbiai.platform.knowledge.domain.access import (
    Reader,
    RunScope,
    allowed_actions,
    can_decide,
    promotion,
    searchable,
    validate,
    visible,
    visible_to_run,
)
from kubbiai.platform.knowledge.domain.formats import HTML, MARKDOWN, OPENAPI, TEXT, sniff, to_markdown
from kubbiai.platform.knowledge.domain.ranking import fts_query, fusion_weights, rrf, terms
from kubbiai.platform.knowledge.domain.repository_files import knowledge_items, wanted
from kubbiai.platform.knowledge.domain.secrets import find_secret
from kubbiai.platform.knowledge.domain.sections import BLOCK_TOKENS, blocks, sections, tokens
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid

A, B = 1, 2  # teams


def reader(subject, roles=None, *, admin=False, curator=False):
    return Reader(Actor(subject, admin, roles or {}, subject), curator)


def resource(scope="team", status="active", owner="ana", team=A, source="editor", **extra):
    return {"scope": scope, "status": status, "owner": owner, "team_id": team, "source": source, **extra}


ANA, BRUNO, LEAD_A, LEAD_B = (
    reader("ana", {A: "dev"}),
    reader("bruno", {B: "dev"}),
    reader("lia", {A: "tech_lead"}),
    reader("leo", {B: "tech_lead"}),
)


def test_visibility_follows_scope_status_and_teams():
    team_a = resource()
    assert visible(ANA, team_a) and visible(LEAD_A, team_a) and not visible(BRUNO, team_a)
    personal = resource("personal", team=None)
    assert visible(ANA, personal) and not visible(LEAD_A, personal)
    assert visible(reader("root", admin=True), personal)
    org = resource("organization", team=None, owner="carla")
    assert visible(BRUNO, org) and not visible(BRUNO, {**org, "status": "pending"})
    # Pending: author and reviewers only; a GitHub resource belongs to every owning team.
    pending = resource(status="pending", owner="carla")
    review = {"to_scope": "team", "team_id": A, "status": "pending", "requested_by": "carla"}
    assert visible(LEAD_A, pending, [review]) and not visible(ANA, pending, [review])
    assert not visible(LEAD_B, pending, [review])
    shared = resource(source="github", owner="github", team_ids=[A, B])
    assert visible(ANA, shared) and visible(BRUNO, shared) and not visible(reader("x", {3: "dev"}), shared)
    assert not searchable(ANA, {**team_a, "status": "archived"}) and searchable(ANA, team_a)


def test_a_run_sees_its_teams_the_organization_and_its_starter():
    run = RunScope("ana", frozenset({A}))
    assert visible_to_run(resource(), run) and not visible_to_run(resource(team=B), run)
    assert visible_to_run(resource("personal", team=None), run)
    assert not visible_to_run(resource("personal", team=None, owner="bruno"), run)
    assert visible_to_run(resource("organization", team=None), run)
    assert not visible_to_run(resource("organization", team=None, status="pending"), run)


def test_reviews_are_decided_by_the_right_person_and_never_by_the_author():
    team_review = {"to_scope": "team", "team_id": A, "status": "pending", "requested_by": "ana"}
    assert can_decide(LEAD_A, team_review) and not can_decide(LEAD_B, team_review)
    assert not can_decide(ANA, team_review)
    assert not can_decide(LEAD_A, {**team_review, "requested_by": "lia"})
    assert not can_decide(LEAD_A, {**team_review, "status": "approved"})
    org_review = {"to_scope": "organization", "team_id": None, "status": "pending", "requested_by": "ana"}
    assert not can_decide(LEAD_A, org_review)
    assert can_decide(reader("cura", curator=True), org_review)
    assert can_decide(reader("root", admin=True), org_review)
    assert not can_decide(reader("ana", curator=True), org_review)


def test_promotion_goes_one_step_and_never_for_github():
    personal = resource("personal", team=None)
    assert promotion(ANA, personal, "team", A) == {"from_scope": "personal", "to_scope": "team", "team_id": A}
    with pytest.raises(Invalid, match="not_a_team_member"):
        promotion(ANA, personal, "team", B)
    with pytest.raises(Invalid, match="invalid_promotion"):
        promotion(ANA, personal, "organization", None)
    assert promotion(ANA, resource(), "organization", None)["team_id"] is None
    with pytest.raises(Conflict, match="managed_by_github"):
        promotion(ANA, resource(source="github"), "organization", None)
    assert allowed_actions(ANA, personal) == ["new_version", "promote", "archive"]
    assert allowed_actions(BRUNO, personal) == []
    assert allowed_actions(LEAD_A, resource(source="github", owner="github")) == []
    assert allowed_actions(ANA, resource(status="archived")) == []


def test_validation_of_new_resources():
    with pytest.raises(Invalid, match="description_required"):
        validate("skill", "s", None, "personal", None)
    with pytest.raises(Invalid, match="team_required"):
        validate("document", "d", None, "team", None)
    with pytest.raises(Invalid, match="team_not_allowed"):
        validate("document", "d", None, "organization", A)
    validate("instruction", "i", None, "team", A)


def test_secrets_are_found_with_their_line():
    text = "# Deploy\n\npassword: ${DB_PASSWORD}\napi_key = <sua-chave>\n\nAKIAABCDEFGHIJKLMNOP\n"
    assert find_secret(text) == (6, "aws_access_key")
    assert find_secret("senha: Tr0ub4dor&3-cavalo-bateria") == (1, "assigned_secret")
    assert find_secret("-----BEGIN OPENSSH PRIVATE KEY-----") == (1, "private_key")
    assert find_secret("O token fica no cofre; nunca no documento.\napi_key: ****************") is None


def test_the_type_comes_from_the_bytes():
    spec = {"openapi": "3.1.0", "info": {"title": "API"}, "paths": {}}
    assert sniff(json.dumps(spec).encode(), "x.txt") == OPENAPI
    assert sniff(b"<!DOCTYPE html><html><body>oi</body></html>", "x.md") == HTML
    assert sniff(b"# Titulo\n\ntexto", "x.txt") == MARKDOWN
    assert sniff(b"so texto", "x.md") == MARKDOWN and sniff(b"so texto", "x.txt") == TEXT
    assert sniff(b"%PDF-1.7 ...", "x.txt") == "application/pdf"
    assert sniff(b"PK\x03\x04not-a-zip", "x.docx") is None
    assert sniff(b"\xff\xfe\x00b\x00i\x00n", "x.txt") is None
    assert sniff(b"openapi: 3.0.0\nx: &a [1]\ny: *a\n", "a.yaml") == TEXT  # YAML aliases are refused


def test_html_and_openapi_become_structured_markdown():
    html = (
        "<html><body><h1>Plantão</h1><p>Escalonar em <b>15 min</b>.</p><script>alert(1)</script>"
        "<h2>Contatos</h2><table><tr><th>Nome</th><th>Ramal</th></tr><tr><td>SOC</td><td>4321</td></tr>"
        "</table><ul><li>Primeiro</li></ul></body></html>"
    )
    markdown = to_markdown(html.encode(), HTML, "Plantão")
    assert "## Contatos" in markdown and "| Nome | Ramal |" in markdown and "| SOC | 4321 |" in markdown
    assert "alert" not in markdown and "- Primeiro" in markdown
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "Bloqueio"},
        "paths": {
            "/ips/{ip}": {
                "parameters": [{"name": "ip", "in": "path", "required": True}],
                "post": {
                    "operationId": "block",
                    "summary": "Bloqueia",
                    "responses": {"201": {"description": "ok"}},
                },
            }
        },
    }
    markdown = to_markdown(json.dumps(spec).encode(), OPENAPI, "x")
    found = sections(markdown, "Bloqueio")
    assert [s.path for s in found] == [
        "Bloqueio › POST /ips/{ip} — block",
        "Bloqueio › POST /ips/{ip} — block › Parâmetros",
        "Bloqueio › POST /ips/{ip} — block › Respostas",
    ]
    assert "| ip | path | sim |" in found[1].text


def test_sections_and_blocks_follow_the_structure():
    table = "\n".join(
        ["| campo | valor |", "| --- | --- |", *[f"| linha {i} | {'x ' * 20}|" for i in range(40)]]
    )
    long = "\n\n".join(f"Parágrafo {i} " + "palavra " * 60 for i in range(12))
    markdown = (
        f"# Manual\n\nVisão geral do manual.\n\n## Tabela\n\n{table}\n\n## Longa\n\n{long}\n\n"
        "```\n# não é título\n```\n\n## Longa\n\nDe novo."
    )
    found = sections(markdown, "Manual")
    assert [(s.path, s.anchor) for s in found] == [
        ("Manual", "manual"),
        ("Manual › Tabela", "tabela"),
        ("Manual › Longa", "longa"),
        ("Manual › Longa", "longa-2"),
    ]
    cut = blocks(found, "Manual", "document")
    table_blocks = [b for b in cut if b.section == 1]
    # A table larger than a block is split between rows; every part repeats the header row.
    assert tokens(table) > BLOCK_TOKENS and len(table_blocks) > 1
    rows = []
    for block in table_blocks:
        part = block.text[block.text.index("| campo") :].split("\n")
        assert part[:2] == ["| campo | valor |", "| --- | --- |"] and tokens(block.text) <= BLOCK_TOKENS + 10
        rows += part[2:]
    assert rows == table.split("\n")[2:]  # every row once, in order, none cut
    assert table_blocks[0].context_header.startswith(f"Manual › Tabela (parte 1 de {len(table_blocks)})")
    long_blocks = [b for b in cut if b.section == 2]
    assert len(long_blocks) > 2 and all(tokens(b.text) <= BLOCK_TOKENS + 100 for b in long_blocks)
    # Overlap: each part starts with the last words of the previous one.
    for before, after in zip(long_blocks, long_blocks[1:], strict=False):
        carried = after.text.split("\n\n")[0]
        assert carried.startswith("… ") and before.text.rstrip().endswith(carried.removeprefix("… "))
    # The header is the path plus the first sentence of the block's own section; a section with
    # no prose (a table) borrows the document's opening sentence.
    assert long_blocks[0].context_header.startswith("Manual › Longa (parte 1 de ")
    assert "Trecho de “Manual” (document). Parágrafo 0 palavra" in long_blocks[0].context_header
    assert table_blocks[0].context_header.endswith("Visão geral do manual.")
    assert cut[-1].context_header == "Manual › Longa. Trecho de “Manual” (document). De novo."
    # The fenced "# não é título" is code, not a section: it stays inside "Longa", whole.
    assert "```\n# não é título\n```" in long_blocks[-1].text


def test_ranking_terms_and_fusion():
    assert terms("Como ativar a contramedida no Arbor?") == ["ativar", "contramedida", "arbor"]
    # User text never becomes FTS syntax.
    assert fts_query('NEAR(alerta) OR "bloqueio" -ip*') == '"near" OR "alerta" OR "bloqueio" OR "ip"'
    assert fts_query("o que é?") is None
    fused = rrf([1, 2, 3], [3, 1, 4])
    assert [item for item, _ in fused] == [1, 3, 2, 4]


def test_repository_files_become_skills_and_instructions():
    assert wanted("AGENTS.md") and wanted(".github/instructions/go.instructions.md")
    assert wanted(".agents/skills/x/SKILL.md") and wanted(".agents/skills/x/references/a.md")
    assert not wanted("docs/AGENTS.md") and not wanted(".github/workflows/ci.yml")
    items = knowledge_items(
        {
            ".agents/skills/triagem/SKILL.md": "---\nname: triagem\ndescription: Triagem de alertas\n---\n"
            "Passos da triagem.",
            ".agents/skills/triagem/references/severidades.md": "# Severidades\n\nP1 em 15 min.",
            ".github/instructions/python.instructions.md": "---\napplyTo: '**/*.py'\n---\nUse ruff.",
            "AGENTS.md": "# Agentes\n\nLeia as skills.",
        }
    )
    assert [(i["kind"], i["title"]) for i in items] == [
        ("skill", "triagem"),
        ("instruction", "python.instructions"),
        ("instruction", "AGENTS.md"),
    ]
    assert items[0]["description"] == "Triagem de alertas"
    assert "## Referência: severidades.md" in items[0]["content"] and "P1 em 15 min." in items[0]["content"]
    assert items[1]["content"].startswith("# python.instructions\n\nUse ruff.")


def test_index_and_query_share_one_normalization():
    """The PostgreSQL bug this guards: an accented document must match an accented question on
    either database, so both sides go through the same normalization."""
    from kubbiai.platform.knowledge.domain.ranking import index_text, query_terms, ts_query

    indexed = set(index_text("## Contenção\n\nIsolar o host; ação imediata após a detecção.").split())
    for question in ("Como é a contenção?", "como e a CONTENCAO", "ação imediata"):
        assert all(set(term) <= indexed for term in query_terms(question)), question
    assert ts_query("Contenção após detecção") == "contencao | apos | deteccao"


def test_soc_identifiers_stay_whole():
    from kubbiai.platform.knowledge.domain.ranking import (
        fts_query,
        identifiers,
        index_text,
        query_terms,
        ts_query,
    )

    question = "CVE-2024-3094 no 10.0.0.0/24, técnica T1059.001, regra rule-ddos-07 e hash d41d8cd98f00b204"
    assert identifiers(question) == ["cve-2024-3094", "10.0.0.0/24", "t1059.001", "rule-ddos-07"]
    assert query_terms(question)[:4] == [
        ("cve", "2024", "3094"),
        ("10", "0", "0", "0", "24"),
        ("t1059", "001"),
        ("rule", "ddos", "07"),
    ]
    # Phrases, not loose words: the parts must appear in order (single digits kept).
    assert fts_query("CVE-2024-3094") == '"cve 2024 3094"'
    assert ts_query("bloquear 10.0.0.1") == "(10 <-> 0 <-> 0 <-> 1) | bloquear"
    # The index splits the same way, so the phrase matches the indexed text.
    assert "cve 2024 3094" in index_text("Corrigir a CVE-2024-3094 (xz).")
    assert fusion_weights("CVE-2024-3094") == (2.0, 1.0) and fusion_weights("contenção") == (1.0, 1.0)


def test_access_tokens_mirror_visibility():
    from kubbiai.platform.knowledge.domain.access import acl, facets, principals, run_principals, seen_as

    team = resource(id=7, kind="skill", tags=["soc"])
    assert acl(team) == ["team:1"] and acl(resource("personal", team=None)) == ["user:ana"]
    assert acl(resource("organization", team=None)) == ["org"]
    assert acl(resource(source="github", team_ids=[A, B])) == ["team:1", "team:2"]
    assert facets(team) == ["res:7", "kind:skill", "scope:team", "source:editor", "team:1", "tag:soc"]
    assert principals(ANA) == ["org", "user:ana", "team:1"] and principals(reader("root", admin=True)) is None
    assert run_principals(RunScope("ana", frozenset({2, 1}))) == ["org", "user:ana", "team:1", "team:2"]
    # "See as" narrows: a team the tester is not in is dropped; an admin may look as any team.
    assert seen_as(principals(ANA), [A, B], False, "ana") == ["org", "team:1"]
    assert seen_as(None, [B], True, "root") == ["org", "team:2", "user:root"]


def test_tags_and_metadata_are_bounded():
    from kubbiai.platform.knowledge.domain.access import labels

    assert labels([" SOC ", "soc", "ddos"], {"cliente": "KubbiAI", "produtos": ["Protheus"]}) == (
        ["soc", "ddos"],
        {"cliente": "KubbiAI", "produtos": ["Protheus"]},
    )
    for tags, meta in ((["x"] * 1 + [f"t{i}" for i in range(20)], {}), (["<script>"], {}), ([], {"k": 1})):
        with pytest.raises(Invalid):
            labels(tags, meta)


def test_grep_patterns_are_literal_or_bounded():
    from kubbiai.platform.knowledge.domain.grep import matcher, matching_lines

    literal = matcher("contencao", regex=False)
    assert matching_lines("Passo 1\nContenção do host\n", literal) == [(2, "Contenção do host")]
    assert matching_lines("CVE-2024-3094\nCVE-2023-4966", matcher(r"CVE-2024-\d+", regex=True)) == [
        (1, "CVE-2024-3094")
    ]
    for pattern in (r"(a+)+$", r"(\w*)*x", r"(a)\1", "x" * 201, "("):
        with pytest.raises(Invalid):
            matcher(pattern, regex=True)
