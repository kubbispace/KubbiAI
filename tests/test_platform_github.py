"""GitHub App integration: sync, user link, webhook security, PR-driven gates and cross-org access."""

import base64
import hashlib
import hmac
import json
import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kubbiai.pi_demo import prepare_platform
from kubbiai.platform.demo_github import INSTALLATION_ID, ORG, create_fake_github
from kubbiai.platform.identity.adapters.tables import people
from kubbiai.platform.integrations.adapters.tables import github_accounts
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    API,
    ORIGIN,
    OTHER,
    THIRD,
    build_env,
    platform,
)

WEBHOOK = "/kubbi/platform/github/webhook"
HARNESS = f"{ORG}/kubbiai"


@pytest.fixture
def gh(environment):
    prepare_platform(environment["root"])
    fake = create_fake_github(environment["root"])
    fake.state.github.outbox = []
    env = build_env(environment, github_app=fake)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.settle()  # the App is already installed: discovery and first sync
        yield env


def forward(env) -> list:
    """Delivers what the simulated GitHub sent, as GitHub would, and waits for the processing."""
    responses = []
    while env.fake.outbox:
        headers, body = env.fake.outbox.pop(0)
        responses.append(env.client.post(WEBHOOK, content=body, headers=headers))
        env.settle()
    return responses


def fire(env, event):
    env.client.portal.call(env.fake.deliver, *event)
    return forward(env)


def signed(env, event, payload, delivery="d-1", secret=None):
    body = json.dumps(payload).encode()
    key = secret or (env.root / "github-webhook-secret").read_bytes().strip()
    signature = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": signature}
    return env.client.post(WEBHOOK, content=body, headers={**headers, "Content-Type": "application/json"})


def connect(env, subject, github_user):
    started = env.client.get(API + "/github/connect", headers=env.headers(subject))
    assert started.status_code == 302, started.text
    params = {k: v[0] for k, v in parse_qs(urlsplit(started.headers["location"]).query).items()}
    assert params["code_challenge_method"] == "S256" and "code_verifier" not in params
    with TestClient(env.fake_app, follow_redirects=False) as github:
        approved = github.post("/login/oauth/authorize", data={**params, "user": github_user})
    target = urlsplit(approved.headers["location"])
    done = env.client.get(target.path + "?" + target.query, headers=env.headers(subject))
    assert done.status_code == 302 and done.headers["location"].endswith("github=connected"), done.headers
    return done


def syncs(env) -> list[dict]:
    with env.gateway.store.engine.connect() as c:
        return [e.data for e in c.execute(select(events.c.data).where(events.c.type == "github_sync"))]


def team(env, slug):
    return next(t for t in env.get(ADMIN, "/teams").json()["data"] if t["github_slug"] == slug)


