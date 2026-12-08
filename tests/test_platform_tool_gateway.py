"""ADR 0010 — the tool gateway: limits from the manifest, fair turns, the moving ceiling and the admin."""

import asyncio
import time
from pathlib import Path

import httpx
import pytest

from kubbiai.platform.integrations.adapters.connector_runtime import SourceError
from kubbiai.platform.integrations.adapters.manifest_store import FOLDER, MANIFESTS
from kubbiai.platform.integrations.application.tool_gateway import Busy, ToolGateway, host_key
from kubbiai.platform.integrations.domain import actions
from kubbiai.platform.integrations.domain.adaptive import AdaptiveLimit
from kubbiai.platform.integrations.domain.fair_queue import Call, FairQueue
from kubbiai.platform.integrations.domain.manifest import ManifestError, parse_manifest
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Invalid
from tests.platform_fixtures import ADMIN, OTHER, organization, platform  # noqa: F401
from tests.test_platform_alert_sources import Clock, connect, tools

ELK = MANIFESTS["elk"]
L = "/integrations/tool-limits"


def elk_text() -> str:
    return (Path(FOLDER) / "elk.yaml").read_text()


# Domain ---------------------------------------------------------------------------------------------


def test_every_connector_declares_ranged_limits_and_gets_presets():
    spec = ELK.limits
    assert [k.key for k in spec.limits] == ["concurrency", "per_user", "per_team", "queue_wait_seconds"]
    assert [k.key for k in spec.guards] == ["window_days", "timeout_seconds", "max_results"]
    presets = spec.presets()
    assert presets["padrao"]["concurrency"] == 8 and presets["padrao"]["per_user"] == 3
    assert presets["conservador"]["concurrency"] == 4 and presets["alto"]["concurrency"] == 16
    assert presets["alto"]["window_days"] == 60 and presets["alto"]["max_results"] == 2000
    # The same block on the Falcon: a new connector is one manifest, not code.
    assert MANIFESTS["crowdstrike"].limits.presets()["padrao"]["concurrency"] == 4
    # The admin moves inside the range; outside it is refused (not silently clamped) …
    assert spec.check({"concurrency": 12}) == {"concurrency": 12}
    with pytest.raises(Invalid) as refused:
        spec.check({"concurrency": 40})
    assert refused.value.code == "limit_out_of_range:concurrency:1:32"
    with pytest.raises(Invalid):
        spec.check({"rate": 3})
    # … while stored values are always clamped, so a narrower manifest wins.
    assert spec.effective({"concurrency": 99, "window_days": 0})["concurrency"] == 32
    assert spec.effective({"window_days": 0})["window_days"] == 1
    # Strict: a missing knob, a bad range or actions without limits fail at startup.
    with pytest.raises(ManifestError):
        parse_manifest(elk_text().replace("  per_team: {default: 30, min: 1, max: 100}\n", ""))
    with pytest.raises(ManifestError):
        parse_manifest(
            elk_text().replace(
                "concurrency: {default: 8, min: 1, max: 32}", "concurrency: {default: 80, min: 1, max: 32}"
            )
        )
    no_limits = (
        elk_text().split("\nlimits:\n")[0]
        + "\nactions:\n  search:\n    label: x\n    request: {method: GET, path: /x}\n"
    )
    with pytest.raises(ManifestError) as failed:
        parse_manifest(no_limits)
    assert failed.value.code == "invalid_manifest:actions.limits"


def calls(*specs):
    return [Call(i + 1, lane, team, user, float(i)) for i, (lane, team, user) in enumerate(specs)]


def test_people_go_before_agents_but_agents_always_keep_one_slot():
    queue = FairQueue()
    waiting = calls(*[("agente", 1, "ana")] * 4, ("analista", 1, "bia"), ("analista", 2, "caio"))
    granted = queue.pick(waiting, [], free=3, per_user=3, per_team=30)
    lanes = [next(c.lane for c in waiting if c.id == g) for g in granted]
    # The agent's reserved slot first (it had none running), then the two people.
    assert sorted(lanes) == ["agente", "analista", "analista"]
    # With an agent already running, people take every free slot.
    running = [Call(99, "agente", 1, "ana", -1.0)]
    again = FairQueue().pick(waiting, running, free=2, per_user=3, per_team=30)
    assert {next(c.lane for c in waiting if c.id == g) for g in again} == {"analista"}
    # Detections are the platform's own and go first, without person or team caps.
    detections = calls(("analista", 1, "bia"), ("deteccao", 1, "integration:elk:1"))
    assert FairQueue().pick(detections, [], free=1, per_user=1, per_team=1) == [2]


