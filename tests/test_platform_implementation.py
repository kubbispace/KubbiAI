"""docs/task-workspaces.md, rollout 2: the AI writes an approved plan's code.

With a cluster runner serving task workspaces, a plan waits for a person's approval; the approval of
that plan version starts the code turn in a code workspace, the platform runs the checks and pushes
one commit to `kubbi/<key>` (fast-forward only) with a draft pull request, audited with the approval.
The test plays the cluster runner over HTTP."""

import base64
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kubbiai.pi_demo import prepare_platform
from kubbiai.platform.automation.domain import implementation as coding
from kubbiai.platform.demo_github import ORG, create_fake_github
from kubbiai.platform.integrations.domain.github import push_refusal
from kubbiai.platform.operations.adapters import workspace_routes
from kubbiai.platform.shared.adapters.audit import events
from tests.platform_fixtures import ADMIN, ORIGIN, OTHER, build_env
from tests.test_platform_github import connect, forward, harness_card

W = "/kubbi/platform/code-runners/workspaces"
WEBHOOK = "/kubbi/platform/github/webhook"


@pytest.fixture
def gh(environment, monkeypatch):
    monkeypatch.setattr(workspace_routes, "CLAIM_SECONDS", 1.0)
    prepare_platform(environment["root"])
    fake = create_fake_github(environment["root"])
    fake.state.github.outbox = []
    env = build_env(environment, github_app=fake)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.settle()
        yield env


def serving_runner(env) -> dict:
    created = env.post(ADMIN, "/code/runners", {"kind": "cluster", "name": "pool"})
    assert created.status_code == 201, created.text
    auth = {"Authorization": "Bearer " + created.json()["token"]}
    # An empty claim marks the pool as serving task workspaces.
    assert env.client.post(W + "/claim", json={"isolation": "kubernetes"}, headers=auth).status_code == 204
    return auth


def take(env, auth) -> dict:
    for _ in range(60):
        taken = env.client.post(W + "/claim", json={"isolation": "kubernetes"}, headers=auth)
        if taken.status_code == 200:
            return taken.json()
    raise AssertionError("no workspace was requested")


def serve(env, auth, workspace_id: int, answer) -> list[dict]:
    """Relays the agent's calls to `answer` until the platform closes the workspace."""
    calls = []
    for _ in range(200):
        response = env.client.post(W + f"/{workspace_id}/calls/next", headers=auth)
        if response.status_code == 204:
            continue
        call = response.json()
        if call.get("close"):
            env.client.post(W + f"/{workspace_id}/state", json={"state": "closed"}, headers=auth)
            return calls
        calls.append(call)
        env.client.post(
            W + f"/{workspace_id}/calls/{call['call_id']}", json={"result": answer(call)}, headers=auth
        )
    raise AssertionError("the workspace was never closed")