def test_sync_maps_teams_roles_and_is_idempotent(gh):
    integration = gh.get(ADMIN, "/integrations/github").json()
    assert integration["configured"] and integration["install_url"].endswith(
        "/apps/kubbiai-demo/installations/new"
    )
    (installation,) = integration["installations"]
    assert (installation["org"], installation["repos"], installation["teams"]) == (ORG, 3, 4)
    assert gh.get(OTHER, "/integrations/github").json()["install_url"] is None
    devsec = team(gh, "platform")
    assert devsec["source"] == "github" and devsec["github_org"] == ORG
    # Nobody has linked GitHub yet: every member is a guest, maintainers are tech leads.
    roles = {m["github_login"]: (m["role"], m["status"]) for m in devsec["members"]}
    assert roles == {
        "alice-chen": ("tech_lead", "convidado"),
        "juliana-platform": ("tech_lead", "convidado"),
        "bob-silva": ("dev", "convidado"),
        "carla-devsec": ("dev", "convidado"),
        "fernanda-product": ("dev", "convidado"),
    }
    # Team lists carry logins only; guests get the name of their GitHub profile, and a photo.
    carla = next(m for m in devsec["members"] if m["github_login"] == "carla-devsec")
    assert (
        carla["display_name"] == "Carla Nunes" and carla["avatar_url"] == "/kubbi/platform/api/avatars/1003"
    )

    connect(gh, ADMIN, 1001)
    connect(gh, OTHER, 1002)
    me = gh.get(ADMIN, "/me").json()
    assert me["github"] == {"available": True, "connected": True, "login": "alice-chen"}
    assert me["avatar_url"] == "/kubbi/platform/api/avatars/1001"
    assert me["onboarding"]["github"] is True
    assert {m["team"]: m["role"] for m in me["memberships"]} == {
        "Platform": "tech_lead",
        "SecOps": "tech_lead",
        "SOC": "tech_lead",
        "AppSec": "dev",
    }
    assert {t["slug"] for t in gh.get(ADMIN, "/me/github").json()["teams"]} == {
        "platform",
        "secops",
        "soc",
        "appsec",
    }

    before = len(syncs(gh))
    assert gh.post(OTHER, f"/integrations/github/{INSTALLATION_ID}/sync").status_code == 403
    assert gh.post(ADMIN, f"/integrations/github/{INSTALLATION_ID}/sync").status_code == 202
    gh.settle()
    assert len(syncs(gh)) == before + 1
    assert syncs(gh)[-1] == {
        "installation_id": INSTALLATION_ID,
        "repos": 0,
        "teams": 0,
        "members_added": 0,
        "members_removed": 0,
        "roles": 0,
    }

    secops = team(gh, "secops")
    # The tech lead gives the PO role on the platform; the next sync keeps it.
    assert gh.patch(OTHER, f"/teams/{secops['id']}/members/github:1004", {"role": "po"}).status_code == 403
    assert gh.patch(ADMIN, f"/teams/{secops['id']}/members/github:1004", {"role": "po"}).status_code == 200
    # A tech lead who is not admin manages only the team they lead.
    appsec = team(gh, "appsec")
    assert gh.patch(OTHER, f"/teams/{appsec['id']}/members/{ADMIN}", {"role": "qa"}).status_code == 200
    assert gh.delete(ADMIN, f"/teams/{secops['id']}/members/{OTHER}").json() == {
        "detail": "managed_by_github"
    }

    # Removed from the GitHub team: removed from the platform team at the next membership event.
    gh.fake.teams["secops"]["members"].remove(1002)
    payload = {"action": "removed", "installation": {"id": INSTALLATION_ID}, "team": {"slug": "secops"}}
    assert signed(gh, "membership", payload, delivery="m-1").status_code == 202
    gh.settle()
    members = {m["subject"]: m["role"] for m in team(gh, "secops")["members"]}
    assert members == {
        ADMIN: "tech_lead",
        "github:1010": "tech_lead",
        "github:1004": "po",
        "github:1006": "dev",
    }
    assert syncs(gh)[-1]["members_removed"] == 1
    assert "SecOps" not in {m["team"] for m in gh.get(OTHER, "/me").json()["memberships"]}


def test_webhook_needs_a_valid_signature_and_ignores_replays(gh):
    payload = {"action": "edited", "installation": {"id": INSTALLATION_ID}, "team": {"slug": "platform"}}
    before = len(syncs(gh))
    assert signed(gh, "team", payload, secret=b"wrong").status_code == 401
    body = json.dumps(payload).encode()
    unsigned = gh.client.post(
        WEBHOOK, content=body, headers={"X-GitHub-Event": "team", "X-GitHub-Delivery": "x"}
    )
    assert unsigned.status_code == 401
    assert signed(gh, "team", payload, delivery="dup-1").json() == {"status": "queued"}
    assert signed(gh, "team", payload, delivery="dup-1").json() == {"status": "duplicate"}
    gh.settle()
    assert len(syncs(gh)) == before + 1
    assert signed(gh, "star", payload, delivery="p-1").json() == {"status": "ignored"}
    assert signed(gh, "team", payload, delivery="../etc").status_code == 422
    # An installation the platform does not know cannot trigger anything.
    stranger = {**payload, "installation": {"id": 999}}
    assert signed(gh, "team", stranger, delivery="s-1").status_code == 202
    gh.settle()
    assert len(syncs(gh)) == before + 1


def harness_card(env, title="Exportar a linha do tempo em PDF", dev_workflow="deploy-dev"):
    devsec = team(env, "platform")
    product = {"key": "HAR", "name": "Harness", "team_id": devsec["id"], "repos": [HARNESS]}
    if dev_workflow:
        product["dev_workflow"] = dev_workflow
    outside = {**product, "repos": [f"{ORG}/soc-automations-backend"]}
    assert env.post(ADMIN, "/products", outside).json() == {"detail": "repo_not_in_team"}
    created = env.post(ADMIN, "/products", product)
    assert created.status_code == 201, created.text
    card = env.post(
        OTHER,
        "/cards",
        {
            "title": title,
            "requirement": "Exportar a linha do tempo da investigação em PDF com as aprovações.",
            "product_id": created.json()["id"],
        },
    ).json()
    env.settle()
    assert card["repo"] == HARNESS
    return card["key"]


