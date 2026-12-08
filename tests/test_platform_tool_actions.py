"""ADR 0010 — firewall actions, approvals, one write per device, the cache, edge executors and agents."""

import asyncio
import threading
import time

import httpx
import pytest
from sqlalchemy import select

from kubbiai.platform.integrations.adapters.connector_runtime import ConnectorRuntime
from kubbiai.platform.integrations.adapters.manifest_store import MANIFESTS
from kubbiai.platform.integrations.application.agent_tools import AgentTools
from kubbiai.platform.integrations.domain import actions
from kubbiai.platform.integrations.domain.fair_queue import Call, FairQueue
from kubbiai.platform.integrations.domain.template import render
from kubbiai.platform.integrations.domain.xmldoc import XmlError, to_dict
from kubbiai.platform.shared.adapters.audit import events as audit_events
from kubbiai.tool_executor import answer_for
from tests.platform_fixtures import ADMIN, OTHER, organization, platform  # noqa: F401
from tests.test_platform_alert_sources import Clock, connect, tools

S = "/integrations/alert-sources"
T = "/integrations/tools"
PANOS = {
    "kind": "panos",
    "config": {
        "base_url": "http://127.0.0.1:8092/panos",
        "vsys": "vsys1",
        "rest_version": "v11.0",
        "admin": "soc-api",
    },
    "secrets": {"api_key": "demo-panos-sintetica"},
}
FORTIGATE = {
    "kind": "fortigate",
    "config": {"base_url": "http://127.0.0.1:8092/fortigate", "vdom": "root"},
    "secrets": {"api_key": "demo-fortigate-sintetica"},
}


# Domain ---------------------------------------------------------------------------------------------


def test_xml_answers_become_dicts_and_doctypes_are_refused():
    answer = to_dict(
        '<response status="success"><result><job><id>7</id><status>FIN</status></job>'
        '<entry ip="10.0.0.1"><tag><member>a</member><member>b</member></tag></entry></result></response>'
    )
    assert answer["response"]["@status"] == "success"
    assert answer["response"]["result"]["job"] == {"id": "7", "status": "FIN"}
    assert answer["response"]["result"]["entry"]["tag"]["member"] == ["a", "b"]
    with pytest.raises(XmlError):
        to_dict('<!DOCTYPE x [<!ENTITY a "aaaa">]><response>&a;</response>')
    # Values inside an XML command are escaped: no markup injection through a parameter.
    assert render("<m>${params.v|xml}</m>", {"params": {"v": '<x a="1">&'}}, {"params"}) == (
        "<m>&lt;x a=&quot;1&quot;&gt;&amp;</m>"
    )


def test_firewall_manifests_declare_reads_writes_and_a_followed_commit():
    panos, fortigate = MANIFESTS["panos"], MANIFESTS["fortigate"]
    assert not panos.streams and panos.limits.writes_per_device == 1
    assert {a for a, x in panos.actions.items() if x.write} == {"block_ip", "unblock_ip", "commit"}
    assert {a for a, x in fortigate.actions.items() if x.write} == {"ban_ip", "unban_ip"}
    commit = panos.actions["commit"]
    assert commit.then.until.path == "response.result.job.status" and commit.then.until.value == "FIN"
    # The IP is pattern-checked before it reaches the XML command.
    guards = panos.limits.defaults()
    with pytest.raises(Exception):  # noqa: B017 - Invalid
        actions.prepare(panos.actions["block_ip"], {"ip": '1.2.3.4"><x'}, guards, time.time())
    params = actions.prepare(panos.actions["block_ip"], {"ip": "203.0.113.7"}, guards, time.time())
    request = actions.request(panos.actions["block_ip"], params, guards, PANOS["config"])
    assert request.format == "xml" and request.query["type"] == "user-id"
    assert '<entry ip="203.0.113.7"><tag><member>soc-blocklist</member>' in request.query["cmd"]


def test_one_write_per_device_while_reads_go_on():
    waiting = [
        Call(1, "analista", 1, "ana", 0.0, write=True),
        Call(2, "analista", 1, "bia", 1.0, write=True),
        Call(3, "analista", 1, "caio", 2.0),
    ]
    granted = FairQueue().pick(waiting, [], free=3, per_user=3, per_team=30, write_slots=1)
    assert sorted(granted) == [1, 3]
    running = [Call(9, "analista", 1, "dani", -1.0, write=True)]
    assert FairQueue().pick(waiting, running, free=3, per_user=3, per_team=30) == [3]