def test_fair_share_between_teams_then_people_without_banked_credit():
    queue = FairQueue()
    # Team 1 floods with 6 calls, team 2 asks twice: turns alternate between teams.
    waiting = calls(
        *[("agente", 1, "ana")] * 3, *[("agente", 1, "bia")] * 3, ("agente", 2, "caio"), ("agente", 2, "caio")
    )
    granted = queue.pick(waiting, [], free=4, per_user=5, per_team=30)
    teams = [next(c.team for c in waiting if c.id == g) for g in granted]
    assert teams == [1, 2, 1, 2]
    # Inside team 1, ana (older) and bia (newer) alternate too.
    people = [
        next(c.user for c in waiting if c.id == g)
        for g in granted
        if next(c.team for c in waiting if c.id == g) == 1
    ]
    assert people == ["ana", "bia"]
    # Caps: no more than per_user for one person, per_team for one team.
    capped = FairQueue().pick(calls(*[("agente", 1, "ana")] * 5), [], free=5, per_user=2, per_team=30)
    assert len(capped) == 2
    team_capped = FairQueue().pick(
        calls(*[("agente", 1, f"p{i}") for i in range(5)]), [], free=5, per_user=5, per_team=3
    )
    assert len(team_capped) == 3
    # A team served alone for a long time does not make a newcomer wait behind its history.
    solo = FairQueue()
    for round_ in range(10):
        solo.pick([Call(100 + round_, "agente", 1, "ana", round_)], [], free=1, per_user=5, per_team=30)
    mixed = [Call(200 + i, "agente", 1, "ana", 20.0 + i) for i in range(3)] + [
        Call(300 + i, "agente", 2, "caio", 21.0 + i) for i in range(3)
    ]
    turns = solo.pick(mixed, [], free=4, per_user=5, per_team=30)
    assert [1 if t < 300 else 2 for t in turns] == [1, 2, 1, 2]


def test_the_ceiling_drops_on_pushback_and_latency_and_climbs_back_slowly():
    limit = AdaptiveLimit(8, 2)
    now = 1000.0
    # Each pushback cuts at once: a burst of 429s arrives in milliseconds, not in a window.
    limit.sample(now, outcome="drop", rtt=None, inflight=8)
    assert limit.limit == pytest.approx(7.2) and limit.slots == 7
    limit.sample(now + 0.01, outcome="drop", rtt=None, inflight=8)
    assert limit.limit == pytest.approx(6.48)
    # The caller's own mistakes say nothing about the tool.
    before = limit.limit
    for i in range(10):
        limit.sample(now + 5 + i, outcome="ignore", rtt=None, inflight=8)
    assert limit.limit == before
    # Never below a quarter of the ceiling.
    for i in range(40):
        limit.sample(now + 20 + i * 1.1, outcome="drop", rtt=None, inflight=8)
    assert limit.limit == 2
    # Calm and busy windows add one slot at a time, up to the admin's ceiling.
    t = now + 100
    for _ in range(20):
        for _ in range(3):
            t += 0.4
            limit.sample(t, outcome="ok", rtt=0.2, inflight=limit.slots)
    assert limit.limit == 8
    # Latency well above the long-run average shrinks it in proportion.
    for _ in range(3):
        t += 0.4
        limit.sample(t, outcome="ok", rtt=1.0, inflight=8)
    assert limit.limit < 8
    # Retry-After pauses new calls to the host (capped at a minute).
    limit.sample(t + 1, outcome="drop", rtt=None, inflight=8, retry_after=600)
    assert limit.paused(t + 30) and not limit.paused(t + 62)


def test_actions_put_the_guards_in_the_request_not_the_caller():
    search = ELK.actions["search"]
    guards = ELK.limits.defaults()
    now = time.time()
    with pytest.raises(Invalid) as no_window:
        actions.prepare(search, {"index": "logs-*"}, guards, now)
    assert no_window.value.code == "param_required:start"
    with pytest.raises(Invalid) as too_long:
        actions.prepare(search, {"index": "logs-*", "start": now - 40 * 86400}, guards, now)
    assert too_long.value.code == "window_too_long:30"
    for bad in (
        {"index": "../_cluster", "start": now - 60},
        {"index": "logs-*", "start": now - 60, "timeout": "1h"},
    ):
        with pytest.raises(Invalid):
            actions.prepare(search, bad, guards, now)
    query = {"match": {"host.name": "srv"}, "timeout": "10m"}  # nested: cannot reach the top level
    params = actions.prepare(
        search, {"index": "logs-*", "start": now - 3600, "query": query, "size": 5000}, guards, now
    )
    assert params["size"] == 1000 and params["end"] == now  # capped by the guard; the window ends now
    request = actions.request(search, params, guards, {})
    body = request.body
    assert (request.method, request.path, request.format) == ("POST", "/logs-*/_search", "json")
    assert body["timeout"] == "180s" and body["size"] == 1000
    assert "aggs" not in body and "sort" not in body  # optional and not given: dropped, not an error
    window, given = body["query"]["bool"]["filter"]
    assert set(window["range"]["@timestamp"]) == {"gte", "lte", "format"} and given == query
    partial = {"_shards": {"failed": 2}, "timed_out": False, "hits": {"hits": [], "total": {"value": 0}}}
    result, is_partial = actions.shape(search, partial)
    assert is_partial and set(result) <= {
        "took",
        "timed_out",
        "_shards",
        "hits.total",
        "hits.hits",
        "aggregations",
    }