def test_execution_opens_a_draft_pr_and_github_drives_the_gates(gh, caplog):
    caplog.set_level(logging.DEBUG)
    connect(gh, ADMIN, 1001)
    connect(gh, OTHER, 1002)
    key = harness_card(gh)
    seen = []

    def get(subject):
        response = gh.get(subject, f"/cards/{key}")
        seen.append(response.text)
        return response.json()

    assert get(ADMIN)["stage"] == "revisao"
    assert gh.act(ADMIN, key, "approve_spec").status_code == 200
    forward(gh)  # the pull_request "opened" GitHub sends after the PR is created
    card = get(OTHER)
    assert card["stage"] == "quality_gate", card["status_detail"]
    (pr,) = card["prs"]
    assert pr["draft"] and pr["head_ref"].startswith(f"feat/{key}/exportar-a-linha-do-tempo")
    opened = gh.fake.pulls["kubbiai"][pr["number"]]
    assert (
        opened["title"] == f"feat({key}): Exportar a linha do tempo em PDF"
        and "## Acceptance Criteria" in opened["body"]
    )
    plan = base64.b64decode(
        gh.fake.contents[("kubbiai", pr["head_ref"], f"docs/plans/{key}.md")]["content"]
    ).decode()
    assert plan == card["artifacts"]["plan"]["content"]
    # The PR was written with a token restricted to the card's repository.
    assert ("kubbiai",) in {scope for _, scope in gh.fake.installation_tokens.values()}
    assert "record_check" not in card["allowed_actions"]
    manual = gh.act(OTHER, key, "record_check", data={"name": "tests", "status": "pass"})
    assert manual.json() == {"detail": "managed_by_github"}

    sha = gh.fake.refs["kubbiai"][pr["head_ref"]]
    fire(gh, gh.fake.check_run("kubbiai", sha, "tests", "success"))
    fire(gh, gh.fake.check_run("kubbiai", sha, "lint", "failure"))  # not required by the branch protection
    checks = {c["name"]: (c["status"], c["source"], c["required"]) for c in get(OTHER)["checks"]}
    assert checks["tests"] == ("pass", "github", True) and checks["sast"] == ("pending", "github", True)
    assert checks["lint"] == ("fail", "github", False)
    assert "sast" in get(OTHER)["status_detail"]  # the card says what it still waits for
    fire(gh, gh.fake.check_run("kubbiai", sha, "sast", "success"))
    card = get(OTHER)
    assert card["stage"] == "quality_gate"  # review missing
    assert card["status_detail"] == "Checks green; awaiting code review approval."
    fire(gh, gh.fake.review("kubbiai", pr["number"], "approved"))
    card = get(OTHER)
    assert (
        card["stage"] == "quality_gate"
        and {c["name"]: c["status"] for c in card["checks"]}["review"] == "pass"
    )
    assert "deploy-dev" in card["status_detail"] and sha[:7] in card["status_detail"]
    fire(gh, gh.fake.workflow_run("kubbiai", pr["number"], conclusion="failure"))
    assert get(OTHER)["stage"] == "quality_gate"  # the deploy in dev did not succeed
    fire(gh, gh.fake.workflow_run("kubbiai", pr["number"]))
    assert get(OTHER)["stage"] == "dev"
    fire(gh, gh.fake.verify("kubbiai", pr["number"]))
    card = get(ADMIN)
    assert card["stage"] == "aprovacao" and card["artifacts"]["dev_evidence"]["author"] == "github"

    # Merged before the release approval: an alert, and the card does not conclude.
    fire(gh, gh.fake.merge("kubbiai", pr["number"]))
    card = get(ADMIN)
    assert card["stage"] == "aprovacao" and "merge_without_approval" in [e["type"] for e in card["events"]]
    assert any(n["title"].startswith("Alert") for n in gh.get(ADMIN, "/notifications").json()["data"])
    assert gh.act(ADMIN, key, "approve_release").status_code == 200
    assert get(ADMIN)["stage"] == "concluido"

    tokens = [*gh.fake.installation_tokens, *gh.fake.user_tokens, *gh.fake.refresh_tokens]
    seen += [
        gh.get(ADMIN, path).text for path in ("/me", "/me/github", "/integrations/github", "/repos", "/teams")
    ]
    with gh.gateway.store.engine.connect() as c:
        stored = json.dumps(
            [dict(r) for table in (people, github_accounts) for r in c.execute(select(table)).mappings()],
            default=str,
        )
    assert tokens and not any(t in text for t in tokens for text in [*seen, caplog.text, stored])