def test_an_approved_plan_becomes_a_draft_pull_request(gh):
    connect(gh, ADMIN, 1001)
    connect(gh, OTHER, 1002)
    key = harness_card(gh)  # no runner yet: the refinement reads the code through the API
    auth = serving_runner(gh)
    assert gh.post(ADMIN, f"/cards/{key}/actions", {"action": "approve_spec"}).status_code == 200
    # The plan turn reads the code in a plan workspace: checkout only, read tools only.
    settling = threading.Thread(target=gh.settle)
    settling.start()
    plan_job = take(gh, auth)
    assert plan_job["kind"] == "plan" and "mise install" not in plan_job["prepare"]
    gh.client.post(W + f"/{plan_job['id']}/state", json={"state": "ready"}, headers=auth)

    def read_only(call):
        assert call["tool"] in ("glob", "read", "grep")
        if call["tool"] == "glob":
            return {"paths": ["AGENTS.md", "pyproject.toml"], "truncated": False}
        return {"content": "# project\n", "total_lines": 1, "truncated": False}

    researched = serve(gh, auth, plan_job["id"], read_only)
    settling.join(60)
    assert [c["tool"] for c in researched] == ["glob", "read", "read"]
    forward(gh)
    card = gh.get(OTHER, f"/cards/{key}").json()
    # With a runner serving workspaces, the plan waits for a person instead of a plan-only PR.
    assert card["stage"] == "execucao" and card["status_detail"].startswith("Plan ready; approve it")
    assert card["prs"] == [] and "approve_plan" in card["allowed_actions"]
    # The tech lead may approve it too.
    assert "approve_plan" in gh.get(ADMIN, f"/cards/{key}").json()["allowed_actions"]
    version = card["artifacts"]["plan"]["version"]
    stale = gh.post(
        OTHER, f"/cards/{key}/actions", {"action": "approve_plan", "data": {"version": version + 1}}
    )
    assert stale.status_code == 409 and stale.json()["detail"] == "plan_outdated"

    approved = gh.post(
        OTHER, f"/cards/{key}/actions", {"action": "approve_plan", "data": {"version": version}}
    )
    assert approved.status_code == 200, approved.text
    settling = threading.Thread(target=gh.settle)
    settling.start()
    job = take(gh, auth)
    assert job["kind"] == "code" and job["ref"] == "main" and job["repo"] == f"{ORG}/kubbiai"
    head = gh.fake.refs["kubbiai"]["main"]
    gh.client.post(W + f"/{job['id']}/state", json={"state": "ready", "head_sha": head}, headers=auth)
    path, content = coding.demo_change(key, card["artifacts"]["plan"]["content"])

    def answer(call):
        if call["tool"] == "write":
            assert call["args"]["path"] == path
            return {"bytes": len(call["args"]["content"])}
        if call["tool"] == "changes":
            encoded = base64.b64encode(content.encode()).decode()
            return {
                "head": head,
                "files": [{"path": path, "status": "added", "mode": "100644", "content_b64": encoded}],
            }
        return {"exit_code": 0, "stdout": "ok", "stderr": ""}

    calls = serve(gh, auth, job["id"], answer)
    settling.join(60)
    assert [c["tool"] for c in calls][0] == "write" and calls[-1]["tool"] == "changes"
    forward(gh)  # the push and pull_request events GitHub sends

    branch = f"kubbi/{key}"
    card = gh.get(OTHER, f"/cards/{key}").json()
    (pr,) = card["prs"]
    assert pr["draft"] and pr["head_ref"] == branch and card["stage"] == "quality_gate"
    opened = gh.fake.pulls["kubbiai"][pr["number"]]
    assert f"from plan v{version}, approved by {OTHER}" in opened["body"]
    pushed = gh.fake.contents[("kubbiai", branch, path)]
    assert base64.b64decode(pushed["content"]).decode() == content
    commit = gh.fake.commits[gh.fake.refs["kubbiai"][branch]]
    assert commit["parents"] == [head] and commit["message"].startswith(f"feat({key}):")
    with gh.gateway.store.engine.connect() as c:
        audited = [
            dict(r)
            for r in c.execute(
                select(events).where(events.c.type.in_(("plan_approved", "code_pushed")))
            ).mappings()
        ]
    kinds = {e["type"]: e for e in audited}
    assert kinds["plan_approved"]["actor"] == OTHER
    assert kinds["code_pushed"]["data"]["plan_version"] == version
    assert kinds["code_pushed"]["data"]["approved_by"] == OTHER
    # The workspace is gone and the approval button with it (this version is approved).
    assert gh.platform.workspaces.workspace(job["id"])["state"] == "closed"
    assert "approve_plan" not in card["allowed_actions"]

    # A reviewer requests changes on the AI's PR: a follow-up turn on the same branch, on top of it.
    review = gh.fake.review("kubbiai", pr["number"], "changes_requested", body="Add a test for the lockout.")
    gh.client.portal.call(gh.fake.deliver, *review)
    while gh.fake.outbox:
        headers, body = gh.fake.outbox.pop(0)
        assert gh.client.post(WEBHOOK, content=body, headers=headers).status_code in (200, 202)
    settling = threading.Thread(target=gh.settle)
    settling.start()
    job = take(gh, auth)
    assert job["ref"] == branch
    top = gh.fake.refs["kubbiai"][branch]
    gh.client.post(W + f"/{job['id']}/state", json={"state": "ready", "head_sha": top}, headers=auth)
    test_file = base64.b64encode(b"def test_lockout(): ...\n").decode()

    def follow_up(call):
        if call["tool"] == "changes":
            added = {
                "path": "tests/test_lockout.py",
                "status": "added",
                "mode": "100644",
                "content_b64": test_file,
            }
            return {"head": top, "files": [added]}
        return answer(call)

    serve(gh, auth, job["id"], follow_up)
    settling.join(60)
    forward(gh)
    latest = gh.fake.commits[gh.fake.refs["kubbiai"][branch]]
    assert latest["parents"] == [top]  # fast-forward on the AI's own commit
    assert ("kubbiai", branch, "tests/test_lockout.py") in gh.fake.contents
    assert ("kubbiai", branch, path) in gh.fake.contents
    assert gh.get(OTHER, f"/cards/{key}").json()["status_detail"] != ""
    # The review is a message of the item's conversation, answered by that turn.
    said = gh.get(OTHER, f"/cards/{key}/conversation").json()
    texts = [m.get("body") for m in said.get("timeline", []) if m.get("type") == "message"]
    assert "Add a test for the lockout." in texts