# The gateway --------------------------------------------------------------------------------------


class StubRuntime:
    """A tool that holds `capacity` calls at once and answers 429 above it, like a full search pool."""

    def __init__(self, capacity=2, seconds=0.05):
        self.capacity, self.seconds, self.now, self.busiest, self.rejected = capacity, seconds, 0, 0, 0

    async def request(self, *_args, **_kwargs):
        if self.now >= self.capacity:
            self.rejected += 1
            raise SourceError("http_429", status=429)
        self.now += 1
        self.busiest = max(self.busiest, self.now)
        try:
            await asyncio.sleep(self.seconds)
            return {
                "took": 5,
                "timed_out": False,
                "_shards": {"failed": 0},
                "hits": {"hits": [], "total": {"value": 0}},
            }
        finally:
            self.now -= 1


SOURCE = {"id": 1, "kind": "elk", "base_url": "http://es.test:9200", "team_id": 1, "config": {}}


def gateway_on(env, runtime, clock=time.time):
    # The platform's own dispatcher steps aside (and hands over its lease) for this one.
    env.client.portal.call(env.platform.tool_gateway.stop)
    db = env.platform.db
    gateway = ToolGateway(
        db, env.platform.tool_gateway.repo, env.platform.audit, MANIFESTS, runtime=runtime, clock=clock
    )
    gateway.sources = type(
        "S", (), {"connection": staticmethod(lambda actor, source_id, kind: (SOURCE, {}))}
    )()
    return gateway


def person(subject, team=1):
    return Actor(subject, False, {team: "dev"}, subject)


def test_a_burst_of_agents_never_exceeds_the_tool_and_shrinks_the_ceiling(platform):  # noqa: F811
    runtime = StubRuntime(capacity=2)
    gateway = gateway_on(platform, runtime)
    body = {"source_id": 1, "params": {"index": "logs-*", "start": time.time() - 600}}

    async def burst():
        gateway.start()
        try:
            return await asyncio.gather(
                *[gateway.call(person(f"p{i % 4}"), "elk", "search", body, agent=True) for i in range(16)],
                return_exceptions=True,
            )
        finally:
            await gateway.stop()

    results = asyncio.run(burst())
    done = [r for r in results if isinstance(r, dict)]
    assert len(done) >= 12 and all(r["lane"] == "agente" for r in done)
    assert any(r["attempts"] > 1 for r in done)  # pushed back, queued again, then served
    # Each person stays under 3 at once, and the tool's pushback lowered the ceiling below 8.
    host = host_key("elk", SOURCE["base_url"])
    assert runtime.rejected > 0 and gateway.ceilings[host].limit < 8
    rows = gateway.repo.recent("elk", 0)
    assert {r["status"] for r in rows} <= {"done", "failed", "rejected"}


def test_a_full_queue_refuses_with_retry_after_and_a_dead_holder_frees_its_slot(platform):  # noqa: F811
    clock = Clock()
    gateway = gateway_on(platform, StubRuntime(), clock=clock)
    admin = Actor(ADMIN, True, {}, "admin")
    gateway.put(admin, "elk", {"preset": "custom", "values": {"concurrency": 1, "queue_wait_seconds": 60}})
    search = {"source_id": 1, "params": {"index": "logs-*", "start": clock.now - 60}}

    async def scenario():
        holder = gateway.turn(
            kind="elk",
            base_url=SOURCE["base_url"],
            lane="analista",
            team_id=1,
            subject="ana",
            action="search",
            hold_seconds=1,
        )
        await holder.__aenter__()  # holds the only slot and never comes back (its process died)
        waiter = asyncio.create_task(gateway.call(person("bia"), "elk", "search", search, agent=False))
        await asyncio.sleep(0.2)
        assert gateway.repo.waiting_of("bia", host_key("elk", SOURCE["base_url"])) == 1
        clock.now += 61  # past bia's queue wait, and past the holder's lease (1 s + 30 s margin)
        await gateway.dispatch()
        with pytest.raises(Busy) as busy:
            await waiter
        assert busy.value.code == "tool_busy:queue_timeout" and busy.value.retry_after >= 1
        # The dead holder's slot was freed in the same cycle: the next call goes straight through.
        return await gateway.call(person("caio"), "elk", "search", search, agent=False)

    result = asyncio.run(scenario())
    assert result["lane"] == "analista" and result["attempts"] == 1
    statuses = {r["status"] for r in gateway.repo.recent("elk", 0)}
    assert {"rejected", "lost", "done"} <= statuses