def test_pr_links_by_key_only_in_the_cards_repository(gh):
    connect(gh, ADMIN, 1001)
    key = harness_card(gh, dev_workflow=None)

    def opened(repo, number, branch, title):
        gh.fake.refs[repo][branch] = gh.fake._sha(branch)
        pr = {"number": number, "title": title, "body": "", "state": "open", "draft": False, "merged": False}
        gh.fake.pulls[repo][number] = {**pr, "head": branch, "base": "main"}
        payload = gh.fake.envelope(
            repo, {"action": "opened", "pull_request": gh.fake.pr_json(repo, gh.fake.pulls[repo][number])}
        )
        return fire(gh, ("pull_request", payload))

    opened("cluster-workers", 7, "fix/tela", f"fix({key}): outro repositório")
    opened("kubbiai", 8, "hotfix-sem-chave", "ajuste sem chave")
    assert gh.get(ADMIN, f"/cards/{key}").json()["prs"] == []
    opened("kubbiai", 9, "hotfix-pdf", f"fix({key}): ajuste do PDF")
    card = gh.get(ADMIN, f"/cards/{key}").json()
    assert [p["number"] for p in card["prs"]] == [9]
    # A card still being refined does not jump stages because of a PR.
    assert card["stage"] == "revisao"


def test_onboarding_is_resumable_and_github_is_optional(platform):  # noqa: F811
    me = platform.get(OTHER, "/me").json()
    assert me["onboarding"] == {
        "profile": False,
        "github": False,
        "teams": False,
        "keys": False,
        "completed": False,
    }
    assert me["github"] == {"available": False, "connected": False, "login": None}
    profile = platform.put(OTHER, "/me/profile", {"display_name": "Bruna Lima", "email": "bruna@example.com"})
    assert profile.json()["display_name"] == "Bruna Lima"
    assert platform.post(OTHER, "/me/onboarding", {"step": "keys", "done": True}).status_code == 200
    assert platform.post(OTHER, "/me/onboarding", {"step": "nope"}).status_code == 422
    # Leaving and coming back: the steps already done are kept.
    platform.users.clear()
    me = platform.get(OTHER, "/me").json()
    assert (me["onboarding"]["profile"], me["onboarding"]["keys"], me["onboarding"]["completed"]) == (
        True,
        True,
        False,
    )
    assert platform.post(OTHER, "/me/onboarding/complete").json()["onboarding"]["completed"] is True
    # Without GitHub the person keeps using the platform: teams, cards, manual flow.
    assert platform.client.get(API + "/github/connect", headers=platform.headers(OTHER)).status_code == 404
    assert platform.delete(OTHER, "/me/github").status_code == 404
    assert platform.get(OTHER, "/integrations/github").json()["configured"] is False
    created = platform.post(
        OTHER, "/cards", {"title": "Pedido sem GitHub", "requirement": "Exportar alertas por cliente."}
    )
    assert created.status_code == 201 and created.json()["repo"] is None and created.json()["prs"] == []