def test_a_stopped_code_turn_resumes_with_retry(gh):
    """Stopping the AI while it writes the code keeps the approved plan: Retry runs the code turn
    again (it used to leave the item with nothing to press)."""
    connect(gh, ADMIN, 1001)
    connect(gh, OTHER, 1002)
    key = harness_card(gh)
    auth = serving_runner(gh)
    assert gh.post(ADMIN, f"/cards/{key}/actions", {"action": "approve_spec"}).status_code == 200
    settling = threading.Thread(target=gh.settle)
    settling.start()
    plan_job = take(gh, auth)
    gh.client.post(W + f"/{plan_job['id']}/state", json={"state": "ready"}, headers=auth)
    serve(gh, auth, plan_job["id"], lambda call: {"content": "", "total_lines": 0, "paths": []})
    settling.join(60)
    version = gh.get(OTHER, f"/cards/{key}").json()["artifacts"]["plan"]["version"]
    approved = gh.post(
        OTHER, f"/cards/{key}/actions", {"action": "approve_plan", "data": {"version": version}}
    )
    assert approved.status_code == 200, approved.text
    settling = threading.Thread(target=gh.settle)
    settling.start()
    job = take(gh, auth)
    (running,) = [r for r in gh.get(OTHER, f"/cards/{key}").json()["runs"] if r["status"] == "running"]
    stopped = gh.post(OTHER, f"/cards/{key}/conversation/stop", {"run_id": running["id"]})
    assert stopped.status_code == 200, stopped.text
    serve(gh, auth, job["id"], lambda call: {"exit_code": 0, "stdout": "", "stderr": ""})
    settling.join(60)
    card = gh.get(OTHER, f"/cards/{key}").json()
    assert card["status_detail"] == "AI stopped while writing the code; click Retry."
    assert "retry" in card["allowed_actions"] and "approve_plan" not in card["allowed_actions"]
    assert gh.post(OTHER, f"/cards/{key}/actions", {"action": "retry"}).status_code == 200
    settling = threading.Thread(target=gh.settle)
    settling.start()
    again = take(gh, auth)
    assert again["kind"] == "code"  # the code turn, not a new plan
    gh.client.post(W + f"/{again['id']}/state", json={"state": "failed", "error": "test"}, headers=auth)
    settling.join(60)
    plan = gh.get(OTHER, f"/cards/{key}").json()["artifacts"]["plan"]
    assert plan["version"] == version


def test_without_a_runner_the_plan_opens_its_pr_as_before(gh):
    connect(gh, ADMIN, 1001)
    key = harness_card(gh)
    assert gh.act(ADMIN, key, "approve_spec").status_code == 200
    forward(gh)
    card = gh.get(ADMIN, f"/cards/{key}").json()
    assert card["stage"] == "quality_gate" and "approve_plan" not in card["allowed_actions"]
    assert card["prs"][0]["head_ref"].startswith(f"feat/{key}/")


