"""docs/github.md: connecting GitHub through the platform.

The admin creates the GitHub App with GitHub's manifest flow (the simulated GitHub plays GitHub's
side): the platform keeps the App's key and secrets encrypted and starts using them at once. The
App installs on an organization (teams and repositories sync) or on a personal account; teams link
repositories in the platform and the sync keeps those links.
"""

import asyncio
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from kubbiai.pi_demo import prepare_platform
from kubbiai.platform.demo_github import ORG, create_fake_github
from kubbiai.platform.integrations.adapters.tables import github_app, installations
from kubbiai.platform.integrations.application.github_setup import GitHubSetup
from kubbiai.platform.integrations.domain.github import app_manifest
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Forbidden
from tests.platform_fixtures import ADMIN, API, ORIGIN, OTHER, THIRD, build_env

NO_APP = {
    "platform_github_app_id": None,
    "platform_github_app_slug": "",
    "platform_github_private_key_file": None,
    "platform_github_webhook_secret_file": None,
    "platform_github_client_id": "",
    "platform_github_client_secret_file": None,
}


@pytest.fixture
def fresh(environment):
    """A platform without a GitHub App yet, next to the simulated GitHub."""
    prepare_platform(environment["root"])
    fake = create_fake_github(environment["root"])
    fake.state.github.outbox = []
    env = build_env(environment, github_app=fake, **NO_APP)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.settle()
        yield env


def create_app(env, subject=ADMIN, **body):
    started = env.post(
        subject,
        "/integrations/github/app",
        {"owner": "organization", "org": ORG, "name": "KubbiAI test", **body},
    )
    assert started.status_code == 200, started.text
    target = urlsplit(started.json()["action"])
    with TestClient(env.fake_app, follow_redirects=False) as github:
        page = github.post(target.path + "?" + target.query, data={"manifest": started.json()["manifest"]})
    assert page.status_code == 200, page.text
    back = urlsplit(re.search(r'id="create" href="([^"]+)"', page.text)[1].replace("&amp;", "&"))
    return back.path + "?" + back.query


def test_the_admin_creates_the_app_and_the_platform_uses_it_at_once(fresh):
    before = fresh.get(ADMIN, "/integrations/github").json()
    assert before["configured"] is False and before["can_create_app"] is True and before["app"] is None
    assert fresh.get(OTHER, "/integrations/github").json()["can_create_app"] is False
    refused = fresh.post(OTHER, "/integrations/github/app", {"owner": "personal", "name": "KubbiAI test"})
    assert refused.status_code == 403
    invalid = fresh.post(
        ADMIN, "/integrations/github/app", {"owner": "organization", "org": "-bad", "name": "KubbiAI"}
    )
    assert invalid.status_code == 422

    started = fresh.post(
        ADMIN, "/integrations/github/app", {"owner": "organization", "org": ORG, "name": "KubbiAI test"}
    )
    manifest = started.json()["manifest"]
    assert started.json()["action"].startswith(
        f"http://127.0.0.1:8094/organizations/{ORG}/settings/apps/new?state="
    )
    # A local platform: no webhook (GitHub refuses a hook URL it cannot reach, even an inactive
    # one) and no events; redirect, OAuth callback and setup point back here.
    assert "hook_attributes" not in manifest and '"default_events": []' in manifest
    assert f"{ORIGIN}/kubbi/platform/github/app/created" in manifest
    assert '"contents": "write"' in manifest and '"members": "read"' in manifest

    callback = create_app(fresh)
    # Someone else cannot finish the admin's creation.
    stolen = fresh.client.get(callback, headers=fresh.headers(OTHER))
    assert stolen.status_code == 302 and stolen.headers["location"].endswith("github=invalid_state")
    done = fresh.client.get(callback, headers=fresh.headers(ADMIN))
    # A refused attempt leaves the state to its owner, who uses it once.
    assert done.status_code == 302, done.text
    assert done.headers["location"] == "/kubbi/app/integracoes?github=app_created"
    again = fresh.client.get(callback, headers=fresh.headers(ADMIN))
    assert again.headers["location"].endswith("github=invalid_state")

    fresh.settle()
    after = fresh.get(ADMIN, "/integrations/github").json()
    assert after["configured"] and after["user_auth"] and after["can_create_app"] is False
    assert after["app"]["source"] == "platform" and after["app"]["owner"] == ORG and after["install_url"]
    # Discovered and synced with the new credentials: the organization's repositories and teams.
    (installation,) = after["installations"]
    assert installation["repos"] == 3 and installation["teams"] >= 1 and installation["status"] == "active"
    # The key and secrets are stored encrypted, never in clear.
    with fresh.gateway.store.engine.connect() as c:
        stored = dict(c.execute(select(github_app)).mappings().one())
    pem = (fresh.root / "github-app.pem").read_text()
    assert stored["private_key"] != pem and "PRIVATE KEY" not in stored["private_key"]
    assert "PRIVATE KEY" not in fresh.get(ADMIN, "/integrations/github").text
    # A second App is refused while one exists.
    assert (
        fresh.post(ADMIN, "/integrations/github/app", {"owner": "personal", "name": "Other"}).status_code
        == 409
    )


