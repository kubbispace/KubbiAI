"""The tool gateway (ADR 0010): every call to a tool waits its turn, fairly, under limits the admin sets.

How a call goes:
1. Its parameters are checked against the action's guards before it queues (window, size, timeout):
   an expensive call is refused with what to narrow, never queued (Loki rejects before queueing too).
2. It waits in `platform_tool_calls`. One dispatcher at a time (a lease in the database) decides
   whose turn it is, per tool host: lanes (detections, people, agents), then fair share between teams
   and people (`FairQueue`), under the tool's ceiling (`AdaptiveLimit`) and the per-person and
   per-team caps. A call that waits longer than the admin's limit is refused with a retry time.
3. The holder runs the call and reports how it went; the dispatcher feeds that to the ceiling.
   A holder that dies frees its slot when its lease ends (the call's own timeout plus a margin).
Waiters are woken in-process when the dispatcher runs here, and read their row otherwise, so a
second replica works the same way. When no background dispatcher runs (tests, one-off scripts),
each waiter drives a dispatch cycle itself.

Observation mode ("só observar"): calls run at once, and the ones the limits would have held are
marked, so the admin sees the effect of new limits before they refuse anyone (Envoy's shadow mode).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random
import statistics
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from kubbiai.platform.integrations.application.tool_actions import ToolFailed, run_action, timeout
from kubbiai.platform.integrations.domain import actions as action_rules
from kubbiai.platform.integrations.domain.adaptive import AdaptiveLimit
from kubbiai.platform.integrations.domain.fair_queue import Call, FairQueue
from kubbiai.platform.integrations.domain.limits import (
    LANES,
    OPENAPI_KIND,
    OPENAPI_LIMITS,
    PRESETS,
    LimitSpec,
)
from kubbiai.platform.integrations.domain.manifest import Manifest
from kubbiai.platform.integrations.domain.template import pick
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform")

DISPATCH_LEASE_SECONDS = 10.0
IDLE_SECONDS = 0.5
POLL_SECONDS = 1.0
HOLD_MARGIN_SECONDS = 30.0
# A call handed to an edge and not claimed by its executor in this time is taken back.
CLAIM_SECONDS = 15.0
REJECT_RETRY_SECONDS = 10.0
# Loki's outstanding cap, per person: queued calls beyond this many times their slots are refused.
OUTSTANDING_FACTOR = 5
KEEP_SECONDS = 86400.0
# ADR 0011: the most edges one call may reach at once.
EDGES_AT_ONCE = 20
# A call the tool pushed back goes to the end of the queue again, up to this many tries in all.
ATTEMPTS = 3
BACKOFF_SECONDS = 0.5
MAX_BACKOFF_SECONDS = 5.0
# A waiter gives up this long after its queue deadline if no dispatcher has answered.
GIVE_UP_SECONDS = 15.0


class Busy(DomainError):
    """The tool is busy for this caller: HTTP 429 with Retry-After."""

    status = 429

    def __init__(self, code: str, retry_after: float):
        super().__init__(code)
        self.retry_after = max(1, round(retry_after))


@dataclass
class Turn:
    """A granted slot: the holder runs the call and says how it went."""

    id: int | None
    lane: str
    waited: float
    outcome: str = "ignore"
    rtt: float | None = None
    retry_after: float | None = None
    reason: str | None = None
    # False for multi-request work (a paged read): its duration says nothing about one request's latency.
    latency: bool = True

    def report(self, outcome: str, *, rtt=None, retry_after=None, reason=None, latency=True):
        self.outcome, self.rtt, self.retry_after, self.reason = outcome, rtt, retry_after, reason
        self.latency = latency


class RemoteError(Exception):
    """An edge executor could not reach or use the tool (same codes as the runtime's)."""

    def __init__(self, code: str, status, retry_after):
        super().__init__(code)
        self.code, self.status, self.retry_after = code, status, retry_after


def edge_of(source: dict) -> str | None:
    """The connection's edge (ADR 0011); "zone" is the name it had before (ADR 0010)."""
    settings = source.get("settings") or {}
    return (settings.get("edge") or settings.get("zone") or "").strip() or None


OPENAPI_NAME = "APIs registradas (OpenAPI)"


def host_key(kind: str, base_url: str) -> str:
    """The tool instance a limit applies to: host and base path (two Elasticsearch behind one
    proxy, or one per edge, are different tools)."""
    parts = urlsplit(base_url)
    path = parts.path.rstrip("/")
    return f"{kind}:{(parts.netloc or base_url).lower()}{path}"[:320]


_READ = object()


def _lane(agent: bool, lane: str | None) -> str:
    """Only lower: an agent is always "agente"; a person may ask for "dashboard" (ADR 0012)."""
    if agent:
        return "agente"
    if lane in (None, "analista"):
        return "analista"
    if lane != "dashboard":
        raise Invalid("invalid_lane")
    return lane


def _count(value) -> int | None:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


class ToolGateway:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,
        audit: Audit,
        manifests: dict[str, Manifest],
        *,
        runtime=None,
        clock=time.time,
    ):
        self.uow, self.repo, self.audit, self.manifests, self.runtime = uow, repo, audit, manifests, runtime
        self.clock = clock
        self.owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.queues: dict[str, FairQueue] = {}
        self.ceilings: dict[str, AdaptiveLimit] = {}
        self.events: dict[int, asyncio.Event] = {}
        self.answers: dict[int, asyncio.Event] = {}
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.task: asyncio.Task | None = None
        # Alert sources as connections: connection(actor, id, kind), connections(actor, kind),
        # system_connection(id) for edge executors.
        self.sources = None
        self.people = None  # identity directory, for who changed the limits
        # ADR 0011: the edges registry — central(key), seen(edge, executor).
        self.edges = None

    def zone(self, source: dict) -> str | None:
        """Where the call runs: None from the platform (no edge, or a central one), else the edge,
        whose executor takes it."""
        edge = edge_of(source)
        if edge is None or (self.edges is not None and self.edges.central(edge)):
            return None
        return edge

    # Limits -------------------------------------------------------------------------------

    def spec(self, kind: str) -> LimitSpec | None:
        if kind == OPENAPI_KIND:
            return OPENAPI_LIMITS
        manifest = self.manifests.get(kind)
        return manifest.limits if manifest is not None else None

    def effective(self, kind: str, stored=_READ) -> tuple[dict[str, int], bool]:
        """(values in force, observation mode); `stored` is the admin's row when the caller has it."""
        spec = self.spec(kind)
        stored = self.repo.limits(kind) if stored is _READ else stored
        return spec.effective((stored or {}).get("values")), bool((stored or {}).get("shadow"))

    # Taking a turn -------------------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def turn(
        self,
        *,
        kind: str,
        base_url: str,
        lane: str,
        team_id: int | None,
        subject: str,
        action: str,
        hold_seconds: float,
        detail: dict | None = None,
        write: bool = False,
        existing: int | None = None,
        approved_by: str | None = None,
    ):
        """Waits for a slot on the tool and holds it for the block; raises `Busy` when refused.

        `existing` is an approved write's own row: it joins the queue instead of a new one."""
        spec = self.spec(kind)
        if spec is None:
            # A connector without a limits block is not managed by the gateway.
            yield Turn(None, lane, 0.0)
            return
        if lane not in LANES:
            raise Invalid("invalid_lane")
        host = host_key(kind, base_url)
        values, _shadow = await asyncio.to_thread(self.effective, kind)
        if lane != "deteccao" and existing is None:
            queued = await asyncio.to_thread(self.repo.waiting_of, subject, host)
            if queued >= values["per_user"] * OUTSTANDING_FACTOR:
                raise Busy("tool_busy:too_many_waiting", REJECT_RETRY_SECONDS)
        now = self.clock()
        if existing is not None:
            if not await asyncio.to_thread(
                self.repo.requeue, existing, approved_by or subject, now, now + values["queue_wait_seconds"]
            ):
                raise Conflict("call_not_pending")
            call_id = existing
        else:
            call_id = await asyncio.to_thread(
                self.repo.enqueue,
                {
                    "kind": kind,
                    "host": host,
                    "action": action[:60],
                    "lane": lane,
                    "team_id": team_id,
                    "subject": subject[:256],
                    "created_at": now,
                    "deadline": now + values["queue_wait_seconds"],
                    "hold_seconds": float(hold_seconds),
                    "detail": detail,
                    "is_write": write,
                },
            )
        event = self.events[call_id] = asyncio.Event()
        self.wake.set()
        try:
            row = await self._granted(call_id, event)
        except asyncio.CancelledError:
            await asyncio.to_thread(self.repo.cancel, call_id)
            raise
        finally:
            self.events.pop(call_id, None)
        if row["status"] == "rejected":
            raise Busy(f"tool_busy:{row['reason'] or 'queue_timeout'}", row["retry_after"] or 10)
        if row["status"] != "running":
            raise Busy("tool_busy:cancelled", REJECT_RETRY_SECONDS)
        turn = Turn(call_id, lane, (row["granted_at"] or now) - now)
        started = self.clock()
        try:
            yield turn
        finally:
            took = self.clock() - started
            status = "failed" if turn.outcome == "drop" else "done"
            await asyncio.to_thread(
                self.repo.finish,
                call_id,
                {
                    "status": status,
                    "outcome": turn.outcome,
                    "rtt": turn.rtt
                    if turn.rtt is not None
                    else (took if turn.outcome == "ok" and turn.latency else None),
                    "retry_after": turn.retry_after,
                    "reason": turn.reason,
                },
            )
            self.wake.set()

    async def _granted(self, call_id: int, event: asyncio.Event) -> dict:
        while True:
            if self.task is None or self.task.done():
                await self.dispatch()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(event.wait(), POLL_SECONDS)
            row = await asyncio.to_thread(self.repo.call, call_id)
            if row is None:
                raise NotFound("tool_call_not_found")
            if row["status"] != "waiting":
                return row
            if self.clock() > row["deadline"] + GIVE_UP_SECONDS and await asyncio.to_thread(
                self.repo.cancel, call_id, "no_dispatcher"
            ):
                # Nobody is dispatching (or it keeps failing): the caller is told, never left hanging.
                raise Busy("tool_busy:no_dispatcher", REJECT_RETRY_SECONDS)
            event.clear()

    # Dispatching ---------------------------------------------------------------------------

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._loop())

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.task = None
        # Hand over at once instead of letting the next replica wait for the lease to lapse.
        await asyncio.to_thread(self.repo.release_dispatch, self.owner)

    async def _loop(self):
        while True:
            try:
                await self.dispatch()
            except Exception:  # noqa: BLE001 - the loop survives a bad cycle; the next one retries
                log.exception("platform_tool_dispatch_failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), IDLE_SECONDS)
            self.wake.clear()

    def _ceiling(self, host: str, kind: str, values: dict, stored: dict | None) -> AdaptiveLimit:
        spec = self.spec(kind)
        ceiling = values["concurrency"]
        floor = spec.ceiling_floor(ceiling)
        limit = self.ceilings.get(host)
        if limit is None:
            limit = AdaptiveLimit(
                ceiling,
                floor,
                limit=(stored or {}).get("current_limit"),
                long_rtt=(stored or {}).get("long_rtt"),
            )
            limit.paused_until = float((stored or {}).get("paused_until") or 0.0)
            self.ceilings[host] = limit
        elif limit.ceiling != ceiling or not spec.adaptive:
            limit.bounds(ceiling, floor)
        if not spec.adaptive:
            limit.limit = float(ceiling)
        return limit

    async def dispatch(self) -> None:
        """One cycle: feed finished calls to the ceilings, free lost slots, refuse stale waits, grant."""
        if self.lock.locked():
            return
        async with self.lock:
            now = self.clock()
            if not await asyncio.to_thread(self.repo.claim_dispatch, self.owner, now, DISPATCH_LEASE_SECONDS):
                return
            snap = await asyncio.to_thread(self.repo.snapshot)
            by_host: dict[str, list[dict]] = {}
            for row in snap["live"]:
                by_host.setdefault(row["host"], []).append(row)
            finished_by_host: dict[str, list[dict]] = {}
            for row in snap["finished"]:
                finished_by_host.setdefault(row["host"], []).append(row)
            grants, rejects, lost, sampled, hosts = [], [], [], [], []
            for host in set(by_host) | set(finished_by_host):
                rows = by_host.get(host, [])
                kind = (rows or finished_by_host[host])[0]["kind"]
                if self.spec(kind) is None:
                    continue
                values, shadow = self.effective(kind, snap["limits"].get(kind))
                ceiling = self._ceiling(host, kind, values, snap["hosts"].get(host))
                for done in finished_by_host.get(host, []):
                    ceiling.sample(
                        done["finished_at"] or now,
                        outcome=done["outcome"] or "ignore",
                        rtt=done["rtt"],
                        inflight=done["inflight"] or 1,
                        retry_after=done["retry_after"],
                    )
                    sampled.append(done["id"])
                running = []
                for row in rows:
                    if row["status"] != "running":
                        continue
                    if (row["lease_until"] or 0) < now:
                        lost.append(row["id"])
                    else:
                        running.append(row)
                waiting = [r for r in rows if r["status"] == "waiting"]
                fresh = []
                for row in waiting:
                    if row["deadline"] <= now and not shadow:
                        wait_more = (
                            ceiling.paused_until - now if ceiling.paused(now) else REJECT_RETRY_SECONDS
                        )
                        rejects.append((row["id"], "queue_timeout", max(1.0, wait_more)))
                    else:
                        fresh.append(row)
                calls = {r["id"]: r for r in fresh}
                as_call = lambda r: Call(  # noqa: E731
                    r["id"], r["lane"], r["team_id"], r["subject"], r["created_at"], bool(r["is_write"])
                )
                queue = self.queues.setdefault(host, FairQueue())
                free = 0 if ceiling.paused(now) else max(0, ceiling.slots - len(running))
                chosen = queue.pick(
                    [as_call(r) for r in fresh],
                    [as_call(r) for r in running],
                    free=free,
                    per_user=values["per_user"],
                    per_team=values["per_team"],
                    write_slots=self.spec(kind).writes_per_device,
                )
                inflight = len(running)
                for call_id in chosen:
                    inflight += 1
                    hold = calls[call_id]["hold_seconds"]
                    grants.append((call_id, now + hold + HOLD_MARGIN_SECONDS, inflight, False))
                if shadow:
                    # Observation: everyone runs now; who the limits would have held is marked.
                    for row in fresh:
                        # Writes keep the device's write slot even here: observing never risks a change.
                        if row["id"] not in chosen and not row["is_write"]:
                            inflight += 1
                            hold = row["hold_seconds"]
                            grants.append((row["id"], now + hold + HOLD_MARGIN_SECONDS, inflight, True))
                hosts.append(
                    {
                        "host": host,
                        "kind": kind,
                        "current_limit": ceiling.limit,
                        "long_rtt": ceiling.long_rtt,
                        "paused_until": ceiling.paused_until or None,
                    }
                )
            if not (grants or rejects or lost or sampled or hosts):
                return
            changed = await asyncio.to_thread(
                self.repo.apply,
                now=now,
                grants=grants,
                rejects=rejects,
                lost=lost,
                sampled=sampled,
                hosts=hosts,
            )
            for call_id in changed:
                event = self.events.get(call_id)
                if event is not None:
                    event.set()

    def prune(self) -> None:
        self.repo.prune(self.clock() - KEEP_SECONDS)

    # Actions -------------------------------------------------------------------------------

    def _action(self, kind: str, action_id: str):
        manifest = self.manifests.get(kind)
        if manifest is None or manifest.limits is None or action_id not in manifest.actions:
            raise NotFound("tool_action_not_found")
        return manifest, manifest.actions[action_id]

    async def call(
        self, actor: Actor, kind: str, action_id: str, body: dict, *, agent: bool, lane: str | None = None
    ) -> dict:
        """Runs a manifest action for a person (or their agent) on one of their team's connections.

        A write never runs here: it is recorded as waiting for a person's approval (the requester or an
        admin), which no model path can give. A read about a closed window may come from the cache."""
        manifest, action = self._action(kind, action_id)
        source, secrets = await asyncio.to_thread(self.sources.connection, actor, body.get("source_id"), kind)
        edge = edge_of(source)
        if edge and self.edges is not None and edge not in await asyncio.to_thread(self.edges.enabled):
            # The admin turned the edge off: its tools are not called, from here or by its executor.
            raise Invalid("edge_disabled")
        values, _ = await asyncio.to_thread(self.effective, kind)
        now = self.clock()
        params = action_rules.prepare(action, body.get("params") or {}, values, now)
        # The caller can only lower its own priority: an agent acting for a person queues as an agent,
        # a saved dashboard refreshing (ADR 0012) below the person asking now.
        lane = _lane(agent, lane)
        if action.write:
            call_id = await asyncio.to_thread(
                self.repo.enqueue,
                {
                    "kind": kind,
                    "host": host_key(kind, source["base_url"]),
                    "action": action_id[:60],
                    "lane": lane,
                    "team_id": source["team_id"],
                    "subject": actor.subject[:256],
                    "created_at": now,
                    "deadline": now,
                    "hold_seconds": timeout(manifest, action, values),
                    "is_write": True,
                    "request": {"source_id": source["id"], "params": params, "agent": agent},
                    "detail": {"source_id": source["id"], "source_name": source.get("name")},
                },
                "pending_approval",
            )
            await asyncio.to_thread(
                self.audit.record_now,
                actor.subject,
                "tool_write_requested",
                {"call_id": call_id, "kind": kind, "action": action_id, "params": params, "agent": agent},
            )
            return {"status": "pending_approval", "call_id": call_id, "lane": lane, "action": action.label}
        key = action_rules.cache_key(action, source["id"], params, now)
        if key is not None:
            hit = await asyncio.to_thread(self.repo.cached, key, now)
            if hit is not None:
                return {**hit, "cached": True, "lane": lane, "waited_ms": 0, "took_ms": 0, "attempts": 0}
        outcome = await self._run(actor.subject, manifest, action, source, secrets, params, values, lane)
        if key is not None and not outcome["partial"]:
            stored = {"result": outcome["result"], "partial": False}
            await asyncio.to_thread(
                self.repo.remember, key, kind, source["id"], stored, self.clock(), action.cache.ttl_seconds
            )
        return outcome

    async def _run(
        self,
        subject: str,
        manifest: Manifest,
        action,
        source: dict,
        secrets: dict,
        params: dict,
        values: dict,
        lane: str,
        *,
        existing: int | None = None,
        approved_by: str | None = None,
    ) -> dict:
        kind = manifest.id
        backpressure = manifest.limits.backpressure
        zone = self.zone(source)
        seconds = timeout(manifest, action, values)
        if action.then is not None:
            seconds += action.then.max_seconds
        retry_after = None
        # One key per approved change, the same through every attempt (and on the edge executor): a
        # write queued again after a 429/503 is replayed by a tool that honours Idempotency-Key.
        key = None
        if action.write and manifest.http.idempotency_header:
            key = (
                action_rules.idempotency_key(f"{kind}:{source['id']}:{existing}")
                if existing is not None
                else str(uuid.uuid4())
            )
        for attempt in range(ATTEMPTS):
            failure, outcome, pushed_back = None, None, False
            async with self.turn(
                kind=kind,
                base_url=source["base_url"],
                lane=lane,
                team_id=source["team_id"],
                subject=subject,
                action=action.id,
                hold_seconds=seconds,
                write=action.write,
                existing=existing if attempt == 0 else None,
                approved_by=approved_by,
                detail={"source_id": source["id"], "attempt": attempt + 1},
            ) as turn:
                started = self.clock()
                try:
                    if zone:
                        outcome = await self._remote(
                            turn.id, zone, kind, action.id, source, params, values, seconds, key
                        )
                    else:
                        outcome = await run_action(
                            self.runtime,
                            manifest,
                            action,
                            source["id"],
                            source["config"],
                            secrets,
                            params,
                            values,
                            idempotency_key=key,
                        )
                    turn.report("ok", rtt=self.clock() - started, latency=action.then is None)
                except ToolFailed as error:
                    # The tool answered and refused: the caller's mistake, not the tool's load.
                    turn.report("ignore", reason=error.code[:80])
                    failure = error
                except Exception as error:  # noqa: BLE001 - every failure is reported to the ceiling
                    code = getattr(error, "code", "unreachable")
                    status = getattr(error, "status", None)
                    # A write is repeated only when the tool says it did not take it (429/503): after a
                    # timeout its result is unknown, and a change is never sent twice blindly.
                    pushed_back = status in backpressure or (
                        not action.write and code in ("timeout", "unreachable", "executor_lost")
                    )
                    retry_after = getattr(error, "retry_after", None)
                    turn.report(
                        "drop" if pushed_back else "ignore", retry_after=retry_after, reason=code[:80]
                    )
                    failure = DomainError(f"tool_error:{code}", 502)
                waited = turn.waited
            if failure is None:
                return {
                    **outcome,
                    "lane": lane,
                    "waited_ms": round(waited * 1000),
                    "took_ms": round((turn.rtt or 0) * 1000),
                    "attempts": attempt + 1,
                    **({"call_id": turn.id} if action.write else {}),
                }
            if not pushed_back:
                raise failure
            if attempt + 1 < ATTEMPTS:
                # Back off with jitter before queueing again (what Elastic asks of clients on 429),
                # so a burst of retries does not hit the tool in the same instant.
                pause = retry_after if retry_after else BACKOFF_SECONDS * 2**attempt
                await asyncio.sleep(min(pause, MAX_BACKOFF_SECONDS) * random.uniform(0.5, 1.0))  # nosec B311
        raise Busy("tool_busy:backpressure", retry_after or REJECT_RETRY_SECONDS)

    # Several edges at once (ADR 0011) ----------------------------------------------------------

    async def call_edges(
        self, actor: Actor, kind: str, action_id: str, body: dict, *, agent: bool, lane: str | None = None
    ) -> dict:
        """The same read on the person's connections of several edges, in parallel, answered as one.

        Instead of one Elasticsearch searching the others (cross-cluster search from ZONE7), each
        edge's own tool is called through its own queue, limits and executor; an edge that is busy
        or fails does not hold the others (Elastic's `skip_unavailable`), and `_clusters` says, edge
        by edge, how it went — the same block a cross-cluster search answers with."""
        manifest, action = self._action(kind, action_id)
        if action.fanout is None:
            raise Invalid("fanout_not_supported")
        live = set(await asyncio.to_thread(self.edges.enabled)) if self.edges is not None else None
        by_edge: dict[str, dict] = {}
        for connection in sorted(
            await asyncio.to_thread(self.sources.connections, actor, kind), key=lambda c: c["id"]
        ):
            edge = edge_of(connection)
            if edge and edge not in by_edge and (live is None or edge in live):
                by_edge[edge] = connection
        wanted = body.get("edges")
        if wanted in (None, "todos") or wanted in (["todos"], []):
            chosen = sorted(by_edge)
        elif isinstance(wanted, list) and all(isinstance(e, str) for e in wanted):
            chosen = list(dict.fromkeys(e.strip().lower() for e in wanted))[:EDGES_AT_ONCE]
        else:
            raise Invalid("invalid_edges")
        if not chosen or not any(e in by_edge for e in chosen):
            raise Invalid("no_connection_on_edges")
        params = body.get("params") or {}
        values, _ = await asyncio.to_thread(self.effective, kind)
        size_param = next((p for p in action.params if p.max_guard), None)
        size = params.get(size_param.key) if size_param else None
        if size_param and not isinstance(size, int):
            size = size_param.default if isinstance(size_param.default, int) else 100
        size = min(size, values[size_param.max_guard]) if size_param else 100

        async def one(edge: str) -> tuple[str, dict]:
            if edge not in by_edge:
                return edge, {"status": "skipped", "error": "no_connection"}
            if self.edges is not None and not await asyncio.to_thread(self.edges.online, edge):
                # Elastic's skip_unavailable: an edge whose executor is gone does not hold the rest.
                return edge, {"status": "skipped", "error": "executor_offline"}
            started = self.clock()
            try:
                out = await self.call(
                    actor,
                    kind,
                    action_id,
                    {"source_id": by_edge[edge]["id"], "params": params},
                    agent=agent,
                    lane=lane,
                )
            except Busy as busy:
                return edge, {"status": "skipped", "error": busy.code, "retry_after": busy.retry_after}
            except DomainError as error:
                return edge, {"status": "failed", "error": error.code}
            took = round((self.clock() - started) * 1000)
            return edge, {**out, "status": "partial" if out.get("partial") else "successful", "took": took}

        answers = dict(await asyncio.gather(*(one(edge) for edge in chosen)))
        merged = action_rules.merge(
            action, {e: a for e, a in answers.items() if a["status"] in ("successful", "partial")}, size
        )
        statuses = [a["status"] for a in answers.values()]
        clusters = {
            "total": len(answers),
            **{state: statuses.count(state) for state in ("successful", "partial", "skipped", "failed")},
            "running": 0,
            "details": {
                edge: {
                    "status": a["status"],
                    "connection": by_edge[edge]["name"] if edge in by_edge else None,
                    "connection_id": by_edge[edge]["id"] if edge in by_edge else None,
                    "took": a.get("took"),
                    "waited_ms": a.get("waited_ms"),
                    "cached": bool(a.get("cached")),
                    "hits": len(pick(a.get("result") or {}, action.fanout.hits) or []),
                    "total": _count(pick(a.get("result") or {}, action.fanout.total)),
                    **({"error": a["error"]} if a.get("error") else {}),
                    **({"retry_after": a["retry_after"]} if a.get("retry_after") else {}),
                }
                for edge, a in answers.items()
            },
        }
        return {
            "result": merged,
            "partial": any(state != "successful" for state in statuses),
            "_clusters": clusters,
            "lane": _lane(agent, lane),
            "edges": chosen,
        }

    # Approvals of writes ----------------------------------------------------------------------

    def pending(self, actor: Actor) -> dict:
        rows = self.repo.pending(None if actor.admin else actor.subject)
        result = []
        for row in rows:
            manifest = self.manifests.get(row["kind"])
            action = manifest.actions.get(row["action"]) if manifest is not None else None
            result.append(
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "connector": manifest.name if manifest else row["kind"],
                    "action": row["action"],
                    "label": action.label if action else row["action"],
                    "description": action.description if action else None,
                    "params": (row["request"] or {}).get("params", {}),
                    "by_agent": bool((row["request"] or {}).get("agent")),
                    "connection": (row["detail"] or {}).get("source_name"),
                    "subject": row["subject"],
                    "person": self.people.view(row["subject"]) if self.people is not None else None,
                    "created_at": iso(row["created_at"]),
                }
            )
        return {"data": result}

    def call_state(self, call_id: int) -> dict | None:
        """A change's state for whoever asked for it (the Chat follows its own requests)."""
        row = self.repo.call(call_id)
        if row is None:
            return None
        return {
            "subject": row["subject"],
            "status": row["status"],
            "reason": row.get("reason"),
            "approved_by": row.get("approved_by"),
            "response": row.get("response"),
        }

    def _pending_row(self, actor: Actor, call_id: int, *, agent: bool) -> dict:
        if agent:
            # No model path approves a change (the same rule as workers.write and connector writes).
            raise Forbidden("agents_cannot_approve")
        row = self.repo.call(call_id)
        if row is None or row["status"] != "pending_approval":
            raise Conflict("call_not_pending")
        if row["subject"] != actor.subject and not actor.admin:
            raise Forbidden("not_your_call")
        return row

    async def approve(self, actor: Actor, call_id: int, *, agent: bool) -> dict:
        row = await asyncio.to_thread(self._pending_row, actor, call_id, agent=agent)
        manifest, action = self._action(row["kind"], row["action"])
        request = row["request"] or {}
        source, secrets = await asyncio.to_thread(
            self.sources.connection, actor, request.get("source_id"), row["kind"]
        )
        values, _ = await asyncio.to_thread(self.effective, row["kind"])
        await asyncio.to_thread(
            self.audit.record_now,
            actor.subject,
            "tool_write_approved",
            {
                "call_id": call_id,
                "kind": row["kind"],
                "action": row["action"],
                "requested_by": row["subject"],
            },
        )
        return await self._run(
            row["subject"],
            manifest,
            action,
            source,
            secrets,
            request.get("params") or {},
            values,
            row["lane"],
            existing=call_id,
            approved_by=actor.subject,
        )

    def reject(self, actor: Actor, call_id: int, *, agent: bool) -> dict:
        row = self._pending_row(actor, call_id, agent=agent)
        if not self.repo.deny(call_id, actor.subject):
            raise Conflict("call_not_pending")
        self.audit.record_now(
            actor.subject,
            "tool_write_rejected",
            {"call_id": call_id, "kind": row["kind"], "action": row["action"]},
        )
        return {"id": call_id, "status": "rejected"}

    # Edge executors ----------------------------------------------------------------------------

    async def _remote(
        self, call_id, zone, kind, action_id, source, params, values, seconds, key=None
    ) -> dict:
        """Hands the granted call to the zone's executor and waits for its answer (or its lease)."""
        if self.edges is not None and not await asyncio.to_thread(self.edges.online, zone):
            # Nobody serves the edge now: say so at once instead of waiting for the lease.
            raise RemoteError("executor_offline", None, None)
        event = self.answers[call_id] = asyncio.Event()
        try:
            await asyncio.to_thread(
                self.repo.set_request,
                call_id,
                {
                    "zone": zone,
                    "request": {
                        "kind": kind,
                        "action": action_id,
                        "source_id": source["id"],
                        "params": params,
                        "guards": values,
                        **({"idempotency_key": key} if key else {}),
                    },
                },
            )
            handed = self.clock()
            deadline = handed + seconds + HOLD_MARGIN_SECONDS
            while True:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(event.wait(), POLL_SECONDS)
                row = await asyncio.to_thread(self.repo.call, call_id)
                answer = (row or {}).get("response")
                if answer is not None:
                    break
                if row is None or row["status"] != "running" or self.clock() > deadline:
                    raise RemoteError("executor_lost", None, None)
                if (
                    row["claimed_by"] is None
                    and self.clock() > handed + CLAIM_SECONDS
                    and await asyncio.to_thread(self.repo.withdraw, call_id)
                ):
                    # The executor stopped asking for work: the call is taken back before any runs it.
                    raise RemoteError("executor_offline", None, None)
                event.clear()
        finally:
            self.answers.pop(call_id, None)
        if answer.get("ok"):
            return {"result": answer.get("result"), "partial": bool(answer.get("partial"))}
        if answer.get("tool_error"):
            raise ToolFailed(str(answer["tool_error"]))
        raise RemoteError(
            str(answer.get("code") or "unreachable"), answer.get("status"), answer.get("retry_after")
        )

    def executor_claim(self, zone: str, executor: str) -> dict | None:
        """The next call for an executor of the zone, with what it needs to run it (secrets included:
        the executor is the platform's own process in the tool's network, never a model or sandbox)."""
        if self.edges is not None:
            self.edges.seen(zone, executor)
        row = self.repo.claim_remote(zone, executor)
        if row is None:
            return None
        request = row["request"]
        source, secrets = self.sources.system_connection(request["source_id"])
        return {
            "call_id": row["id"],
            "kind": request["kind"],
            "action": request["action"],
            "source_id": request["source_id"],
            "config": source["config"],
            "secrets": secrets,
            "params": request["params"],
            "guards": request["guards"],
            "idempotency_key": request.get("idempotency_key"),
        }

    def executor_answer(self, zone: str, executor: str, call_id: int, answer: dict) -> bool:
        stored = self.repo.answer_remote(call_id, zone, executor, answer)
        event = self.answers.get(call_id)
        if stored and event is not None:
            event.set()
        return stored

    # What agents may call ----------------------------------------------------------------------

    def actions_for(self, actor: Actor, *, reads_only: bool = False) -> list[dict]:
        """Each action the person (or their agent) may call, with the connections they can use."""
        result = []
        for kind, manifest in self.manifests.items():
            if manifest.limits is None or not manifest.actions:
                continue
            connections = self.sources.connections(actor, kind)
            if not connections:
                continue
            live = set(self.edges.enabled()) if self.edges is not None else None
            reachable = sorted({e for e in map(edge_of, connections) if e and (live is None or e in live)})
            for action in manifest.actions.values():
                if reads_only and action.write:
                    continue
                result.append(
                    {
                        "kind": kind,
                        "connector": manifest.name,
                        **action.public(),
                        "connections": [
                            {"id": c["id"], "name": c["name"], "team_id": c["team_id"], "edge": edge_of(c)}
                            for c in connections
                        ],
                        # ADR 0011: where the action can run at once (`edges` instead of a connection).
                        "edges": reachable if action.fanout else [],
                    }
                )
        return result

    # Admin screen ----------------------------------------------------------------------------

    def _host_view(self, kind: str, host: str, rows: list[dict], stored: dict | None, values: dict) -> dict:
        now = self.clock()
        mine = [r for r in rows if r["host"] == host]
        waits = [
            r["granted_at"] - r["created_at"]
            for r in mine
            if r["granted_at"] is not None and r["status"] not in ("waiting",)
        ]
        ceiling = self.ceilings.get(host)
        current = ceiling.limit if ceiling is not None else (stored or {}).get("current_limit")
        paused = (ceiling.paused_until if ceiling is not None else (stored or {}).get("paused_until")) or 0
        finished = [r for r in mine if r["finished_at"] is not None]
        return {
            "host": host.split(":", 1)[1],
            "running": sum(r["status"] == "running" for r in mine),
            "waiting": sum(r["status"] == "waiting" for r in mine),
            "waiting_by_lane": {
                lane: sum(r["status"] == "waiting" and r["lane"] == lane for r in mine) for lane in LANES
            },
            "ceiling": values["concurrency"],
            "limit": max(1, int(current)) if current else values["concurrency"],
            "paused_until": iso(paused) if paused and paused > now else None,
            "hour": {
                "served": sum(r["status"] == "done" for r in finished),
                "pushed_back": sum(r["outcome"] == "drop" for r in finished),
                "refused": sum(r["status"] == "rejected" for r in finished),
                "would_wait": sum(bool(r["shadow"]) for r in mine),
                "wait_p50_ms": round(statistics.median(waits) * 1000) if waits else None,
            },
        }

    def view(self, kind: str) -> dict:
        manifest = self.manifests.get(kind)
        spec = self.spec(kind)
        stored = self.repo.limits(kind)
        values, shadow = self.effective(kind, stored)
        rows = self.repo.recent(kind, self.clock() - 3600)
        states = {h["host"]: h for h in self.repo.hosts(kind)}
        hosts = sorted({r["host"] for r in rows} | set(states))
        person = None
        if stored and stored.get("updated_by") and self.people is not None:
            person = self.people.view(stored["updated_by"])
        return {
            "kind": kind,
            "name": manifest.name if manifest is not None else OPENAPI_NAME,
            "spec": spec.public(),
            "values": values,
            "preset": (stored or {}).get("preset", "padrao"),
            "shadow": shadow,
            "version": (stored or {}).get("version", 0),
            "updated_by": (stored or {}).get("updated_by"),
            "updated_by_person": person,
            "updated_at": iso((stored or {}).get("updated_at")),
            "hosts": [self._host_view(kind, h, rows, states.get(h), values) for h in hosts],
        }

    def catalog(self, actor: Actor) -> dict:
        return {
            "can_manage": actor.admin,
            "lanes": list(LANES),
            "connectors": [
                *(self.view(kind) for kind, m in self.manifests.items() if m.limits is not None),
                self.view(OPENAPI_KIND),
            ],
        }

    def put(self, actor: Actor, kind: str, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_only")
        spec = self.spec(kind)
        if spec is None:
            raise NotFound("tool_limits_not_found")
        preset = body.get("preset") or "custom"
        if preset not in (*PRESETS, "custom"):
            raise Invalid("invalid_preset")
        values = spec.presets()[preset] if preset in PRESETS else spec.check(body.get("values") or {})
        before = self.repo.limits(kind)
        # Only what differs from the manifest's defaults is stored: a new manifest default applies itself.
        overrides = {k: v for k, v in values.items() if v != spec.defaults().get(k)}
        with self.uow.begin() as tx:
            self.repo.put_limits(
                tx,
                kind,
                body.get("version"),
                {
                    "preset": preset,
                    "values": overrides,
                    "shadow": bool(body.get("shadow")),
                    "updated_by": actor.subject,
                    "updated_at": time.time(),
                },
            )
            self.audit.record(
                tx,
                actor.subject,
                "tool_limits.updated",
                {
                    "kind": kind,
                    "preset": preset,
                    "shadow": bool(body.get("shadow")),
                    "before": self.effective(kind, before)[0],
                    "after": spec.effective(overrides),
                },
            )
        self.wake.set()
        return self.view(kind)