def test_the_platform_refuses_pushes_it_did_not_authorize():
    good = [{"path": "src/a.py", "status": "added", "mode": "100644", "content_b64": "eA=="}]
    assert push_refusal("kubbi/SEC-7", "main", good) is None
    assert push_refusal("main", "main", good) == "branch_not_allowed"
    assert push_refusal("feat/SEC-7", "main", good) == "branch_not_allowed"
    assert push_refusal("kubbi/../main", "main", good) == "branch_not_allowed"
    for bad, reason in (
        ({"path": "../x", "status": "added", "mode": "100644", "content_b64": "eA=="}, "invalid_path"),
        ({"path": ".git/config", "status": "added", "mode": "100644", "content_b64": "eA=="}, "invalid_path"),
        (
            {"path": ".github/workflows/x.yml", "status": "added", "mode": "100644", "content_b64": "eA=="},
            "workflow_files_refused",
        ),
        ({"path": "a", "status": "added", "mode": "120000", "content_b64": "eA=="}, "invalid_changes"),
        ({"path": "a", "status": "added", "mode": "100644", "content_b64": "not base64!"}, "invalid_changes"),
    ):
        assert push_refusal("kubbi/SEC-7", "main", [bad]) == reason
    assert push_refusal("kubbi/SEC-7", "main", good * 2) == "invalid_path"  # the same path twice


def test_branch_checks_and_context_rules():
    assert coding.branch_for("SEC-7") == "kubbi/SEC-7"
    assert coding.branch_for("a b/../c") == "kubbi/a-b-..-c"
    assert coding.plan_version('{"plan_version": 3}') == 3 and coding.plan_version("x") is None
    assert coding.plan_version('{"plan_version": true}') is None
    env = {
        "checks": [],
        "hints": [
            {"name": "test", "run": "npm test", "source": "package.json scripts"},
            {"name": "npm", "run": "npm run e2e", "source": ".github/workflows/ci.yml"},
        ],
    }
    assert [c["run"] for c in coding.checks_to_run(env)] == ["npm test"]
    assert [
        c["run"] for c in coding.checks_to_run({**env, "checks": [{"name": "unit", "run": "make unit"}]})
    ] == ["make unit"]
    messages = [{"role": "tool", "content": "x" * 1000} for _ in range(coding.KEEP_RESULTS + 2)]
    coding.compact(messages)
    assert len(messages[0]["content"]) < 500 and len(messages[-1]["content"]) == 1000


def test_merged_ai_branches_are_deleted_and_unmerged_ones_wait(gh):
    from kubbiai.platform.demo_github import INSTALLATION_ID
    from tests.test_platform_github import fire

    connect(gh, ADMIN, 1001)
    key = harness_card(gh)
    merged, unmerged = f"kubbi/{key}", f"kubbi/{key}-retry"
    for branch in (merged, unmerged):
        gh.fake.refs["kubbiai"][branch] = gh.fake.refs["kubbiai"]["main"]
        gh.client.portal.call(
            gh.platform.github.github.draft_pull_request,
            INSTALLATION_ID,
            f"{ORG}/kubbiai",
            branch,
            "main",
            f"feat({key}): x",
            "body",
        )
        forward(gh)
    numbers = {p["head"]: n for n, p in gh.fake.pulls["kubbiai"].items()}
    fire(gh, gh.fake.merge("kubbiai", numbers[merged]))
    closed = gh.fake.pulls["kubbiai"][numbers[unmerged]]
    closed.update(state="closed", merged=False)
    fire(
        gh,
        (
            "pull_request",
            gh.fake.envelope(
                "kubbiai", {"action": "closed", "pull_request": gh.fake.pr_json("kubbiai", closed)}
            ),
        ),
    )
    swept = gh.client.portal.call(gh.platform.github.sweep_branches)
    assert swept == 1 and merged not in gh.fake.refs["kubbiai"]
    assert unmerged in gh.fake.refs["kubbiai"]  # unmerged: kept for its grace period
    assert gh.client.portal.call(gh.platform.github.sweep_branches) == 0