def test_a_server_configured_app_wins(environment):
    prepare_platform(environment["root"])
    fake = create_fake_github(environment["root"])
    fake.state.github.outbox = []
    env = build_env(environment, github_app=fake)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.settle()
        view = env.get(ADMIN, "/integrations/github").json()
        assert view["app"] == {"source": "server", "slug": "kubbiai-demo"} and view["can_create_app"] is False
        assert (
            env.post(ADMIN, "/integrations/github/app", {"owner": "personal", "name": "X1"}).status_code
            == 409
        )


def test_teams_link_repositories_and_the_sync_keeps_them(fresh):
    fresh.client.get(create_app(fresh), headers=fresh.headers(ADMIN))
    fresh.settle()
    team = fresh.post(ADMIN, "/teams", {"name": "Juice", "description": "manual team"}).json()
    added = fresh.post(
        ADMIN, f"/teams/{team['id']}/members", {"subject": THIRD, "display_name": THIRD, "role": "tech_lead"}
    )
    assert added.status_code == 201, added.text
    path = f"/teams/{team['id']}/repos"
    assert fresh.get(ADMIN, path).json() == {"data": [], "can_link": True}
    # The admin links any repository the App reaches; the list is searchable and paged.
    linkable = fresh.get(ADMIN, path + "/linkable?q=soc").json()
    assert linkable["total"] == 1 and linkable["data"][0]["full_name"] == f"{ORG}/soc-automations"
    linked = fresh.post(ADMIN, path, {"repo": f"{ORG}/soc-automations"})
    assert linked.status_code == 200, linked.text
    assert linked.json()["data"] == [{"full_name": f"{ORG}/soc-automations", "source": "manual"}]
    # A tech lead without GitHub connected links nothing of an organization's; outsiders see nothing.
    assert fresh.get(THIRD, path + "/linkable").json() == {"data": [], "total": 0}
    assert fresh.post(THIRD, path, {"repo": f"{ORG}/kubbiai"}).status_code == 403
    assert fresh.get(OTHER, path).status_code == 404
    # The team's products can use it now.
    product = fresh.post(
        ADMIN,
        "/products",
        {"key": "JUI", "name": "Juice", "team_id": team["id"], "repos": [f"{ORG}/soc-automations"]},
    )
    assert product.status_code == 201, product.text
    # A new sync rewrites GitHub's team repositories and keeps the links made here.
    for installation in fresh.get(ADMIN, "/integrations/github").json()["installations"]:
        assert fresh.post(ADMIN, f"/integrations/github/{installation['id']}/sync").status_code == 202
    fresh.settle()
    assert fresh.get(ADMIN, path).json()["data"] == [
        {"full_name": f"{ORG}/soc-automations", "source": "manual"}
    ]
    synced = next(
        t for t in fresh.get(ADMIN, "/teams").json()["data"] if t.get("source") == "github" and t.get("repos")
    )
    github_repo = synced["repos"][0]
    refused = fresh.client.delete(
        API + f"/teams/{synced['id']}/repos", params={"repo": github_repo}, headers=fresh.headers(ADMIN)
    )
    assert refused.status_code == 409 and refused.json()["detail"] == "repo_from_github"
    removed = fresh.client.delete(
        API + path, params={"repo": f"{ORG}/soc-automations"}, headers=fresh.headers(ADMIN)
    )
    assert removed.status_code == 200 and removed.json()["data"] == []
    # Uninstalled on GitHub: its repositories are no longer offered nor linkable.
    with fresh.gateway.store.engine.begin() as c:
        c.execute(update(installations).values(status="removed"))
    assert fresh.get(ADMIN, path + "/linkable").json() == {"data": [], "total": 0}
    assert fresh.get(ADMIN, "/repos").json()["data"] == []  # the Environments and product pickers
    assert fresh.post(ADMIN, path, {"repo": f"{ORG}/soc-automations"}).status_code == 404