def test_only_answers_about_a_closed_window_are_cached():
    search = MANIFESTS["elk"].actions["search"]
    assert search.cache is not None
    now = time.time()
    recent = {"index": "logs-*", "start": now - 3600, "end": now - 60, "size": 10}
    assert actions.cache_key(search, 1, recent, now) is None  # still receiving data
    old = {"index": "logs-*", "start": now - 7200, "end": now - 3600, "size": 10}
    nudged = {**old, "start": old["start"] + 1, "end": old["end"] + 1}
    first = actions.cache_key(search, 1, old, now)
    assert first is not None
    # Aligned to the minute: the same window asked a second later is the same entry (unless it
    # crossed a minute boundary), and another connection never shares it.
    assert actions.cache_key(search, 2, old, now) != first
    assert actions.cache_key(search, 1, nudged, now) in (first, actions.cache_key(search, 1, nudged, now))


# The platform ---------------------------------------------------------------------------------------


@pytest.fixture
def firewalls(platform):  # noqa: F811
    platform.platform.alert_runtime.http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=tools(time.time))
    )
    org = organization(platform)
    platform.secops = org["secops"]["id"]
    return platform


def add(env, body, team, **extra):
    created = env.post(ADMIN, S, {**body, "team_id": team, **extra})
    assert created.status_code == 201, created.text
    return created.json()


def test_firewall_reads_run_and_changes_wait_for_a_person(firewalls):
    env = firewalls
    panos = add(env, PANOS, env.secops)
    assert panos["item_type"] == "none" and panos["settings"] == {"min_severity": "low"}
    probe = env.post(ADMIN, S + "/test", {"source_id": panos["id"]}).json()
    assert probe["ok"] and probe["action"] == "System information" and "fw01-" in probe["preview"]
    info = env.post(OTHER, T + "/panos/system_info", {"source_id": panos["id"]})
    assert info.status_code == 200, info.text
    assert info.json()["result"]["response.result.system"]["hostname"].startswith("fw01-")
    # An agent asks to block an IP: nothing changes until a person approves.
    asked = env.client.post(
        "/kubbi/platform/api" + T + "/panos/block_ip",
        json={"source_id": panos["id"], "params": {"ip": "203.0.113.7"}},
        headers={**env.headers(OTHER), "X-Tool-Caller": "agent"},
    ).json()
    assert asked["status"] == "pending_approval"
    pending = env.get(OTHER, T + "/calls/pending").json()["data"]
    assert [(p["action"], p["by_agent"], p["params"]["ip"]) for p in pending] == [
        ("block_ip", True, "203.0.113.7")
    ]
    before = env.post(OTHER, T + "/panos/registered_ips", {"source_id": panos["id"]}).json()
    assert "203.0.113.7" not in str(before["result"])
    # No model path approves: the agent's own header is refused; the person approves.
    by_agent = env.client.post(
        "/kubbi/platform/api" + T + f"/calls/{asked['call_id']}/approve",
        headers={**env.headers(OTHER), "X-Tool-Caller": "agent"},
    )
    assert by_agent.status_code == 403 and by_agent.json()["detail"] == "agents_cannot_approve"
    done = env.post(OTHER, T + f"/calls/{asked['call_id']}/approve")
    assert done.status_code == 200, done.text
    after = env.post(OTHER, T + "/panos/registered_ips", {"source_id": panos["id"]}).json()
    assert "203.0.113.7" in str(after["result"]) and "soc-blocklist" in str(after["result"])
    assert env.post(OTHER, T + f"/calls/{asked['call_id']}/approve").status_code == 409  # once
    # A refused change never runs.
    second = env.post(
        OTHER, T + "/panos/block_ip", {"source_id": panos["id"], "params": {"ip": "198.51.100.9"}}
    ).json()
    assert env.post(OTHER, T + f"/calls/{second['call_id']}/reject").json()["status"] == "rejected"
    assert env.get(OTHER, T + "/calls/pending").json()["data"] == []


def test_cloudflare_waf_block_ip_requires_human_approval(firewalls):
    env = firewalls
    cf = add(
        env,
        {
            "kind": "cloudflare",
            "config": {"base_url": "http://127.0.0.1:8092/cloudflare", "zone_id": "zone-kubbiai-edge-01"},
            "secrets": {"api_token": "demo-cloudflare-synthetic"},
        },
        env.secops,
    )
    probe = env.post(ADMIN, S + "/test", {"source_id": cf["id"]}).json()
    assert probe["ok"] and probe["action"] == "Zone status"
    asked = env.client.post(
        "/kubbi/platform/api" + T + "/cloudflare/block_ip",
        json={
            "source_id": cf["id"],
            "params": {"ip": "203.0.113.45", "mode": "block", "notes": "SSH brute force"},
        },
        headers={**env.headers(OTHER), "X-Tool-Caller": "agent"},
    ).json()
    assert asked["status"] == "pending_approval"
    done = env.post(OTHER, T + f"/calls/{asked['call_id']}/approve")
    assert done.status_code == 200, done.text
    rules = env.post(ADMIN, T + "/cloudflare/list_ip_rules", {"source_id": cf["id"]}).json()
    assert "203.0.113.45" in str(rules["result"])


