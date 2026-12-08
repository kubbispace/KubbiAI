"""docs/task-workspaces.md over HTTP: the platform side of a task workspace, with the test acting as
the cluster runner. Claim (clone token minted then, never stored), the prepare script, the egress
proxy's session per phase, tool calls relayed and answered, closing, and the sweep."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from kubbiai.platform.operations.adapters import workspace_routes
from kubbiai.platform.operations.domain import workspaces as rules
from kubbiai.platform.shared.domain.errors import Conflict, Invalid
from tests.platform_fixtures import ADMIN, ORIGIN, OTHER, build_env, organization

W = "/kubbi/platform/code-runners/workspaces"
SESSION = "/kubbi/platform/code-runners/egress/session"
ENV = {
    "tools": {
        "node": {"version": "20.11.1", "source": ".nvmrc"},
        "uv": {"version": "latest", "source": "uv.lock"},
    },
    "installs": [{"dir": ".", "run": "npm ci", "source": "package-lock.json"}],
    "setup": "make deps",
    "submodules": True,
}


@pytest.fixture
def env(environment, monkeypatch):
    # An empty claim answers after a second instead of the runners' 20 s long poll.
    monkeypatch.setattr(workspace_routes, "CLAIM_SECONDS", 1.0)
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.org = organization(env)
        env.clone_tokens = []

        async def clone_token(repo):
            env.clone_tokens.append(repo)
            return "ghs_short_lived_read_only"

        env.platform.workspaces.clone_token = clone_token
        yield env


def runner(env, kind="cluster", name="pool"):
    created = env.post(ADMIN if kind == "cluster" else OTHER, "/code/runners", {"kind": kind, "name": name})
    assert created.status_code == 201, created.text
    return {"Authorization": "Bearer " + created.json()["token"]}


def open_workspace(env, kind="code"):
    return env.platform.workspaces.open(
        OTHER, kind=kind, repo="acme/api", ref="main", env=ENV, team_id=env.org["devsec"]["id"], card_id=None
    )


def claim(env, auth):
    return env.client.post(W + "/claim", json={"isolation": "kubernetes", "instance": "pod-a"}, headers=auth)


def test_a_runner_prepares_and_serves_a_workspace(env):
    pool = runner(env)
    workspace = open_workspace(env)
    assert workspace["state"] == "requested" and workspace["phase"] == "prepare"
    # Only the cluster pool claims workspaces, and only with Kubernetes isolation.
    assert claim(env, runner(env, kind="pessoal", name="notebook")).status_code == 403
    taken = claim(env, pool)
    assert taken.status_code == 200, taken.text
    job = taken.json()
    assert job["id"] == workspace["id"] and job["clone_token"] == "ghs_short_lived_read_only"
    assert env.clone_tokens == ["acme/api"] and job["submodules"] is True
    assert job["clone_url"] == "https://github.com/acme/api.git"
    # The prepare script: CA bundle, the toolchain through mise, installs, the repository's setup.
    script = job["prepare"]
    assert 'node = "20.11.1"' in script and "mise install --yes" in script
    assert "(cd /workspace/. && npm ci)" in script and "(cd /workspace && make deps)" in script
    assert "ghs_" not in script
    secret = job["proxy"].split(":")[2].split("@")[0]
    assert job["proxy"].startswith(f"http://ws{workspace['id']}:")
    # Nothing else is waiting.
    assert claim(env, pool).status_code == 204

    # The egress proxy asks for the session: prepare phase until the runner says it is ready.
    proxy = env.client.post(
        SESSION, json={"workspace": f"ws{workspace['id']}", "secret": secret}, headers=pool
    )
    assert proxy.status_code == 200, proxy.text
    assert proxy.json()["phase"] == "prepare" and proxy.json()["repo"] == "acme/api"
    assert any(r["host"] == "registry.npmjs.org" for r in proxy.json()["rules"])
    wrong = env.client.post(
        SESSION, json={"workspace": f"ws{workspace['id']}", "secret": "nope"}, headers=pool
    )
    assert wrong.status_code == 401
    ready = env.client.post(
        W + f"/{workspace['id']}/state",
        json={"state": "ready", "pod": "ws-1", "head_sha": "a" * 40},
        headers=pool,
    )
    assert (
        ready.status_code == 200 and ready.json()["state"] == "ready" and ready.json()["head_sha"] == "a" * 40
    )
    proxy = env.client.post(
        SESSION, json={"workspace": f"ws{workspace['id']}", "secret": secret}, headers=pool
    )
    assert proxy.json()["phase"] == "agent"

    # A tool call from the agent, relayed and answered by the runner.
    results = []

    def agent():
        results.append(
            env.client.portal.call(
                env.platform.workspaces.call, workspace["id"], "read", {"path": "README.md"}
            )
        )

    thread = threading.Thread(target=agent)
    thread.start()
    relayed = None
    for _ in range(50):
        answer = env.client.post(W + f"/{workspace['id']}/calls/next", headers=pool)
        if answer.status_code == 200:
            relayed = answer.json()
            break
    assert relayed["tool"] == "read" and relayed["args"] == {"path": "README.md"}
    stored = env.client.post(
        W + f"/{workspace['id']}/calls/{relayed['call_id']}",
        json={"result": {"content": "# api\n"}},
        headers=pool,
    )
    assert stored.status_code == 200
    thread.join(10)
    assert results == [{"ok": True, "content": "# api\n"}]

    # Another runner cannot act on it.
    stranger = runner(env, name="other-pool")
    assert env.client.post(W + f"/{workspace['id']}/calls/next", headers=stranger).status_code == 403

    # Closing: the runner hears it, deletes the pod and confirms; the proxy session ends.
    env.platform.workspaces.close(workspace["id"])
    assert env.client.post(W + f"/{workspace['id']}/calls/next", headers=pool).json() == {"close": True}
    closed = env.client.post(W + f"/{workspace['id']}/state", json={"state": "closed"}, headers=pool)
    assert closed.json()["state"] == "closed"
    proxy = env.client.post(
        SESSION, json={"workspace": f"ws{workspace['id']}", "secret": secret}, headers=pool
    )
    assert proxy.status_code == 401
    assert env.client.get(W + "/owned", headers=pool).json() == {"data": []}


def test_plan_workspaces_only_read_and_the_sweep(env):
    service = env.platform.workspaces
    plan = open_workspace(env, kind="plan")
    pool = runner(env)
    job = claim(env, pool).json()
    assert "mise install" not in job["prepare"]
    env.client.post(W + f"/{plan['id']}/state", json={"state": "ready"}, headers=pool)
    with pytest.raises(Invalid) as refused:
        env.client.portal.call(service.call, plan["id"], "exec", {"command": "id"})
    assert refused.value.code == "tool_not_allowed"
    # A workspace no runner takes fails for lack of capacity; one past its deadline closes.
    waiting = open_workspace(env)
    service.clock = lambda: time.time() + rules.QUEUE_SECONDS + 1
    assert service.sweep() >= 1
    assert (
        service.workspace(waiting["id"])["state"] == "failed"
        and service.workspace(waiting["id"])["error"] == "no_capacity"
    )
    service.clock = lambda: time.time() + rules.DEADLINE_SECONDS + 1
    service.sweep()
    assert service.workspace(plan["id"])["state"] == "closing"
    with pytest.raises(Conflict):
        env.client.portal.call(service.ready, plan["id"], 1)
    # A failed prepare ends it with the runner's reason.
    broken = open_workspace(env)
    service.clock = time.time
    claim(env, pool)
    failed = env.client.post(
        W + f"/{broken['id']}/state", json={"state": "failed", "error": "npm ci exited 1"}, headers=pool
    )
    assert failed.json()["state"] == "failed" and failed.json()["error"] == "npm ci exited 1"


def test_open_refuses_what_could_leave_the_checkout(env):
    service = env.platform.workspaces
    with pytest.raises(Invalid):
        service.open(OTHER, kind="code", repo="acme/api", ref="--upload-pack=x", env={})
    with pytest.raises(Invalid):
        service.open(
            OTHER,
            kind="code",
            repo="acme/api",
            ref="main",
            env={"installs": [{"dir": "../etc", "run": "id"}]},
        )
    with pytest.raises(Invalid):
        service.open(OTHER, kind="shell", repo="acme/api", ref="main", env={})


class Fallback:
    def __init__(self):
        self.opened = []

    async def default_ref(self, repo):
        return "main"

    async def open(self, repo, *, ref=None):
        self.opened.append((repo, ref))
        return "api-session"


def test_a_runner_busy_serving_its_workspace_still_serves(env):
    """A runner whose slots are all busy claims nothing new for a while; its polls for the tool
    calls of the workspaces it serves keep it counted, or a plan finishing then would skip the code
    turn (the flow without a code agent)."""
    service, pool = env.platform.workspaces, runner(env)
    open_workspace(env)
    job = claim(env, pool).json()
    env.client.post(W + f"/{job['id']}/state", json={"state": "ready", "head_sha": "c" * 40}, headers=pool)
    later = time.time() + rules.SERVING_SECONDS + 5
    service.clock = lambda: later
    try:
        assert not service.available()
        assert env.client.post(W + f"/{job['id']}/calls/next", headers=pool).status_code == 204
        assert service.available()
    finally:
        service.clock = time.time


def test_turns_use_a_workspace_only_when_a_runner_serves_them(env):
    from kubbiai.platform.operations.application.workspace_code import WorkspaceCode, WorkspaceSession
    from kubbiai.platform.shared.domain.errors import Conflict as Busy

    service, fallback = env.platform.workspaces, Fallback()
    code = WorkspaceCode(service, fallback=fallback)
    portal = env.client.portal
    # No runner has claimed workspaces: reads go through the API; writes need a workspace.
    assert portal.call(lambda: code.open(OTHER, "acme/api", write=False)) == "api-session"
    with pytest.raises(Busy) as refused:
        portal.call(lambda: code.open(OTHER, "acme/api", write=True))
    assert refused.value.code == "no_workspace_runner"
    pool = runner(env)
    assert claim(env, pool).status_code == 204  # the claim marks the pool as serving workspaces
    assert service.available()

    opened = []

    def turn():
        opened.append(portal.call(lambda: code.open(OTHER, "acme/api", write=False, card_id=None)))

    thread = threading.Thread(target=turn)
    thread.start()
    job = None
    for _ in range(50):
        taken = claim(env, pool)
        if taken.status_code == 200:
            job = taken.json()
            break
    assert job["kind"] == "plan" and job["ref"] == "main"
    env.client.post(W + f"/{job['id']}/state", json={"state": "ready", "head_sha": "c" * 40}, headers=pool)
    thread.join(10)
    session = opened[0]
    assert isinstance(session, WorkspaceSession) and session.head == "c" * 40 and session.write is False
    portal.call(session.close)
    assert service.workspace(job["id"])["state"] == "closing"
    # A plan workspace that fails to prepare still lets the turn read, through the API.
    thread = threading.Thread(target=turn)
    thread.start()
    for _ in range(50):
        taken = claim(env, pool)
        if taken.status_code == 200:
            job = taken.json()
            break
    env.client.post(
        W + f"/{job['id']}/state", json={"state": "failed", "error": "clone failed"}, headers=pool
    )
    thread.join(10)
    assert opened[1] == "api-session" and fallback.opened[-1] == ("acme/api", None)


def test_java_trusts_the_egress_proxy_through_its_own_truststore():
    java = {
        "tools": {"java": {"version": "21", "source": ".java-version"}},
        "installs": [{"dir": ".", "run": "./mvnw -B -q dependency:go-offline"}],
    }
    script = rules.prepare_script(java, kind="code")
    store = script.index("keytool -importcert")
    assert script.index("mise install --yes") < store < script.index("./mvnw -B -q dependency:go-offline")
    assert f'export JAVA_TOOL_OPTIONS="{rules.JAVA_OPTIONS}"' in script
    assert rules.java_truststore(java) and not rules.java_truststore({"tools": {"node": {"version": "24"}}})
    assert "keytool" not in rules.prepare_script({"tools": {"node": {"version": "24"}}}, kind="code")
