"""Skills, instructions and AGENTS.md of the GitHub repositories in the knowledge library:
team scope, a version per commit (idempotent), read-only on the platform."""

import base64

from sqlalchemy import select, update

from kubbiai.platform.demo_github import INSTALLATION_ID, ORG
from kubbiai.platform.integrations.adapters.tables import repos
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import ADMIN, OTHER, THIRD
from tests.test_platform_github import connect, fire, gh, team  # noqa: F401 - the `gh` fixture

K = "/knowledge"
SKILL = ".agents/skills/kubbiai-development/SKILL.md"


def library(env, subject) -> dict[str, dict]:
    rows = env.get(subject, K + "/resources", params={"status": "active"}).json()["data"]
    return {r["source_ref"].split(":", 1)[1]: r for r in rows if r["source"] == "github"}


def by_repo(env, subject, repo) -> dict[str, dict]:
    return {
        path: r for path, r in library(env, subject).items() if r["source_ref"].startswith(f"{ORG}/{repo}@")
    }


def knowledge_syncs(env) -> list[dict]:
    with env.gateway.store.engine.connect() as c:
        query = select(events.c.data).where(events.c.type == "knowledge_github_sync")
        return [e.data for e in c.execute(query)]


def test_repository_files_become_team_knowledge(gh):  # noqa: F811
    connect(gh, ADMIN, 1001)  # alice-chen: Platform and SecOps (maintainer), AppSec
    connect(gh, THIRD, 1004)  # SecOps only
    harness = by_repo(gh, ADMIN, "kubbiai")
    assert set(harness) == {
        "AGENTS.md",
        ".github/instructions/kubbiai.instructions.md",
        SKILL,
    }
    skill = harness[SKILL]
    assert (skill["kind"], skill["scope"], skill["status"], skill["owner"]) == (
        "skill",
        "team",
        "active",
        "github",
    )
    assert skill["title"] == "kubbiai-development" and skill["description"]
    assert skill["team_ids"] == [team(gh, "platform")["id"]]
    assert harness["AGENTS.md"]["kind"] == harness[".github/instructions/kubbiai.instructions.md"]["kind"]
    # The skill carries its references/ folder; the reference is not a resource of its own.
    version = gh.get(ADMIN, f"{K}/resources/{skill['id']}").json()["version"]
    assert "review-checklist.md" in version["content_md"]
    assert gh.get(ADMIN, f"{K}/ingestion/{skill['id']}").json()["status"] == "ready"
    # cluster-workers belongs to two teams: both see it.
    workers = by_repo(gh, ADMIN, "cluster-workers")
    assert {tuple(r["team_ids"]) for r in workers.values()} == {
        tuple(sorted([team(gh, "platform")["id"], team(gh, "appsec")["id"]]))
    }
    appsec = gh.get(ADMIN, K + "/resources", params={"team_id": team(gh, "appsec")["id"]}).json()["data"]
    assert {r["id"] for r in workers.values()} <= {r["id"] for r in appsec}
    # SecOps sees its own repository only, in the list and in the search.
    assert set(by_repo(gh, THIRD, "soc-automations")) >= {"AGENTS.md"}
    assert by_repo(gh, THIRD, "kubbiai") == {} and by_repo(gh, THIRD, "cluster-workers") == {}
    assert gh.get(THIRD, f"{K}/resources/{skill['id']}").status_code == 404
    hits = gh.get(THIRD, K + "/search", params={"q": "kubbiai gateway review checklist"}).json()["data"]
    assert skill["id"] not in {h["resource_id"] for h in hits}
    assert gh.get(OTHER, K + "/resources").json()["data"] == []  # not linked to GitHub: no team


def test_sync_is_idempotent_per_commit_and_follows_the_branch(gh):  # noqa: F811
    connect(gh, ADMIN, 1001)
    before = library(gh, ADMIN)
    syncs = len(knowledge_syncs(gh))
    # Same commit: nothing is read again, nothing changes.
    assert gh.post(ADMIN, f"/integrations/github/{INSTALLATION_ID}/sync").status_code == 202
    gh.settle()
    assert len(knowledge_syncs(gh)) == syncs and library(gh, ADMIN) == before
    # The same commit delivered again (e.g. the event replayed): no new version, no change.
    with gh.gateway.store.engine.begin() as c:
        c.execute(update(repos).values(knowledge_ref=None))
    gh.post(ADMIN, f"/integrations/github/{INSTALLATION_ID}/sync")
    gh.settle()
    replayed = knowledge_syncs(gh)[syncs:]
    assert len(replayed) == 3 and all(e["created"] == e["versions"] == e["archived"] == 0 for e in replayed)
    assert library(gh, ADMIN) == before

    skill = before[SKILL]
    text = gh.fake.contents[("kubbiai", "main", SKILL)]
    changed = base64.b64decode(text["content"]).decode() + "\n## Nova regra\n\nTodo PR roda o jscpd.\n"
    fire(gh, gh.fake.commit("kubbiai", SKILL, changed))
    after = library(gh, ADMIN)
    detail = gh.get(ADMIN, f"{K}/resources/{skill['id']}").json()
    # Only the changed file got a new version, already active (it went through code review).
    assert detail["current_version"] == 2 and "Todo PR roda o jscpd." in detail["version"]["content_md"]
    assert [v["number"] for v in detail["versions"]] == [2, 1]
    assert detail["version"]["source_ref"] == after[SKILL]["source_ref"] != skill["source_ref"]
    assert {p: r["current_version"] for p, r in after.items() if p != SKILL} == {
        p: r["current_version"] for p, r in before.items() if p != SKILL
    }
    assert knowledge_syncs(gh)[-1]["versions"] == 1 and knowledge_syncs(gh)[-1]["created"] == 0
    # A commit on another branch is not knowledge.
    fire(gh, gh.fake.commit("kubbiai", SKILL, "# rascunho", branch="feat/HAR-1/rascunho"))
    assert gh.get(ADMIN, f"{K}/resources/{skill['id']}").json()["current_version"] == 2
    # The file left the default branch: archived, history kept.
    fire(gh, gh.fake.commit("kubbiai", SKILL, None))
    gone = gh.get(ADMIN, f"{K}/resources/{skill['id']}").json()
    assert gone["status"] == "archived" and len(gone["versions"]) == 2
    assert SKILL not in library(gh, ADMIN)


def test_repository_knowledge_is_not_edited_on_the_platform(gh):  # noqa: F811
    connect(gh, ADMIN, 1001)
    skill = library(gh, ADMIN)[SKILL]
    assert gh.get(ADMIN, f"{K}/resources/{skill['id']}").json()["allowed_actions"] == []
    for path, body in (
        ("versions", {"content_md": "# outro"}),
        ("promote", {"to_scope": "organization"}),
        ("archive", None),
    ):
        response = gh.post(ADMIN, f"{K}/resources/{skill['id']}/{path}", body)
        assert (response.status_code, response.json()) == (409, {"detail": "managed_by_github"}), path
