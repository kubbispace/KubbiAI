"""ADR 0011 — the edges: the registry, connections on an edge, search-only ELKs and one search on many."""

import time

import httpx
import pytest

from kubbiai.platform.integrations.application.agent_tools import AgentTools
from tests.platform_fixtures import ADMIN, OTHER, organization, platform  # noqa: F401
from tests.test_platform_alert_sources import tools

S = "/integrations/alert-sources"
E = "/integrations/edges"
ELK = {
    "kind": "elk",
    "config": {
        "base_url": "http://127.0.0.1:8092/elastic",
        "space": "default",
        "kibana_url": "http://127.0.0.1:8092/kibana",
    },
    "secrets": {"api_key": "chave-elk"},
}


@pytest.fixture
def edges(platform):  # noqa: F811
    platform.platform.alert_runtime.http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=tools(time.time))
    )
    platform.secops = organization(platform)["secops"]["id"]
    for key, central in (("c1", True), ("c2", True), ("e3", False), ("c4", True)):
        created = platform.post(ADMIN, E, {"key": key, "name": key.upper(), "central": central})
        assert created.status_code == 201, created.text
    return platform


def elk(env, edge, *, base_url=None, **extra):
    config = {**ELK["config"], **({"base_url": base_url} if base_url else {})}
    body = {**ELK, "config": config, "team_id": env.secops, "edge": edge, "read_alerts": False, **extra}
    created = env.post(ADMIN, S, body)
    assert created.status_code == 201, created.text
    return created.json()


def listed(env, subject=ADMIN) -> dict:
    return {e["key"]: e for e in env.get(subject, E).json()["data"]}


def test_only_an_admin_registers_and_changes_edges(platform):  # noqa: F811
    organization(platform)
    assert platform.post(OTHER, E, {"key": "zone9", "name": "Zone 9"}).json()["detail"] == "admin_only"
    created = platform.post(ADMIN, E, {"key": "zone9", "name": "Zone 9", "description": "US East"})
    assert created.status_code == 201, created.text
    # Not central and no executor asked for work yet: offline, nothing connected.
    assert {k: created.json()[k] for k in ("central", "enabled", "online", "executors", "connections")} == {
        "central": False,
        "enabled": True,
        "online": False,
        "executors": [],
        "connections": {},
    }
    assert platform.post(ADMIN, E, {"key": "zone9", "name": "Other"}).status_code == 409
    assert platform.post(ADMIN, E, {"key": "ZONE 9", "name": "X"}).status_code == 422
    assert platform.patch(OTHER, E + "/zone9", {"name": "X"}).status_code == 403
    assert platform.patch(ADMIN, E + "/nada", {"name": "X"}).status_code == 404
    changed = platform.patch(ADMIN, E + "/zone9", {"name": "Zone-9", "central": True}).json()
    assert changed["name"] == "Zone-9" and changed["central"] and changed["online"]  # central: always
    assert platform.get(OTHER, E).json()["can_manage"] is False
    assert platform.get(ADMIN, E).json()["can_manage"] is True


