"""SQL of the tool gateway (ADR 0010): the calls' queue, the admin's limits and each host's ceiling.

Every state change is a compare-and-set on the status, so a late holder can never finish a call the
dispatcher already declared lost, and two dispatchers can never grant the same call.
"""

from __future__ import annotations

import hashlib
import time

from sqlalchemy import and_, delete, func, insert, or_, select, update

from kubbiai.platform.integrations.adapters.tables import (
    tool_cache,
    tool_calls,
    tool_dispatch,
    tool_hosts,
    tool_limits,
)
from kubbiai.platform.shared.adapters.db import Database, Queries, upsert
from kubbiai.platform.shared.domain.errors import Conflict

LIVE = ("waiting", "running")
FINISHED = ("done", "failed")


class SqlToolGateway(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Calls -------------------------------------------------------------------------------

    def enqueue(self, values: dict, status: str = "waiting") -> int:
        with self.db.begin() as tx:
            return tx.execute(
                insert(tool_calls).values(
                    status=status, shadow=False, sampled=False, **{"is_write": False, **values}
                )
            ).inserted_primary_key[0]

    def requeue(self, call_id: int, approved_by: str, created_at: float, deadline: float) -> bool:
        """An approved write joins the queue (pending_approval → waiting), once."""
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.status == "pending_approval")
                    .values(
                        status="waiting", approved_by=approved_by, created_at=created_at, deadline=deadline
                    )
                ).rowcount
            )

    def deny(self, call_id: int, subject: str) -> bool:
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.status == "pending_approval")
                    .values(status="rejected", reason="denied", approved_by=subject, finished_at=time.time())
                ).rowcount
            )

    def pending(self, subject: str | None) -> list[dict]:
        query = select(tool_calls).where(tool_calls.c.status == "pending_approval")
        if subject is not None:
            query = query.where(tool_calls.c.subject == subject)
        return self._all(query.order_by(tool_calls.c.id.desc()).limit(100))

    def set_request(self, call_id: int, values: dict) -> None:
        with self.db.begin() as tx:
            tx.execute(update(tool_calls).where(tool_calls.c.id == call_id).values(**values))

    # Edge executors ------------------------------------------------------------------------

    def claim_remote(self, zone: str, executor: str) -> dict | None:
        """The oldest granted call of the zone that no executor took yet; taken by compare-and-set."""
        with self.db.begin() as tx:
            row = (
                tx.execute(
                    select(tool_calls)
                    .where(
                        tool_calls.c.zone == zone,
                        tool_calls.c.status == "running",
                        tool_calls.c.claimed_by.is_(None),
                        tool_calls.c.request.is_not(None),
                    )
                    .order_by(tool_calls.c.granted_at)
                    .limit(1)
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            taken = tx.execute(
                update(tool_calls)
                .where(tool_calls.c.id == row["id"], tool_calls.c.claimed_by.is_(None))
                .values(claimed_by=executor[:80])
            ).rowcount
            return dict(row) if taken else None

    def withdraw(self, call_id: int) -> bool:
        """Takes back a call no executor claimed yet (compare-and-set: one claimed meanwhile stays)."""
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.claimed_by.is_(None))
                    .values(request=None)
                ).rowcount
            )

    def answer_remote(self, call_id: int, zone: str, executor: str, response: dict) -> bool:
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(tool_calls)
                    .where(
                        tool_calls.c.id == call_id,
                        tool_calls.c.zone == zone,
                        tool_calls.c.claimed_by == executor[:80],
                        tool_calls.c.status == "running",
                        tool_calls.c.response.is_(None),
                    )
                    .values(response=response)
                ).rowcount
            )

    # Cache ---------------------------------------------------------------------------------

    @staticmethod
    def cache_id(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    def cached(self, key: str, now: float) -> dict | None:
        row = self._one(
            select(tool_cache.c.result).where(
                tool_cache.c.key == self.cache_id(key), tool_cache.c.expires_at > now
            )
        )
        return row["result"] if row else None

    def remember(self, key: str, kind: str, source_id: int, result: dict, now: float, ttl: float) -> None:
        with self.db.begin() as tx:
            upsert(
                tx,
                tool_cache,
                {
                    "key": self.cache_id(key),
                    "kind": kind,
                    "source_id": source_id,
                    "result": result,
                    "created_at": now,
                    "expires_at": now + ttl,
                },
                ["key"],
            )

    def call(self, call_id: int) -> dict | None:
        return self._one(select(tool_calls).where(tool_calls.c.id == call_id))

    def waiting_of(self, subject: str, host: str) -> int:
        with self.db.read() as c:
            return c.scalar(
                select(func.count())
                .select_from(tool_calls)
                .where(
                    tool_calls.c.subject == subject,
                    tool_calls.c.host == host,
                    tool_calls.c.status == "waiting",
                )
            )

    def finish(self, call_id: int, values: dict) -> bool:
        """Only a running call finishes: a call declared lost stays lost."""
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.status == "running")
                    .values(finished_at=time.time(), **values)
                ).rowcount
            )

    def cancel(self, call_id: int, reason: str = "caller_left") -> bool:
        with self.db.begin() as tx:
            return bool(
                tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.status == "waiting")
                    .values(status="cancelled", reason=reason, finished_at=time.time())
                ).rowcount
            )

    # Dispatcher --------------------------------------------------------------------------

    def claim_dispatch(self, owner: str, now: float, seconds: float) -> bool:
        """Whoever holds the lease dispatches; it renews it every cycle, others retry when it lapses."""
        with self.db.begin() as tx:
            if tx.execute(select(tool_dispatch.c.id).where(tool_dispatch.c.id == 1)).first() is None:
                upsert(tx, tool_dispatch, {"id": 1, "owner": None, "until": 0.0}, ["id"])
            return bool(
                tx.execute(
                    update(tool_dispatch)
                    .where(
                        tool_dispatch.c.id == 1,
                        or_(
                            tool_dispatch.c.owner == owner,
                            tool_dispatch.c.owner.is_(None),
                            tool_dispatch.c.until < now,
                        ),
                    )
                    .values(owner=owner, until=now + seconds)
                ).rowcount
            )

    def release_dispatch(self, owner: str) -> None:
        with self.db.begin() as tx:
            tx.execute(
                update(tool_dispatch)
                .where(tool_dispatch.c.id == 1, tool_dispatch.c.owner == owner)
                .values(owner=None, until=0.0)
            )

    def snapshot(self) -> dict:
        """What the dispatcher needs in one read: live calls, unsampled finished calls, ceilings, limits."""
        with self.db.read() as c:
            live_query = select(tool_calls).where(tool_calls.c.status.in_(LIVE))
            live = [dict(r) for r in c.execute(live_query).mappings()]
            finished = [
                dict(r)
                for r in c.execute(
                    select(tool_calls)
                    .where(tool_calls.c.status.in_(FINISHED), tool_calls.c.sampled.is_(False))
                    .order_by(tool_calls.c.finished_at)
                    .limit(2000)
                ).mappings()
            ]
            hosts = {r["host"]: dict(r) for r in c.execute(select(tool_hosts)).mappings()}
            limits = {r["kind"]: dict(r) for r in c.execute(select(tool_limits)).mappings()}
        return {"live": live, "finished": finished, "hosts": hosts, "limits": limits}

    def apply(
        self,
        *,
        now: float,
        grants: list[tuple[int, float, int, bool]],
        rejects: list[tuple[int, str, float]],
        lost: list[int],
        sampled: list[int],
        hosts: list[dict],
    ) -> list[int]:
        """One transaction for the cycle's decisions; returns the calls that actually changed."""
        changed: list[int] = []
        with self.db.begin() as tx:
            for call_id, lease_until, inflight, shadow in grants:
                if tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.status == "waiting")
                    .values(
                        status="running",
                        granted_at=now,
                        lease_until=lease_until,
                        inflight=inflight,
                        shadow=shadow,
                    )
                ).rowcount:
                    changed.append(call_id)
            for call_id, reason, retry_after in rejects:
                if tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id == call_id, tool_calls.c.status == "waiting")
                    .values(status="rejected", reason=reason, retry_after=retry_after, finished_at=now)
                ).rowcount:
                    changed.append(call_id)
            if lost:
                tx.execute(
                    update(tool_calls)
                    .where(tool_calls.c.id.in_(lost), tool_calls.c.status == "running")
                    .values(status="lost", reason="holder_gone", outcome="ignore", finished_at=now)
                )
            if sampled:
                tx.execute(update(tool_calls).where(tool_calls.c.id.in_(sampled)).values(sampled=True))
            for host in hosts:
                upsert(tx, tool_hosts, {**host, "updated_at": now}, ["host"])
        return changed

    def prune(self, before: float) -> None:
        with self.db.begin() as tx:
            tx.execute(delete(tool_cache).where(tool_cache.c.expires_at < time.time()))
            tx.execute(
                delete(tool_calls).where(tool_calls.c.status.notin_(LIVE), tool_calls.c.created_at < before)
            )

    # Limits ------------------------------------------------------------------------------

    def limits(self, kind: str) -> dict | None:
        return self._one(select(tool_limits).where(tool_limits.c.kind == kind))

    def all_limits(self) -> dict[str, dict]:
        return {r["kind"]: r for r in self._all(select(tool_limits))}

    def put_limits(self, tx, kind: str, expected: int | None, values: dict) -> int:
        current = tx.execute(select(tool_limits.c.version).where(tool_limits.c.kind == kind)).scalar()
        if current is None:
            if expected not in (None, 0):
                raise Conflict("version_conflict")
            tx.execute(insert(tool_limits).values(kind=kind, version=1, **values))
            return 1
        if expected is not None and expected != current:
            raise Conflict("version_conflict")
        tx.execute(
            update(tool_limits).where(tool_limits.c.kind == kind).values(version=current + 1, **values)
        )
        return current + 1

    # Screen ------------------------------------------------------------------------------

    def hosts(self, kind: str) -> list[dict]:
        return self._all(select(tool_hosts).where(tool_hosts.c.kind == kind))

    def recent(self, kind: str, since: float) -> list[dict]:
        """The connector's live calls and the ones that finished since `since` (the last hour)."""
        query = select(
            tool_calls.c.host,
            tool_calls.c.lane,
            tool_calls.c.status,
            tool_calls.c.outcome,
            tool_calls.c.shadow,
            tool_calls.c.created_at,
            tool_calls.c.granted_at,
            tool_calls.c.finished_at,
        ).where(
            tool_calls.c.kind == kind,
            or_(
                tool_calls.c.status.in_(LIVE),
                and_(tool_calls.c.finished_at.is_not(None), tool_calls.c.finished_at >= since),
            ),
        )
        return self._all(query)