class Repo:
    """The installations and repositories a personal account and an organization bring."""

    def __init__(self):
        self.linked = []

    def installations(self):
        return [
            {"id": 1, "account": "Luan", "account_type": "User", "status": "active"},
            {"id": 2, "account": "acme", "account_type": "Organization", "status": "active"},
        ]

    def installation(self, installation_id):
        return next(i for i in self.installations() if i["id"] == installation_id)

    def repo(self, full_name):
        return {
            "luan/juice-shop": {"id": 10, "installation_id": 1, "present": True},
            "acme/api": {"id": 20, "installation_id": 2, "present": True},
        }.get(full_name)

    def linkable_repos(self, team_id, scope, q, limit, offset):
        rows = [
            {"full_name": "luan/juice-shop", "private": False, "installation_id": 1},
            {"full_name": "acme/api", "private": True, "installation_id": 2},
        ]
        rows = [r for r in rows if scope is None or r["installation_id"] in scope]
        return rows, len(rows)

    def link_team_repo(self, tx, team_id, repo_id):
        self.linked.append((team_id, repo_id))
        return True

    def team_repo_links(self, team_id):
        return []

    def app(self):
        return {"public": False, "owner": "luan"}


class Uow:
    def begin(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_person_brings_their_own_account():
    """A tech lead links their own personal repositories; an organization's come through GitHub's
    teams (or an admin). A person installs the App on their own account only."""
    people = {"luan": {"github_login": "luan"}, "bob": {"github_login": "bob"}}
    client = SimpleNamespace(
        source="platform", install_url="https://github.test/apps/kubbi/installations/new", configured=True
    )
    setup = GitHubSetup(
        Uow(),
        Repo(),
        SimpleNamespace(record=lambda *a, **k: None, record_now=lambda *a, **k: None),
        client,
        None,
    )
    setup.teams = SimpleNamespace(
        team=lambda team_id: {"id": team_id}, person=lambda subject: people.get(subject)
    )
    lead = Actor("luan", False, {5: "tech_lead"}, "Luan")
    assert [r["full_name"] for r in setup.linkable(lead, 5, None, 0)["data"]] == ["luan/juice-shop"]
    setup.link(lead, 5, "luan/juice-shop")
    assert setup.repo.linked == [(5, 10)]
    with pytest.raises(Forbidden):
        setup.link(lead, 5, "acme/api")
    with pytest.raises(Forbidden):
        setup.linkable(Actor("luan", False, {5: "dev"}, "Luan"), 5, None, 0)
    # A private App installs only on its owner's account.
    assert setup.install_url(lead) == client.install_url
    assert setup.install_url(Actor("bob", False, {}, "Bob")) is None

    async def installation(installation_id):
        account = (
            {"login": "luan", "type": "User"}
            if installation_id == 1
            else {"login": "acme", "type": "Organization"}
        )
        return {"id": installation_id, "account": account}

    registered = []

    async def register(item):
        registered.append(item["id"])

    client.installation = installation
    setup.automation = SimpleNamespace(register=register)
    asyncio.run(setup.installed(lead, 1))
    with pytest.raises(Forbidden):
        asyncio.run(setup.installed(lead, 2))
    assert registered == [1]


def test_only_a_public_platform_asks_github_for_webhooks():
    public = app_manifest("https://kubbi.example.com/", "KubbiAI", public=False)
    assert public["hook_attributes"] == {
        "url": "https://kubbi.example.com/kubbi/platform/github/webhook",
        "active": True,
    }
    assert "pull_request" in public["default_events"]
    for origin in ("http://localhost:8081", "https://kubbi.test", "http://kubbi.example.com"):
        local = app_manifest(origin, "KubbiAI", public=False)
        assert "hook_attributes" not in local and local["default_events"] == []
        assert local["redirect_url"] == origin + "/kubbi/platform/github/app/created"
