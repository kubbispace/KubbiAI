"""docs/task-workspaces.md §6.1 over HTTP: the network allowlist of task workspaces. Layers
(organization → team → repository), who may change each, the guards, the effective list with the
registries preset, access requests and their approval, and the egress proxy's side."""

import time

import pytest
from fastapi.testclient import TestClient

from kubbiai.platform.operations.domain import egress as rules
from tests.platform_fixtures import ADMIN, ORIGIN, OTHER, THIRD, build_env, organization

N = "/network"
RUNNER = "/kubbi/platform/code-runners/egress"
REPO = "acme/api"


@pytest.fixture
def env(environment):
    env = build_env(environment)
    with TestClient(env.app, base_url=ORIGIN, follow_redirects=False) as client:
        env.client = client
        env.org = organization(env)
        yield env


def rule(env, who, **values):
    body = {
        "scope": "repository",
        "team_id": env.org["devsec"]["id"],
        "repo": REPO,
        "host": "downloads.example.com",
        "reason": "SDK",
    }
    return env.post(who, N + "/rules", {**body, **values})


def runner_token(env):
    created = env.post(ADMIN, "/code/runners", {"kind": "cluster", "name": "pool"})
    assert created.status_code == 201, created.text
    return created.json()["token"]


def titles(env, who):
    return [n["title"] for n in env.get(who, "/notifications").json()["data"]]


def test_layers_and_who_may_change_them(env):
    devsec, secops = env.org["devsec"]["id"], env.org["secops"]["id"]
    policy = env.get(OTHER, N + "/policy").json()
    assert policy["agent"] == "admin" and policy["preset"] is True and policy["team_rules"] == "yes"
    assert (
        env.client.put(
            "/kubbi/platform/api" + N + "/policy", json={"agent": "teams"}, headers=env.headers(THIRD)
        ).status_code
        == 403
    )

    # The tech lead manages the team's and its repositories' rules; a developer cannot.
    added = rule(env, THIRD, duration="days", days=7)
    assert added.status_code == 201, added.text
    created = added.json()["rule"]
    assert created["scope"] == "repository" and created["methods"] == "read" and created["phase"] == "prepare"
    assert created["expires_at"] is not None
    assert rule(env, OTHER, team_id=secops).status_code == 403
    assert rule(env, THIRD, scope="organization").status_code == 403
    assert (
        env.post(
            ADMIN,
            N + "/rules",
            {"scope": "organization", "host": "registry.acme.example", "reason": "mirror"},
        ).status_code
        == 201
    )
    team_rule = rule(env, THIRD, scope="team", host="api.vendor.example").json()["rule"]
    # Another team's rule never shows in this team's list.
    assert (
        env.post(
            ADMIN,
            N + "/rules",
            {"scope": "team", "team_id": secops, "host": "intel.example.com", "reason": "x"},
        ).status_code
        == 201
    )

    effective = env.get(THIRD, N + "/effective", params={"team_id": devsec, "repo": REPO}).json()["data"]
    hosts = {r["host"]: r["scope"] for r in effective}
    assert hosts["registry.npmjs.org"] == "preset" and hosts["proxy.golang.org"] == "preset"
    assert hosts["registry.acme.example"] == "organization" and hosts["api.vendor.example"] == "team"
    assert hosts["downloads.example.com"] == "repository" and "intel.example.com" not in hosts
    # A rule set above cannot be removed below.
    org_rule = next(r for r in env.get(ADMIN, N + "/rules").json()["data"] if r["scope"] == "organization")
    assert env.delete(THIRD, N + f"/rules/{org_rule['id']}").status_code == 403
    assert env.delete(THIRD, N + f"/rules/{team_rule['id']}").status_code == 204
    # Expired rules stop counting.
    env.platform.egress.clock = lambda: time.time() + 8 * 86400
    later = {
        r["host"]
        for r in env.get(THIRD, N + "/effective", params={"team_id": devsec, "repo": REPO}).json()["data"]
    }
    assert "downloads.example.com" not in later and "registry.acme.example" in later