def test_connections_belong_to_a_registered_edge_and_search_only_ones_read_nothing(edges):
    env = edges
    unknown = env.post(ADMIN, S, {**ELK, "team_id": env.secops, "edge": "zz"})
    assert unknown.status_code == 422 and unknown.json()["detail"] == "unknown_edge"
    search_only = elk(env, "c2")
    assert search_only["settings"] == {"min_severity": "low", "edge": "c2", "read_alerts": False}
    # A search-only connection reads no alerts and opens no items (the alerts come from another one).
    read = env.post(ADMIN, f"{S}/{search_only['id']}/read")
    assert read.status_code == 200, read.text
    assert read.json()["last_count"] == 0 and read.json()["opened"] == 0 and not read.json()["last_error"]
    assert listed(env)["c2"]["connections"] == {"elk": 1}
    # Turning reading back on keeps the edge.
    patched = env.patch(
        ADMIN, f"{S}/{search_only['id']}", {"read_alerts": True, "version": search_only["version"]}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["settings"] == {"min_severity": "low", "edge": "c2"}
    # A disabled edge takes no new connection and its tools are not called.
    assert env.patch(ADMIN, E + "/c2", {"enabled": False}).status_code == 200
    assert env.post(ADMIN, S, {**ELK, "team_id": env.secops, "edge": "c2"}).json()["detail"] == "unknown_edge"
    params = {"index": "logs-*", "start": time.time() - 900, "size": 5}
    off = env.post(
        OTHER, "/integrations/tools/elk/search", {"source_id": search_only["id"], "params": params}
    )
    assert off.status_code == 422 and off.json()["detail"] == "edge_disabled"


def test_one_search_runs_on_each_edge_and_answers_like_a_cross_cluster_search(edges):
    env = edges
    for edge in ("c1", "c2", "e3"):
        elk(env, edge)
    elk(env, "c4", base_url="http://127.0.0.1:8092/nada")  # this edge's ELK answers 404
    params = {"index": "logs-*", "start": time.time() - 900, "size": 10}
    started = time.time()
    answer = env.post(
        OTHER, "/integrations/tools/elk/search", {"edges": ["c1", "c2", "e3", "c4", "c9"], "params": params}
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    clusters = body["_clusters"]
    assert {k: clusters[k] for k in ("total", "successful", "partial", "skipped", "failed")} == {
        "total": 5,
        "successful": 2,
        "partial": 0,
        "skipped": 2,
        "failed": 1,
    }
    details = clusters["details"]
    # e3 has no executor and c9 no connection: skipped at once (Elastic's skip_unavailable), so the
    # answer does not wait for them; c4 failed on its own and the others still answered.
    assert details["e3"]["error"] == "executor_offline" and details["c9"]["error"] == "no_connection"
    assert details["c4"]["status"] == "failed" and details["c4"]["error"].startswith("tool_error:")
    assert details["c1"]["hits"] == 10 and details["c1"]["connection"]
    assert time.time() - started < 10
    hits = body["result"]["hits.hits"]
    assert len(hits) == 10 and {h["_edge"] for h in hits} <= {"c1", "c2"}
    stamps = [h["_source"]["@timestamp"] for h in hits]
    assert stamps == sorted(stamps, reverse=True)  # newest first, across edges
    assert body["result"]["hits.total"]["value"] == 2 * 30 and body["partial"] is True
    # "todos" means every edge the person has a connection on (disabled ones left out).
    env.patch(ADMIN, E + "/c4", {"enabled": False})
    everything = env.post(
        OTHER, "/integrations/tools/elk/search", {"edges": "todos", "params": params}
    ).json()
    assert everything["edges"] == ["c1", "c2", "e3"]
    nowhere = env.post(OTHER, "/integrations/tools/elk/search", {"edges": ["c9"], "params": params})
    assert nowhere.status_code == 422 and nowhere.json()["detail"] == "no_connection_on_edges"
    # An action without `fanout` runs on one connection only.
    refused = env.post(ADMIN, "/integrations/tools/elk/search_x", {"edges": "todos", "params": {}})
    assert refused.status_code in (404, 422)


def test_agents_get_one_tool_for_every_edge(edges):
    env = edges
    for edge in ("c1", "c2"):
        elk(env, edge)
    platform_ = env.platform
    agent_tools = AgentTools(platform_.connectors, platform_.tool_gateway)
    bindings = agent_tools.bindings({"connector_ids": []}, OTHER, [env.secops])
    binding = next(b for b in bindings if b["name"] == "elk_search_edges")
    schema = binding["definition"]["function"]["parameters"]
    assert schema["properties"]["edges"]["items"]["enum"] == ["c1", "c2"]
    assert not any(b["name"].startswith("elk_search_") and b is not binding for b in bindings)
    arguments = {"edges": ["c2"], "index": "logs-*", "start": time.time() - 900, "size": 3}

    async def run():
        return await agent_tools.call({"requested_by": OTHER, "id": 1}, [env.secops], binding, arguments)

    outcome = env.client.portal.call(run)
    assert '"c2"' in outcome["response"] and '"_clusters"' in outcome["response"]
    lanes = {r["lane"] for r in platform_.tool_gateway.repo.recent("elk", 0)}
    assert lanes == {"agente"}

    # A connection without a zone (the platform calls it directly) is on no edge: it keeps its own
    # tool next to the edges one, instead of being left out of the AI's searches.
    direct = elk(env, None, base_url="http://127.0.0.1:8092/elastic-direct")
    bindings = agent_tools.bindings({"connector_ids": []}, OTHER, [env.secops])
    names = {b["name"] for b in bindings}
    assert "elk_search_edges" in names and f"elk_search_{direct['id']}" in names


def test_the_demo_gives_each_edge_its_own_executor_token(edges):
    env = edges
    folder = env.root / "executor-tokens"
    files = sorted(p.name for p in folder.iterdir() if p.suffix != ".tmp")
    assert files == ["zone-1", "zone-2", "zone-3", "zone-4", "zone-5"]  # central has no executor
    tokens = {name: (folder / name).read_text().strip() for name in files}
    assert len(set(tokens.values())) == len(tokens) and (folder / "zone-2").stat().st_mode & 0o077 == 0
    # A restart keeps the tokens that still match; the screen shows each edge has one.
    env.platform.edges.ensure_demo(folder)
    assert {name: (folder / name).read_text().strip() for name in files} == tokens
    shown = listed(env)
    assert shown["zone-2"]["token"]["created_by"] == "system" and shown["central"]["token"] is None
    # A central edge has no executor, so no token.
    assert env.post(ADMIN, E + "/central/token").json()["detail"] == "central_edge_has_no_executor"
    headers = {"Authorization": "Bearer " + tokens["zone-3"], "X-Executor-Name": "demo"}
    assert env.client.post("/kubbi/platform/executors/zone-3/claim", headers=headers).status_code == 204
    assert env.client.post("/kubbi/platform/executors/zone-4/claim", headers=headers).status_code == 401


def test_the_executor_reads_its_edge_token_again_when_the_file_changes(tmp_path):
    from kubbiai.tool_executor import Token, tokens_for

    path = tmp_path / "zone-2"
    token = Token(path)
    assert token.get() is None  # not there yet: the executor waits for it
    path.write_text("primeiro\n")
    assert token.get() == "primeiro"
    path.write_text("o-segundo")  # a rotated secret
    assert token.get() == "o-segundo"
    with pytest.raises(SystemExit):
        tokens_for(["zone-2", "zone-3"], tmp_path / "zone-2", None)  # one file cannot serve two edges
    assert {z: t.path.name for z, t in tokens_for(["zone-2", "zone-3"], None, tmp_path).items()} == {
        "zone-2": "zone-2",
        "zone-3": "zone-3",
    }