def test_teams_of_another_org_stay_apart(gh):
    connect(gh, OTHER, 1002)
    app = gh.platform
    app.github.record_installation({"id": 77, "account": {"login": "outra-org"}})
    app.identity.enter(THIRD, None, None)
    app.identity.link_github(THIRD, 2001, "zeca")
    app.github.apply_snapshot(
        77,
        "outra-org",
        [{"id": 1, "full_name": "outra-org/app", "default_branch": "main"}],
        [
            {
                "id": 9,
                "slug": "plataforma",
                "name": "Plataforma",
                "members": [{"id": 2001, "login": "zeca", "role": "maintainer"}],
                "repos": [{"full_name": "outra-org/app"}],
            }
        ],
    )
    other_org = team(gh, "plataforma")
    devsec = team(gh, "platform")
    mine = gh.post(
        THIRD,
        "/cards",
        {
            "title": "Card da outra org",
            "requirement": "Algo só da outra organização.",
            "team_id": other_org["id"],
        },
    ).json()
    theirs = gh.post(
        OTHER,
        "/cards",
        {"title": "Card do DevSec", "requirement": "Algo só do DevSec.", "team_id": devsec["id"]},
    ).json()
    gh.settle()
    assert gh.get(OTHER, f"/cards/{mine['key']}").status_code == 404
    assert gh.get(THIRD, f"/cards/{theirs['key']}").status_code == 404
    assert gh.patch(THIRD, f"/teams/{devsec['id']}/members/{OTHER}", {"role": "po"}).status_code == 404
    product = {"key": "ZZZ", "name": "z", "team_id": devsec["id"], "repos": [HARNESS]}
    assert gh.post(THIRD, "/products", product).status_code == 403
    assert gh.get(THIRD, "/repos", params={"team_id": devsec["id"]}).status_code == 404
    assert [r["full_name"] for r in gh.get(THIRD, "/repos").json()["data"]] == ["outra-org/app"]
    assert "members" not in next(t for t in gh.get(THIRD, "/teams").json()["data"] if t["id"] == devsec["id"])
    # An event signed for the other installation cannot touch a repository of this org.
    pr = {
        "number": 3,
        "title": f"feat({theirs['key']}): x",
        "head": {"ref": "x", "sha": "1" * 40},
        "base": {"ref": "main"},
    }
    payload = {
        "action": "opened",
        "installation": {"id": 77},
        "repository": {"full_name": HARNESS},
        "pull_request": pr,
    }
    signed(gh, "pull_request", payload, delivery="cross-1")
    gh.settle()
    assert gh.get(OTHER, f"/cards/{theirs['key']}").json()["prs"] == []


def test_branch_slug_keeps_accented_words_readable():
    from kubbiai.platform.integrations.domain.github import slug

    assert slug("Exportar a linha do tempo da investigação") == "exportar-a-linha-do-tempo-da-investigaca"
    assert slug("Ação crítica: revisão de permissões", 60) == "acao-critica-revisao-de-permissoes"
    assert slug("!!!") == "card"


def test_demo_github_keeps_its_state_across_restarts():
    from kubbiai.platform.demo_github import FakeGitHub

    before = FakeGitHub("http://127.0.0.1:8094", None, b"secret", "client")
    before.pulls["kubbiai"][1] = {"number": 1, "title": "feat(HAR-1): x", "state": "open"}
    before.contents[("kubbiai", "feat/HAR-1/x", "docs/plans/HAR-1.md")] = {"content": "cGxhbm8="}
    before.user_tokens["token"] = (1001, 1.0)
    after = FakeGitHub("http://127.0.0.1:8094", None, b"secret", "client")
    after.load(before.dump())
    # A restarted demo must not reuse PR numbers the platform already linked to other cards.
    assert after.pulls["kubbiai"] == before.pulls["kubbiai"]
    assert after.contents == before.contents and after.user_tokens == {"token": (1001, 1.0)}


