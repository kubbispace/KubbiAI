"""Demo only: a burst of agent calls against a tool, to watch the gateway work (ADR 0010).

Three people of the connection's team: one whose agents fire many searches at once, one with a few
agent searches, and one analyst who searches by hand a moment later. With the synthetic Elasticsearch
(which answers 429 above its capacity, as a full search thread pool does) the summary shows the
analyst's searches going first, the agents sharing the rest, and the ceiling coming down by itself.
"""

from __future__ import annotations

import asyncio
import statistics
import time

from kubbiai.platform.integrations.application.tool_gateway import host_key
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import DomainError, Forbidden, Invalid
from kubbiai.platform.shared.domain.roles import ROLES

HEAVY_CALLS, LIGHT_CALLS, HUMAN_CALLS = 20, 4, 3


async def simulate(gateway, teams, actor: Actor, kind: str, source_id: int) -> dict:
    if not actor.admin:
        raise Forbidden("admin_only")
    manifest = gateway.manifests.get(kind)
    if manifest is None or "search" not in manifest.actions:
        raise Invalid("no_search_action")
    source, _ = await asyncio.to_thread(gateway.sources.connection, actor, source_id, kind)
    subjects = await asyncio.to_thread(teams.team_subjects, source["team_id"], ROLES)
    people = [await asyncio.to_thread(teams.actor, s) for s in subjects[:3]]
    while len(people) < 3:
        people.append(actor)
    heavy, light, human = people
    now = time.time()
    params = {"index": "logs-*", "start": now - 3600, "end": now, "size": 20}
    calls = []

    async def one(who: Actor, agent: bool, delay: float):
        await asyncio.sleep(delay)
        started = time.time()
        try:
            result = await gateway.call(
                who, kind, "search", {"source_id": source_id, "params": params}, agent=agent
            )
            calls.append(
                {
                    "who": who.name,
                    "lane": result["lane"],
                    "status": "ok",
                    "waited_ms": result["waited_ms"],
                    "attempts": result["attempts"],
                    "total_ms": round((time.time() - started) * 1000),
                }
            )
        except DomainError as error:
            calls.append(
                {
                    "who": who.name,
                    "lane": "agente" if agent else "analista",
                    "status": error.code,
                    "waited_ms": None,
                    "attempts": None,
                    "total_ms": round((time.time() - started) * 1000),
                }
            )

    host = host_key(kind, source["base_url"])
    trajectory: list[dict] = []

    async def watch():
        while True:
            ceiling = gateway.ceilings.get(host)
            if ceiling is not None:
                trajectory.append({"t": round(time.time() - now, 1), "limit": round(ceiling.limit, 1)})
            await asyncio.sleep(0.5)

    watcher = asyncio.create_task(watch())
    try:
        await asyncio.gather(
            *[one(heavy, True, 0) for _ in range(HEAVY_CALLS)],
            *[one(light, True, 0.05) for _ in range(LIGHT_CALLS)],
            *[one(human, False, 1.0 + i) for i in range(HUMAN_CALLS)],
        )
    finally:
        watcher.cancel()
    summary = []
    for who, agent in ((heavy, True), (light, True), (human, False)):
        mine = [c for c in calls if c["who"] == who.name and c["lane"] == ("agente" if agent else "analista")]
        waits = [c["waited_ms"] for c in mine if c["waited_ms"] is not None]
        summary.append(
            {
                "who": who.name,
                "lane": "agente" if agent else "analista",
                "calls": len(mine),
                "ok": sum(c["status"] == "ok" for c in mine),
                "refused": sum(c["status"] != "ok" for c in mine),
                "wait_p50_ms": round(statistics.median(waits)) if waits else None,
                "wait_max_ms": max(waits) if waits else None,
                "retried": sum((c["attempts"] or 1) > 1 for c in mine),
            }
        )
    return {
        "seconds": round(time.time() - now, 1),
        "people": summary,
        "limit": trajectory,
        "calls": calls,
    }