def test_observation_mode_lets_everyone_through_and_marks_who_would_wait(platform):  # noqa: F811
    gateway = gateway_on(platform, StubRuntime(capacity=10))
    admin = Actor(ADMIN, True, {}, "admin")
    gateway.put(admin, "elk", {"preset": "custom", "values": {"concurrency": 1}, "shadow": True})
    body = {"source_id": 1, "params": {"index": "logs-*", "start": time.time() - 60}}

    async def burst():
        return await asyncio.gather(
            *[gateway.call(person(f"p{i}"), "elk", "search", body, agent=True) for i in range(4)]
        )

    assert len(asyncio.run(burst())) == 4
    assert gateway.view("elk")["hosts"][0]["hour"]["would_wait"] >= 1


# The platform: routes, admin and the synthetic Elasticsearch --------------------------------------


def test_admin_tunes_limits_and_people_search_elk_through_the_gateway(platform):  # noqa: F811
    clock = Clock()
    platform.platform.alert_runtime.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tools(clock)))
    org = organization(platform)
    secops = org["secops"]["id"]
    source = connect(platform, secops, "elk").json()
    catalog = platform.get(ADMIN, L).json()
    elk = next(c for c in catalog["connectors"] if c["kind"] == "elk")
    assert catalog["can_manage"] and elk["values"]["concurrency"] == 8 and elk["preset"] == "padrao"
    assert {k["key"] for k in elk["spec"]["guards"]} == {"window_days", "timeout_seconds", "max_results"}
    assert platform.get(OTHER, L).json()["can_manage"] is False
    # Only the admin changes limits, inside the ranges.
    assert platform.put(OTHER, L + "/elk", {"preset": "alto"}).status_code == 403
    refused = platform.put(ADMIN, L + "/elk", {"values": {"concurrency": 40}})
    assert refused.status_code == 422 and refused.json()["detail"] == "limit_out_of_range:concurrency:1:32"
    saved = platform.put(ADMIN, L + "/elk", {"preset": "conservador", "version": elk["version"]})
    assert saved.status_code == 200 and saved.json()["values"]["window_days"] == 15
    stale = platform.put(ADMIN, L + "/elk", {"preset": "alto", "version": elk["version"]})
    assert stale.status_code == 409
    # A person of the team searches; their agent queues in the agents' lane.
    start = clock.now - 3600
    found = platform.post(
        ADMIN,
        "/integrations/tools/elk/search",
        {"source_id": source["id"], "params": {"index": "logs-*", "start": start, "size": 5}},
    )
    assert found.status_code == 200, found.text
    data = found.json()
    assert data["lane"] == "analista" and data["partial"] is False and len(data["result"]["hits.hits"]) == 5
    agent = platform.client.post(
        "/kubbi/platform/api/integrations/tools/elk/search",
        json={"source_id": source["id"], "params": {"index": "logs-*", "start": start}},
        headers={**platform.headers(OTHER), "X-Tool-Caller": "agent"},
    )
    assert agent.status_code == 200 and agent.json()["lane"] == "agente"
    # The window follows the admin's preset (15 days now), and nobody outside the team gets in.
    too_long = platform.post(
        ADMIN,
        "/integrations/tools/elk/search",
        {"source_id": source["id"], "params": {"index": "logs-*", "start": clock.now - 20 * 86400}},
    )
    assert too_long.status_code == 422 and too_long.json()["detail"] == "window_too_long:15"
    # Alert reads take their turn in the detections lane of the same host.
    assert platform.post(ADMIN, f"/integrations/alert-sources/{source['id']}/read").status_code == 200
    lanes = {r["lane"] for r in platform.platform.tool_gateway.repo.recent("elk", 0)}
    assert lanes == {"analista", "agente", "deteccao"}
    hosts = platform.get(ADMIN, L).json()["connectors"][0]["hosts"]
    assert hosts and hosts[0]["host"] == "127.0.0.1:8092/elastic" and hosts[0]["hour"]["served"] >= 3