async def test_avatar_fetch_only_from_allowed_hosts_and_image_bytes():
    import httpx

    from kubbiai.platform.integrations.adapters.avatar_fetcher import AvatarFetcher
    from kubbiai.platform.integrations.application.ports import AvatarError
    from kubbiai.platform.integrations.domain.avatars import AVATAR_BYTES

    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 100
    calls = []

    def handler(request):
        calls.append(str(request.url))
        path = request.url.path
        if path == "/out":
            return httpx.Response(302, headers={"location": "https://evil.example/x.jpg"})
        if path == "/hop":
            return httpx.Response(302, headers={"location": "/u/2"})
        if path == "/big":
            return httpx.Response(
                200, content=b"\xff\xd8\xff" + b"0" * AVATAR_BYTES, headers={"content-type": "image/jpeg"}
            )
        if path == "/svg":
            return httpx.Response(
                200, content=b"<svg onload=alert(1)>", headers={"content-type": "image/jpeg"}
            )
        if path == "/html":
            return httpx.Response(200, content=jpeg, headers={"content-type": "text/html"})
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=jpeg, headers={"content-type": "image/jpeg", "etag": '"v1"'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as http:
        fetcher = AvatarFetcher(http, web_url="https://github.com", api_url="https://api.github.com")
        base = "https://avatars.githubusercontent.com"
        for url, code in (
            ("https://evil.example/a.jpg", "host_not_allowed"),
            ("http://avatars.githubusercontent.com/u/1", "host_not_allowed"),
            ("https://user:pw@avatars.githubusercontent.com/u/1", "host_not_allowed"),
            (base + "/out", "host_not_allowed"),
            (base + "/big", "too_large"),
            (base + "/svg", "invalid_type"),
            (base + "/html", "invalid_type"),
        ):
            with pytest.raises(AvatarError) as raised:
                await fetcher.fetch(url)
            assert raised.value.code == code, url
        # Nothing was requested from a host outside the list, not even after the redirect.
        assert not any("evil.example" in c for c in calls)
        assert await fetcher.fetch(base + "/hop") == (jpeg, "image/jpeg", '"v1"')
        assert await fetcher.fetch(base + "/u/1", '"v1"') is None


def test_avatars_are_served_privately_with_etag_and_need_a_session(gh):
    from kubbiai.platform.demo_github import AVATARS

    path = "/kubbi/platform/api/avatars/1003"
    assert gh.client.get(path).status_code == 401
    photo = gh.client.get(path, headers=gh.headers(OTHER))
    assert photo.status_code == 200 and photo.content == (AVATARS / "carla-devsec.jpg").read_bytes()
    assert photo.headers["content-type"] == "image/jpeg"
    assert photo.headers["cache-control"] == "private, max-age=86400"
    assert photo.headers["x-content-type-options"] == "nosniff"
    again = gh.client.get(path, headers={**gh.headers(OTHER), "If-None-Match": photo.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert gh.client.get("/kubbi/platform/api/avatars/999", headers=gh.headers(OTHER)).status_code == 404
    # Other platform responses stay no-store.
    assert gh.get(OTHER, "/me").headers["cache-control"] == "no-store"
    # A second sync the same day does not download the photos again.
    hits = gh.fake.avatar_hits
    assert hits >= 10
    gh.post(ADMIN, f"/integrations/github/{INSTALLATION_ID}/sync")
    gh.settle()
    assert gh.fake.avatar_hits == hits


def test_org_chart_shows_only_what_the_person_can_see(gh):
    connect(gh, ADMIN, 1001)
    connect(gh, OTHER, 1002)
    app = gh.platform
    app.github.record_installation({"id": 77, "account": {"login": "outra-org"}})
    app.identity.enter(THIRD, None, None)
    app.identity.link_github(THIRD, 2001, "zeca")
    app.github.apply_snapshot(
        77,
        "outra-org",
        [],
        [
            {
                "id": 9,
                "slug": "plataforma",
                "name": "Plataforma",
                "members": [{"id": 2001, "login": "zeca", "role": "maintainer"}],
            }
        ],
    )
    juridico = gh.post(ADMIN, "/teams", {"name": "Jurídico", "description": "manual"}).json()
    gh.post(ADMIN, f"/teams/{juridico['id']}/members", {"subject": ADMIN, "display_name": "A", "role": "po"})
    devsec = team(gh, "platform")
    agent = gh.post(ADMIN, "/agents", {"team_id": devsec["id"], "name": "Refinador", "stage": "refinamento"})
    assert agent.status_code == 201
    # Bob leaves AppSec on GitHub: the team stays in B's org chart, without its people.
    gh.fake.teams["appsec"]["maintainers"].remove(1002)
    gh.post(ADMIN, f"/integrations/github/{INSTALLATION_ID}/sync")
    gh.settle()

    def chart(subject):
        return {o["org"]: {t["name"]: t for t in o["teams"]} for o in gh.get(subject, "/org").json()["orgs"]}

    admin = chart(ADMIN)
    assert set(admin) == {ORG, "outra-org", None} and "Jurídico" in admin[None]
    mine = chart(OTHER)
    assert set(mine) == {ORG}
    assert mine[ORG]["AppSec"]["details_visible"] is False and mine[ORG]["AppSec"]["people"] == []
    people = mine[ORG]["Platform"]["people"]
    assert [p["role"] for p in people][:2] == ["tech_lead", "tech_lead"]
    juliana = next(p for p in people if p["github_login"] == "juliana-platform")
    assert juliana["status"] == "convidado" and juliana["display_name"] == "Juliana Santos"
    assert juliana["avatar_url"] == "/kubbi/platform/api/avatars/1007"
    me = next(p for p in people if p["subject"] == OTHER)
    assert me["status"] == "ativo" and me["avatar_url"] == "/kubbi/platform/api/avatars/1002"
    (refinador,) = mine[ORG]["Platform"]["agents"]
    assert (
        refinador["name"] == "Refinador" and refinador["running"] is False and refinador["last_run"] is None
    )
    assert mine[ORG]["AppSec"]["agents"] == []
    assert set(chart(THIRD)) == {"outra-org"}
