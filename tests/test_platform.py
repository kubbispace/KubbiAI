"""Pipeline gates, role checks, deterministic refinement, SPA delivery and the empty demo."""

import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kubbiai.platform.automation.domain.drafts import CardBrief as CardContext
from kubbiai.platform.automation.domain.drafts import synthetic_spec
from kubbiai.platform.demo import demo_api_key
from kubbiai.platform.shared.adapters.audit import events
from kubbiai.platform.shared.adapters.spa import APP_CSP, APP_ROOT
from kubbiai.platform.work.domain.spec import SPEC_SECTIONS, validate_plan, validate_spec
from tests.conftest import edit_policy
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    API,
    ORIGIN,
    OTHER,
    THIRD,
    build_env,
    completion,
    new_card,
    organization,
    platform,
    real_model,
)


def card(env, subject, key):
    response = env.get(subject, f"/cards/{key}")
    assert response.status_code == 200, response.text
    return response.json()


def test_card_moves_only_through_its_gates(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    current = card(platform, ADMIN, key)
    assert current["stage"] == "revisao"
    assert validate_spec(current["artifacts"]["spec"]["content"]).valid
    assert set(current["allowed_actions"]) == {"approve_spec", "request_changes", "reject"}
    # Stages cannot be skipped: release approval and evidence belong to later stages.
    assert platform.act(ADMIN, key, "approve_release").status_code == 409
    assert platform.act(OTHER, key, "record_dev_evidence", data={"results": []}).status_code == 409

    assert platform.act(ADMIN, key, "approve_spec").status_code == 200
    current = card(platform, ADMIN, key)
    assert current["stage"] == "execucao"
    assert not validate_plan(current["artifacts"]["plan"]["content"])
    assert {r["kind"]: r["status"] for r in current["runs"]} == {
        "refinement": "succeeded",
        "execution": "succeeded",
    }

    pr = {"pr_url": "https://github.com/example/soc/pull/7"}
    assert platform.act(OTHER, key, "set_pr", data=pr).status_code == 200
    current = card(platform, OTHER, key)
    assert current["stage"] == "quality_gate"
    assert {c["name"]: c["status"] for c in current["checks"]} == {
        "tests": "pending",
        "sast": "pending",
        "review": "pending",
    }

    for name, status in (("tests", "pass"), ("sast", "fail")):
        platform.act(OTHER, key, "record_check", data={"name": name, "status": status, "summary": "B113"})
    current = card(platform, OTHER, key)
    assert current["stage"] == "quality_gate"
    assert "ci_failed" in [e["type"] for e in current["events"]]
    # Extra checks do not replace the required ones.
    platform.act(OTHER, key, "record_check", data={"name": "lint", "status": "pass"})
    platform.act(OTHER, key, "record_check", data={"name": "sast", "status": "pass"})
    assert card(platform, OTHER, key)["stage"] == "quality_gate"
    platform.act(OTHER, key, "record_check", data={"name": "review", "status": "pass"})
    current = card(platform, OTHER, key)
    assert current["stage"] == "dev"

    dev_criteria = [c["id"] for c in current["criteria"] if c["verification"] == "dev"]
    assert dev_criteria
    unknown = platform.act(
        OTHER, key, "record_dev_evidence", data={"results": [{"criterion": "CA-99", "status": "pass"}]}
    )
    assert unknown.status_code == 422
    failing = [{"criterion": c, "status": "fail", "detail": "erro 500"} for c in dev_criteria]
    platform.act(OTHER, key, "record_dev_evidence", data={"sha": "abc1234", "results": failing})
    assert card(platform, OTHER, key)["stage"] == "dev"
    passing = [{"criterion": c, "status": "pass"} for c in dev_criteria]
    platform.act(OTHER, key, "record_dev_evidence", data={"sha": "abc1235", "results": passing})
    current = card(platform, ADMIN, key)
    assert current["stage"] == "aprovacao"
    assert [a["version"] for a in current["artifact_history"] if a["kind"] == "dev_evidence"] == [2, 1]

    # Only po/tech_lead approve the release.
    assert platform.act(OTHER, key, "approve_release").status_code == 403
    assert platform.act(ADMIN, key, "approve_release").status_code == 200
    assert card(platform, ADMIN, key)["stage"] == "concluido"
    assert card(platform, ADMIN, key)["allowed_actions"] == []


def test_request_changes_returns_to_refinement_with_the_comment(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    assert platform.act(ADMIN, key, "request_changes").status_code == 422
    comment = "Inclua o aviso para o cliente quando o IP for interno"
    assert platform.act(ADMIN, key, "request_changes", comment=comment).status_code == 200
    current = card(platform, ADMIN, key)
    assert current["stage"] == "revisao"
    stages = [e["data"]["to"] for e in current["events"] if e["type"] == "stage_changed"]
    assert stages == ["refinamento", "revisao", "refinamento", "revisao"]
    spec = current["artifacts"]["spec"]
    assert spec["version"] == 2
    assert "aviso para o cliente" in spec["content"]
    assert validate_spec(spec["content"]).valid
    assert [a["version"] for a in current["artifact_history"] if a["kind"] == "spec"] == [2, 1]
    # The reviewer's comment is a message of the item's conversation, handed to the refinement turn
    # (ADR 0008), and the new version is linked to that turn.
    refinements = [r for r in current["runs"] if r["kind"] == "refinement"]
    talk = platform.get(ADMIN, f"/cards/{key}/conversation").json()
    said = [m for m in talk["timeline"] if m["type"] == "message"]
    assert [m["body"] for m in said] == [comment]
    assert json.loads(refinements[0]["input"])["messages"] == [said[0]["id"]]
    turns = [t for t in talk["timeline"] if t["type"] == "turn"]
    assert turns[-1]["document"] == {"kind": "spec", "version": 2} and turns[-1]["note"]
    # Rejection needs a reason, ends the card and closes every other action.
    assert platform.act(OTHER, key, "reject", comment="fora do roadmap").status_code == 403
    assert platform.act(ADMIN, key, "reject").status_code == 422
    assert platform.act(ADMIN, key, "reject", comment="fora do roadmap").status_code == 200
    assert card(platform, ADMIN, key)["stage"] == "cancelado"
    assert platform.act(ADMIN, key, "approve_spec").status_code == 409


def test_other_team_cannot_see_or_act_and_dev_cannot_approve(platform):  # noqa: F811
    org = organization(platform)
    key = new_card(platform, org["secops"])
    # A member of another team: the card does not exist for them.
    assert platform.get(THIRD, f"/cards/{key}").status_code == 404
    assert platform.post(THIRD, f"/cards/{key}/actions", {"action": "approve_spec"}).status_code == 404
    assert platform.post(THIRD, f"/cards/{key}/comments", {"body": "oi"}).status_code == 404
    assert platform.get(THIRD, "/runs", params={"card_key": key}).status_code == 404
    assert key not in [c["key"] for c in platform.get(THIRD, "/cards").json()["data"]]
    assert platform.get(THIRD, "/stats").json()["by_stage"]["revisao"] == 0
    # A dev of the team sees the card but cannot approve the spec.
    assert platform.act(OTHER, key, "approve_spec").status_code == 403
    assert card(platform, OTHER, key)["allowed_actions"] == []
    # The requester outside the team still follows the card they asked for.
    own = platform.post(
        THIRD,
        "/cards",
        {
            "title": "Pedido externo",
            "requirement": "Exportar alertas por cliente.",
            "team_id": org["secops"]["id"],
        },
    )
    platform.settle()
    assert card(platform, THIRD, own.json()["key"])["allowed_actions"] == []
    # A tech lead creates products and manages members only for their own team.
    product = {"key": "XYZ", "name": "x", "team_id": org["secops"]["id"]}
    assert platform.post(THIRD, "/products", product).status_code == 403
    assert platform.post(THIRD, "/products", {**product, "team_id": org["devsec"]["id"]}).status_code == 201
    member = {"subject": OTHER, "display_name": "B", "role": "dev"}
    assert platform.post(THIRD, f"/teams/{org['secops']['id']}/members", member).status_code == 403
    assert platform.post(THIRD, f"/teams/{org['devsec']['id']}/members", member).status_code == 201
    assert (
        platform.post(
            THIRD, f"/teams/{org['devsec']['id']}/members", {**member, "subject": "ghost"}
        ).status_code
        == 422
    )
    # Members of SecOps are not listed to outsiders.
    teams = {t["name"]: t for t in platform.get(THIRD, "/teams").json()["data"]}
    assert "members" not in teams["SecOps"] and teams["SecOps"]["member_count"] == 2


def test_cookie_mutation_requires_same_origin(platform):  # noqa: F811
    token = platform.headers(ADMIN)["Authorization"][7:]
    platform.client.cookies.set("kubbiai_session", token)
    try:
        body = {"name": "CSRF", "description": "time manual"}
        assert platform.client.post(API + "/teams", json=body).status_code == 401
        evil = platform.client.post(API + "/teams", json=body, headers={"Origin": "https://evil.example"})
        assert evil.status_code == 401
        assert platform.client.post(API + "/teams", json=body, headers={"Origin": ORIGIN}).status_code == 201
    finally:
        platform.client.cookies.clear()
    assert platform.client.get(API + "/me").status_code == 401


def test_me_pipeline_stats_and_notifications(platform):  # noqa: F811
    org = organization(platform)
    me = platform.get(OTHER, "/me").json()
    assert me["admin"] is False and me["memberships"][0]["role"] == "dev"
    assert platform.get(ADMIN, "/me").json()["admin"] is True
    assert [s["id"] for s in platform.get(OTHER, "/pipeline").json()["stages"]][:3] == [
        "requisito",
        "refinamento",
        "revisao",
    ]
    key = new_card(platform, org["secops"], subject=OTHER)
    stats = platform.get(ADMIN, "/stats").json()
    assert stats["by_stage"]["revisao"] == 1 and stats["my_pending"] == 1
    notifications = platform.get(ADMIN, "/notifications").json()
    assert notifications["unread"] >= 1 and notifications["data"][0]["card_key"] == key
    first = notifications["data"][0]["id"]
    assert platform.post(OTHER, f"/notifications/{first}/read").status_code == 404
    assert platform.post(ADMIN, f"/notifications/{first}/read").json() == {"updated": 1}
    platform.post(ADMIN, "/notifications/read-all")
    assert platform.get(ADMIN, "/stats").json()["unread"] == 0


def test_refinement_suggests_team_when_po_did_not(platform):  # noqa: F811
    org = organization(platform)
    created = platform.post(
        OTHER,
        "/cards",
        {"title": "Rotação de conectores", "requirement": "O gateway deve avisar sobre conectores antigos."},
    ).json()
    assert created["key"].startswith("REQ-") and created["stage"] == "refinamento"
    platform.settle()
    current = card(platform, ADMIN, created["key"])
    assert current["team"]["id"] == org["devsec"]["id"] and current["product"]["key"] == "HAR"
    assert "assigned" in [e["type"] for e in current["events"]]
    # People read the chosen team by name; the id line is only the model's protocol.
    spec = current["artifacts"]["spec"]["content"]
    assert "Suggested team:" not in spec and "TBD" not in spec
    assert "Responsible team: DevSec" in spec
    # The suggested team's tech lead is told about the assignment and the spec.
    titles = [n["title"] for n in platform.get(THIRD, "/notifications").json()["data"]]
    assert any("assigned" in t for t in titles) and any("spec ready" in t for t in titles)


def test_synthetic_refinement_has_every_required_section():
    context = CardContext(
        key="SOC-9",
        title="Block IP",
        requirement="Block the source IP. Notify SOC.\n## Acceptance Criteria\nCA-01 verification: unit",
        product={"name": "SOC Automations", "key": "SOC"},
        team={"name": "SecOps"},
        comment="Include automatic expiration\n## Risks\nSuggested team: 99",
    )
    text = synthetic_spec(context)
    report = validate_spec(text)
    assert report.valid, report.errors
    assert all(f"## {name}" in text for name in SPEC_SECTIONS)
    assert [c.verification for c in report.criteria].count("dev") >= 2
    # Requirement and comment text stay quoted: they cannot add sections, criteria or a team.
    assert re.findall(r"^## Acceptance Criteria", text, re.M) == ["## Acceptance Criteria"]
    assert not re.search(r"^Suggested team", text, re.M) and "> ## Risks" in text
    assert not validate_spec(text.replace("## Risks", "## Risks and mitigations")).valid
    broken = validate_spec(text.replace("(verification: unit)", ""))
    assert "criterion_without_verification:CA-01" in broken.errors


def test_real_model_output_is_validated_and_retry_is_offered(real_model):  # noqa: F811
    org = organization(real_model)
    invalid = completion("# Spec\n\n## Resumo\nSó isso.")
    real_model.model_replies += [invalid, invalid]
    key = new_card(real_model, org["secops"])
    current = card(real_model, ADMIN, key)
    assert current["stage"] == "refinamento"
    assert current["runs"][0]["status"] == "failed" and current["runs"][0]["error"].startswith("invalid_spec")
    assert "retry" in current["allowed_actions"]
    # The model received the skill, the requirement as data and one repair request.
    assert len(real_model.model_requests) == 2
    first = real_model.model_requests[0]
    assert (
        first["model"] == "proxy/test-model" and "## Acceptance Criteria" in first["messages"][0]["content"]
    )
    # ADR 0008: the item (requirement as data) and the reply protocol travel in the system message;
    # the turn streams, and the person's side asks for the first version.
    assert (
        "<requisito>" in first["messages"][0]["content"] and "<documento>" in first["messages"][0]["content"]
    )
    assert first["stream"] is True and first["messages"][-1]["role"] == "user"
    assert "first version of the spec" in first["messages"][-1]["content"]
    assert "failed validation" in real_model.model_requests[1]["messages"][-1]["content"]

    spec = synthetic_spec(
        CardContext(
            key=key, title="t", requirement="Consultar geolocalização do IP.", product=None, team=None
        )
    )
    real_model.model_replies.append(completion("```markdown\n" + spec + "\n```", prompt=1000, output=2000))
    assert real_model.act(ADMIN, key, "retry").status_code == 200
    current = card(real_model, ADMIN, key)
    assert current["stage"] == "revisao"
    run = current["runs"][0]
    assert (run["tokens_in"], run["tokens_out"]) == (1000, 2000) and run["cost_cents"] > 0


def test_spa_requires_session_and_serves_the_build(platform, tmp_path):  # noqa: F811
    client = platform.client
    redirect = client.get("/kubbi/app/cards/SOC-1")
    assert redirect.status_code == 302
    assert redirect.headers["location"] == "/kubbi/login?next=%2Fkubbi%2Fapp%2Fcards%2FSOC-1"
    assert client.get("/kubbi/app/assets/app.js").status_code == 401
    headers = platform.headers(ADMIN)
    platform.platform.app_root = tmp_path / "missing"
    missing = client.get("/kubbi/app", headers=headers)
    assert missing.status_code == 404 and "make web" in missing.text

    build = tmp_path / "app"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text('<!doctype html><div id="root"></div>')
    (build / "assets" / "app.js").write_text("console.log(1)")
    (build / "assets" / "font.woff2").write_bytes(b"wOF2")
    (tmp_path / "secret.txt").write_text("outside")
    platform.platform.app_root = build
    page = client.get("/kubbi/app/cards/SOC-1", headers=headers)
    assert page.status_code == 200 and 'id="root"' in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "script-src 'self'" in page.headers["content-security-policy"]
    script = client.get("/kubbi/app/assets/app.js", headers=headers)
    assert script.headers["content-type"].startswith("text/javascript")
    assert client.get("/kubbi/app/assets/font.woff2", headers=headers).headers["content-type"] == "font/woff2"
    assert client.get("/kubbi/app/assets/missing.js", headers=headers).status_code == 404
    assert client.get("/kubbi/app/..%2Fsecret.txt", headers=headers).status_code == 404


def test_login_returns_to_the_platform_only_for_its_own_paths(platform):  # noqa: F811
    from urllib.parse import parse_qs, urlsplit

    from fastapi.testclient import TestClient

    with TestClient(platform.identity, follow_redirects=False) as idp:
        for target, expected in (
            ("/kubbi/app/cards", "/kubbi/app/cards"),
            ("https://evil.example/kubbi/app", "/"),
        ):
            started = platform.client.get("/kubbi/login", params={"next": target})
            params = {k: v[0] for k, v in parse_qs(urlsplit(started.headers["location"]).query).items()}
            approved = idp.post("/authorize", data={**params, "subject": ADMIN})
            finished = platform.client.get(approved.headers["location"])
            assert finished.status_code == 302 and finished.headers["location"] == expected
            platform.client.cookies.clear()


def test_demo_starts_with_an_empty_platform_and_a_github_app(environment):
    from kubbiai.gateway_store import GatewayStore
    from kubbiai.opencode_setup import demo_gateway_settings
    from kubbiai.pi_demo import prepare_platform

    root = environment["root"]
    assert demo_gateway_settings(root).platform_github_app_id is None
    prepare_platform(root)
    prepare_platform(root)
    config = demo_gateway_settings(root)
    assert (
        config.platform_github_app_id == 4040
        and config.platform_github_api_url == "http://127.0.0.1:8094/api"
    )
    assert (root / "platform-demo-api-key").read_text() == demo_api_key(config.encryption_key_file)
    from kubbiai.platform.automation.adapters.tables import agents, heartbeats
    from kubbiai.platform.identity.adapters.tables import teams
    from kubbiai.platform.integrations.adapters.tables import connectors
    from kubbiai.platform.work.adapters.tables import cards, products

    state = GatewayStore(config)
    # Nothing is registered by hand: no products, teams, cards, agents, heartbeats or connectors.
    with state.engine.connect() as c:
        for table in (products, teams, cards, agents, heartbeats, connectors):
            assert c.execute(select(table)).first() is None, table.name
    state.engine.dispose()


@pytest.mark.skipif(
    not (APP_ROOT / "index.html").is_file(), reason="front-end build not generated (make web)"
)
def test_generated_build_is_served_with_the_contract_csp(platform):  # noqa: F811
    headers = platform.headers(OTHER)
    page = platform.client.get("/kubbi/app", headers=headers)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    # Forms post here, and to GitHub's web origin for the App manifest (docs/github.md).
    assert page.headers["content-security-policy"] == APP_CSP.replace(
        "form-action 'self'", "form-action 'self' https://github.com"
    )
    assert platform.client.get("/kubbi/app/esteira", headers=headers).text == page.text
    # Every script, stylesheet and font the index references is served from the same build.
    for asset in re.findall(r'(?:src|href)="(/kubbi/app/[^"]+)"', page.text):
        served = platform.client.get(asset, headers=headers)
        assert served.status_code == 200, asset
        assert served.headers["content-type"].split(";")[0] in ("text/javascript", "text/css"), asset


def test_first_access_with_parallel_requests_creates_the_person_once(environment):
    """The SPA fires several requests on someone's first access; none may fail on the insert."""
    fresh = [f"demo-first-{n}" for n in range(3)]

    def add(policy):
        for subject in fresh:
            policy["identities"][subject] = json.loads(json.dumps(policy["identities"][OTHER]))

    edit_policy(environment, add)
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        paths = ["/teams", "/me", "/cards", "/notifications", "/org", "/products"] * 2
        calls = [(subject, path) for subject in fresh for path in paths]
        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            statuses = list(pool.map(lambda call: env.get(*call).status_code, calls))
        assert set(statuses) == {200}, statuses
        with env.gateway.store.engine.connect() as c:
            created = c.execute(select(events.c.actor).where(events.c.type == "person_created")).scalars()
            assert sorted(created) == fresh


def test_people_in_responses_carry_name_and_photo_never_email(platform):  # noqa: F811
    env = platform
    teams = organization(env)
    assert (
        env.put(ADMIN, "/me/profile", {"display_name": "Ana PO", "email": "ana@example.com"}).status_code
        == 200
    )
    # Without Slack or Google Chat set up for the organization, `contact` reaches nobody.
    expected = {
        "subject": ADMIN,
        "display_name": "Ana PO",
        "github_login": None,
        "avatar_url": None,
        "contact": {"slack": None, "google_chat": None},
    }
    added = env.post(
        ADMIN,
        f"/teams/{teams['devsec']['id']}/members",
        {"subject": ADMIN, "display_name": "A", "role": "po"},
    )
    assert added.json()["person"] == expected
    key = new_card(env, teams["secops"])
    detail = card(env, ADMIN, key)
    assert detail["requester_person"] == expected
    authors = [a["author_person"] for a in detail["artifact_history"]]
    assert authors and all(set(a) == set(expected) and "email" not in a for a in authors)
    agent = env.post(
        ADMIN, "/agents", {"team_id": teams["secops"]["id"], "name": "Triagem", "stage": "refinamento"}
    )
    assert agent.json()["created_by_person"] == expected
    assert "ana@example.com" not in json.dumps([detail, agent.json(), added.json()])


def test_inbox_archives_without_touching_read(platform):  # noqa: F811
    teams = organization(platform)
    key = new_card(platform, teams["secops"], subject=OTHER)
    platform.post(OTHER, f"/cards/{key}/comments", {"body": "Pode olhar?"})
    platform.settle()
    inbox = platform.get(ADMIN, "/notifications").json()
    first = inbox["data"][0]
    unread = inbox["unread"]
    assert not first["read"] and first["archived_at"] is None and unread >= 1
    # Only the owner archives their own; someone else's answers like a missing one.
    assert platform.post(OTHER, f"/notifications/{first['id']}/archive").status_code == 404
    assert platform.post(ADMIN, f"/notifications/{first['id']}/archive").json() == {
        "id": first["id"],
        "archived": True,
    }
    after = platform.get(ADMIN, "/notifications").json()
    assert first["id"] not in {n["id"] for n in after["data"]} and after["unread"] == unread - 1
    archived = platform.get(ADMIN, "/notifications", params={"state": "archived"}).json()["data"]
    assert [(n["id"], n["read"]) for n in archived] == [(first["id"], False)] and archived[0]["archived_at"]
    assert all(
        not n["read"]
        for n in platform.get(ADMIN, "/notifications", params={"state": "unread"}).json()["data"]
    )
    assert platform.post(ADMIN, f"/notifications/{first['id']}/unarchive").json()["archived"] is False
    assert platform.get(ADMIN, "/notifications").json()["unread"] == unread
    assert platform.get(ADMIN, "/notifications", params={"state": "lixo"}).json() == {
        "detail": "invalid_state"
    }