def test_guards_on_what_a_team_may_open(env):
    for host, extra, code in (
        ("*.amazonaws.com", {}, "shared_host_needs_prefix"),
        ("bucket.s3.amazonaws.com", {}, "shared_host_needs_prefix"),
        ("pastebin.com", {}, "host_denied"),
        ("10.0.0.8", {}, "ip_not_allowed"),
        ("metadata.google.internal", {}, "private_host_not_allowed"),
        ("com", {}, "invalid_host"),
    ):
        refused = rule(env, THIRD, host=host, **extra)
        assert refused.status_code == 422 and refused.json()["detail"] == code, (host, refused.text)
    # With a URL prefix a shared host is fine; an admin may open more.
    assert rule(env, THIRD, host="my-bucket.s3.amazonaws.com", path_prefix="/releases/").status_code == 201
    assert (
        env.post(
            ADMIN, N + "/rules", {"scope": "organization", "host": "*.amazonaws.com", "reason": "AWS SDK"}
        ).status_code
        == 201
    )
    assert rule(env, THIRD, reason="").status_code == 422


def test_agent_phase_and_approval_requests(env):
    devsec = env.org["devsec"]["id"]
    # By default only admins open the agent phase: the tech lead's rule becomes a request.
    asked = rule(env, THIRD, host="api.github.com", phase="agent", methods="read").json()
    assert (
        asked["rule"] is None
        and asked["request"]["status"] == "pending"
        and asked["request"]["approver"] == "tech_lead"
    )
    request_id = asked["request"]["id"]
    assert env.post(THIRD, N + f"/requests/{request_id}/decision", {"approve": True}).status_code == 403
    approved = env.post(
        ADMIN,
        N + f"/requests/{request_id}/decision",
        {"approve": True, "duration": "run", "note": "this run only"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved" and approved.json()["rule_id"]
    assert "Network access approved: api.github.com" in titles(env, THIRD)
    assert env.post(ADMIN, N + f"/requests/{request_id}/decision", {"approve": False}).status_code == 409
    effective = env.get(THIRD, N + "/effective", params={"team_id": devsec, "repo": REPO}).json()["data"]
    granted = next(r for r in effective if r["host"] == "api.github.com")
    assert granted["phase"] == "agent" and granted["expires_at"] is not None

    # With "approval", team rules wait for an admin; a developer may ask and cancel.
    put = env.client.put(
        "/kubbi/platform/api" + N + "/policy", json={"team_rules": "approval"}, headers=env.headers(ADMIN)
    )
    assert put.status_code == 200 and put.json()["team_rules"] == "approval"
    waiting = rule(env, THIRD, host="cdn.vendor.example").json()
    assert waiting["rule"] is None and waiting["request"]["status"] == "pending"
    mine = env.post(
        OTHER,
        N + "/requests",
        {
            "scope": "team",
            "team_id": env.org["secops"]["id"],
            "host": "feeds.example.org",
            "reason": "threat feed",
        },
    )
    assert mine.status_code == 201, mine.text
    assert "Network access requested: feeds.example.org" in titles(env, ADMIN)
    assert [r["host"] for r in env.get(OTHER, N + "/requests").json()["data"]] == ["feeds.example.org"]
    cancelled = env.post(OTHER, N + f"/requests/{mine.json()['id']}/decision", {"approve": False})
    assert cancelled.json()["status"] == "cancelled"
    # Turning the agent phase off removes agent rules from every list.
    env.client.put("/kubbi/platform/api" + N + "/policy", json={"agent": "off"}, headers=env.headers(ADMIN))
    effective = env.get(THIRD, N + "/effective", params={"team_id": devsec, "repo": REPO}).json()["data"]
    assert "api.github.com" not in {r["host"] for r in effective}


def test_the_egress_proxy_side(env):
    devsec = env.org["devsec"]["id"]
    token = runner_token(env)
    auth = {"Authorization": "Bearer " + token}
    rule(env, THIRD)
    assert env.client.get(RUNNER + "/rules", params={"team_id": devsec, "repo": REPO}).status_code == 401
    compiled = env.client.get(
        RUNNER + "/rules", params={"team_id": devsec, "repo": REPO}, headers=auth
    ).json()
    assert {
        "host": "downloads.example.com",
        "subdomains": False,
        "path_prefix": None,
        "methods": "read",
        "phase": "prepare",
    } in compiled["rules"]
    assert "webhook.site" in compiled["deny"] and "reason" not in compiled["rules"][0]
    # The proxy reports what it refused; the same host aggregates, IPs are dropped.
    report = {
        "team_id": devsec,
        "repo": REPO,
        "items": [
            {
                "host": "nexus.acme.example",
                "method": "GET",
                "path": "/repository/npm/left-pad",
                "phase": "prepare",
                "step": "npm ci",
            },
            {"host": "10.1.2.3", "method": "CONNECT", "phase": "agent"},
        ],
    }
    for _ in range(2):
        assert env.client.post(RUNNER + "/blocked", json=report, headers=auth).json() == {"recorded": 1}
    observed = env.get(OTHER, N + "/observed", params={"team_id": devsec, "repo": REPO})
    assert observed.status_code == 403  # not a member of DevSec
    seen = env.get(THIRD, N + "/observed", params={"team_id": devsec, "repo": REPO}).json()
    assert seen["total"] == 1 and seen["data"][0]["count"] == 2 and seen["data"][0]["step"] == "npm ci"
    assert seen["data"][0]["suggestion"] == {
        "host": "nexus.acme.example",
        "subdomains": False,
        "path_prefix": None,
        "methods": "read",
    }
    # Granting it clears it from the observed list.
    asked = env.post(
        THIRD,
        N + "/requests",
        {
            "scope": "repository",
            "team_id": devsec,
            "repo": REPO,
            "host": "nexus.acme.example",
            "reason": "npm mirror",
        },
    )
    env.post(THIRD, N + f"/requests/{asked.json()['id']}/decision", {"approve": True})
    assert env.get(THIRD, N + "/observed", params={"team_id": devsec, "repo": REPO}).json()["total"] == 0


def test_decisions_on_requests_and_the_proxy_rule():
    policy = {**rules.DEFAULT_POLICY, "deny": ["evil.example"]}
    allowed = rules.effective(policy, [], 0)
    assert rules.decide(
        policy, allowed, host="registry.npmjs.org", method="GET", path="/react", phase="prepare"
    )
    # The preset is read-only, prepare-only.
    assert (
        rules.decide(policy, allowed, host="registry.npmjs.org", method="PUT", path="/x", phase="prepare")
        is None
    )
    assert (
        rules.decide(policy, allowed, host="registry.npmjs.org", method="GET", path="/x", phase="agent")
        is None
    )
    assert (
        rules.decide(policy, allowed, host="nodejs.org", method="GET", path="/download/x", phase="prepare")
        is None
    )
    wide = [
        {"host": "example.com", "subdomains": True, "path_prefix": None, "methods": "all", "phase": "both"}
    ]
    assert rules.decide(policy, wide, host="a.example.com", method="POST", path="/", phase="agent")
    assert (
        rules.decide(
            policy,
            wide
            + [
                {
                    "host": "evil.example",
                    "subdomains": False,
                    "path_prefix": None,
                    "methods": "all",
                    "phase": "both",
                }
            ],
            host="evil.example",
            method="GET",
            path="/",
            phase="agent",
        )
        is None
    )
    assert (
        rules.narrowest("bucket.s3.amazonaws.com", "/releases/v1/x.tgz", "GET")["path_prefix"] == "/releases/"
    )