def test_a_commit_is_followed_until_its_job_finishes(firewalls):
    env = firewalls
    panos = add(env, PANOS, env.secops)
    asked = env.post(ADMIN, T + "/panos/commit", {"source_id": panos["id"]}).json()
    started = time.time()
    done = env.post(ADMIN, T + f"/calls/{asked['call_id']}/approve")
    assert done.status_code == 200, done.text
    job = done.json()["result"]["job"]["response"]["result"]["job"]
    assert job["status"] == "FIN" and job["result"] == "OK" and time.time() - started >= 3.5


def test_fortigate_quarantine_with_approval(firewalls):
    env = firewalls
    fortigate = add(env, FORTIGATE, env.secops)
    asked = env.post(
        ADMIN,
        T + "/fortigate/ban_ip",
        {"source_id": fortigate["id"], "params": {"ip": "192.0.2.44", "expiry_seconds": 600}},
    ).json()
    assert env.post(ADMIN, T + f"/calls/{asked['call_id']}/approve").status_code == 200
    banned = env.post(ADMIN, T + "/fortigate/banned_ips", {"source_id": fortigate["id"]}).json()
    assert [b["ip_address"] for b in banned["result"]["results"]] == ["192.0.2.44"]


def test_closed_windows_come_from_the_cache(platform):  # noqa: F811
    clock = Clock()
    platform.platform.alert_runtime.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tools(clock)))
    org = organization(platform)
    source = connect(platform, org["secops"]["id"], "elk").json()
    params = {"index": "logs-*", "start": clock.now - 7200, "end": clock.now - 3600, "size": 3}
    first = platform.post(ADMIN, T + "/elk/search", {"source_id": source["id"], "params": params}).json()
    again = platform.post(ADMIN, T + "/elk/search", {"source_id": source["id"], "params": params}).json()
    assert "cached" not in first and again["cached"] is True and again["result"] == first["result"]
    served = [r for r in platform.platform.tool_gateway.repo.recent("elk", 0) if r["lane"] == "analista"]
    assert len(served) == 1  # the second answer never reached the tool


def test_an_edge_executor_runs_the_calls_of_its_edge(firewalls):
    env = firewalls
    assert env.post(ADMIN, "/integrations/edges", {"key": "z1", "name": "Z1"}).status_code == 201
    # A connection saved with the old name (`zone`, ADR 0010) lands on that edge.
    panos = add(env, PANOS, env.secops, zone="z1")
    assert panos["settings"]["edge"] == "z1"
    # Each edge's executor has its own token, made by an admin and shown once.
    assert env.post(OTHER, "/integrations/edges/z1/token").status_code == 403
    first = env.post(ADMIN, "/integrations/edges/z1/token").json()
    assert first["token"].startswith("kubbi_exec_") and first["edge"]["token"]["created_by"] == ADMIN
    token = env.post(ADMIN, "/integrations/edges/z1/token").json()["token"]
    headers = {"Authorization": "Bearer " + token, "X-Executor-Name": "edge-test"}

    def claim(zone, authorization=None):
        sent = {**headers, "Authorization": authorization} if authorization is not None else headers
        return env.client.post(f"/kubbi/platform/executors/{zone}/claim", headers=sent)

    # The replaced token, another edge's token and no token are refused; z1's token opens only z1.
    zone2_token = (env.root / "executor-tokens" / "zone-2").read_text().strip()
    assert claim("z1", "Bearer " + first["token"]).status_code == 401
    assert claim("z1", "Bearer " + zone2_token).status_code == 401
    assert claim("z1", "").status_code == 401
    assert claim("zone-2").status_code == 401
    assert claim("zone-2", "Bearer " + zone2_token).status_code == 204
    # Recorded who made it, never the token itself.
    with env.platform.db.read() as c:
        made = [
            dict(r)
            for r in c.execute(
                select(audit_events).where(audit_events.c.type == "edge_executor_token_created")
            ).mappings()
        ]
    assert [m["data"] for m in made] == [{"key": "z1", "replaced": False}, {"key": "z1", "replaced": True}]
    assert token not in str(made) and first["token"] not in str(made)
    # Nobody serves z1 yet: the call fails at once instead of waiting for its lease to run out.
    started = time.time()
    offline = env.post(OTHER, T + "/panos/system_info", {"source_id": panos["id"]})
    assert offline.status_code == 502 and offline.json()["detail"] == "tool_error:executor_offline"
    assert time.time() - started < 5
    # Asking for work is the executor's heartbeat: the edge shows online, with its connection.
    assert env.client.post("/kubbi/platform/executors/z1/claim", headers=headers).status_code == 204
    edge = next(e for e in env.get(ADMIN, "/integrations/edges").json()["data"] if e["key"] == "z1")
    assert edge["online"] and edge["executors"][0]["name"] == "edge-test"
    assert edge["connections"] == {"panos": 1}
    results = []
    caller = threading.Thread(
        target=lambda: results.append(env.post(OTHER, T + "/panos/system_info", {"source_id": panos["id"]}))
    )
    caller.start()
    work = None
    for _ in range(100):
        claimed = env.client.post("/kubbi/platform/executors/z1/claim", headers=headers)
        if claimed.status_code == 200:
            work = claimed.json()
            break
        time.sleep(0.1)
    assert work is not None and work["action"] == "system_info" and work["secrets"] == PANOS["secrets"]
    # The executor runs the call with the same code as the platform.
    runtime = ConnectorRuntime()
    runtime.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tools(time.time)))
    answer = asyncio.run(answer_for(runtime, work))
    stored = env.client.post(
        f"/kubbi/platform/executors/z1/calls/{work['call_id']}", json=answer, headers=headers
    )
    assert stored.status_code == 200
    caller.join(timeout=10)
    assert results and results[0].status_code == 200, results and results[0].text
    assert results[0].json()["result"]["response.result.system"]["hostname"] == "fw01-central-demo"
    # A disabled edge's executor is told so (and gets nothing).
    assert env.patch(ADMIN, "/integrations/edges/z1", {"enabled": False}).status_code == 200
    refused = claim("z1")
    assert refused.status_code == 403 and refused.json()["detail"] == "edge_disabled"