def test_the_environments_view_shows_what_detection_finds(gh):
    from tests.platform_fixtures import THIRD

    connect(gh, ADMIN, 1001)
    for path, text in (
        (".nvmrc", "20.11.0\n"),
        ("package.json", '{"scripts": {"test": "vitest run"}}'),
        ("package-lock.json", "{}"),
    ):
        gh.fake.commit("kubbiai", path, text)
    page = gh.get(ADMIN, "/repos?q=/KUBBIAI&limit=1").json()
    assert page["total"] == 1 and page["data"][0]["full_name"] == f"{ORG}/kubbiai"
    assert gh.get(ADMIN, "/repos?limit=500").status_code == 422
    found = gh.get(ADMIN, f"/workspaces/environment?repo={ORG}/kubbiai")
    assert found.status_code == 200, found.text
    view = found.json()
    assert view["sha"] == gh.fake.refs["kubbiai"]["main"] and view["last_workspace"] is None
    env = view["environment"]
    assert env["tools"]["node"] == {"version": "20.11.0", "source": ".nvmrc"}
    assert env["installs"][0]["run"] == "npm ci"
    assert {"name": "test", "run": "npm test", "source": "package.json scripts"} in env["hints"]
    # Detection runs once per commit.
    gh.get(ADMIN, f"/workspaces/environment?repo={ORG}/kubbiai")
    assert list(gh.platform.workspace_code.detected) == [(f"{ORG}/kubbiai", view["sha"])]
    # Someone outside the repository's teams does not learn it exists.
    assert gh.get(THIRD, f"/workspaces/environment?repo={ORG}/kubbiai").status_code == 404
    assert gh.get(ADMIN, "/workspaces/environment?repo=nope").status_code == 404


def test_an_app_installed_on_a_personal_account_syncs_and_gets_tokens(tmp_path):
    """GitHub refuses a token asking for permissions the installation lacks (a personal account
    never has organization ones such as members), and a personal account has no teams to list."""
    import asyncio
    import json as jsonlib
    from types import SimpleNamespace

    import httpx
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from kubbiai.platform.integrations.adapters.github_client import GitHubClient
    from kubbiai.platform.integrations.domain.github import granted_permissions

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "app.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    (tmp_path / "hook").write_text("local")
    asked, paths = [], []

    def github(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/app/installations/7":
            granted = {"contents": "write", "metadata": "read", "pull_requests": "write", "checks": "read"}
            return httpx.Response(
                200, json={"id": 7, "account": {"login": "luan", "type": "User"}, "permissions": granted}
            )
        if request.url.path == "/app/installations/7/access_tokens":
            asked.append(jsonlib.loads(request.content)["permissions"])
            return httpx.Response(201, json={"token": "ghs_test", "expires_at": "2099-01-01T00:00:00Z"})
        if request.url.path == "/installation/repositories":
            return httpx.Response(200, json={"repositories": [{"full_name": "luan/juice-shop"}]})
        return httpx.Response(404, json={"message": "Not Found"})

    config = SimpleNamespace(
        platform_github_app_id=1,
        platform_github_app_slug="kubbiai-test",
        platform_github_private_key_file=pem,
        platform_github_client_id="",
        platform_github_client_secret_file=None,
        platform_github_webhook_secret_file=tmp_path / "hook",
        platform_github_api_url="https://api.github.test",
        platform_github_web_url="https://github.test",
    )
    client = GitHubClient(config, transport=httpx.MockTransport(github))
    repos, teams = asyncio.run(client.snapshot(7, "luan", "User"))
    assert [r["full_name"] for r in repos] == ["luan/juice-shop"] and teams == []
    assert not any(p.startswith("/orgs/") for p in paths)
    assert asked == [{"metadata": "read", "contents": "write", "pull_requests": "write", "checks": "read"}]
    # Within what was granted; write lowers to read; unknown grants keep what is wanted.
    assert granted_permissions({"contents": "write", "members": "read"}, {"contents": "read"}) == {
        "contents": "read"
    }
    assert granted_permissions({"contents": "write"}, None) == {"contents": "write"}