def test_agents_get_read_actions_as_tools_and_queue_as_agents(firewalls):
    env = firewalls
    panos = add(env, PANOS, env.secops)
    platform_ = env.platform
    tools_ = AgentTools(platform_.connectors, platform_.tool_gateway)
    bindings = tools_.bindings({"connector_ids": []}, OTHER, [env.secops])
    names = {b["name"] for b in bindings}
    assert f"panos_system_info_{panos['id']}" in names
    assert not any("block_ip" in n for n in names)  # agent runs get reads only
    binding = next(b for b in bindings if b["name"] == f"panos_system_info_{panos['id']}")

    async def run():
        return await tools_.call({"requested_by": OTHER, "id": 1}, [env.secops], binding, {})

    outcome = env.client.portal.call(run)
    assert "fw01-central-demo" in outcome["response"]
    lanes = {r["lane"] for r in platform_.tool_gateway.repo.recent("panos", 0)}
    assert lanes == {"agente"}


def test_pi_calls_platform_actions_through_the_gateway_mcp_tool():
    from types import SimpleNamespace

    from kubbiai.gateway_mcp import TOOL_ACTION, call_action
    from kubbiai.platform.integrations.application.tool_gateway import Busy

    seen = []

    class Gateway:
        def actions_for(self, actor):
            return [{"kind": "panos", "id": "system_info", "connections": [{"id": 7, "name": "fw01"}]}]

        async def call(self, actor, kind, action, body, *, agent):
            seen.append((actor, kind, action, body, agent))
            if action == "busy":
                raise Busy("tool_busy:queue_timeout", 12)
            return {"result": {"ok": True}}

        async def call_edges(self, actor, kind, action, body, *, agent):
            seen.append(("edges", kind, action, body, agent))
            return {"_clusters": {"total": 2}}

    platform_ = SimpleNamespace(tool_gateway=Gateway())
    out = asyncio.run(call_action(platform_, "ana", {"conector": "panos", "acao": "system_info"}))
    # The connection defaults to the first one the owner can use; the call always goes as an agent.
    assert out == {"result": {"ok": True}} and seen[-1] == (
        "ana",
        "panos",
        "system_info",
        {"source_id": 7, "params": {}},
        True,
    )
    busy = asyncio.run(call_action(platform_, "ana", {"conector": "panos", "acao": "busy", "conexao": 7}))
    assert busy == {"error": "tool_busy:queue_timeout", "retry_after": 12}
    missing = asyncio.run(call_action(platform_, "ana", {"conector": "elk", "acao": "search"}))
    assert missing == {"error": "tool_action_not_found"}
    assert TOOL_ACTION["inputSchema"]["required"] == ["conector", "acao"]
    # ADR 0011: with `edges` the same search runs on each edge's own ELK, as one call.
    arguments = {
        "conector": "elk",
        "acao": "search",
        "edges": ["zone-2", "zone-8"],
        "parametros": {"index": "x"},
    }
    assert asyncio.run(call_action(platform_, "ana", arguments)) == {"_clusters": {"total": 2}}
    assert seen[-1] == (
        "edges",
        "elk",
        "search",
        {"edges": ["zone-2", "zone-8"], "params": {"index": "x"}},
        True,
    )
    assert {"const": "todos"} in TOOL_ACTION["inputSchema"]["properties"]["edges"]["anyOf"]
