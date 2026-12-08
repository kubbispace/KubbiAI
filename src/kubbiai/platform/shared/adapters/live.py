"""Live feed: what the screens follow as it happens (ADR 0008), e.g. an item's conversation.

Each event is persisted with an increasing `id` (the sequence) under a topic such as `card:12`, in the
same transaction as the change it describes. A screen reads a snapshot that carries the last sequence
and then follows the topic from there (`after`): nothing between the two is lost, and an event seen
twice is dropped by its sequence. Waiters of this process wake as soon as the transaction commits;
other replicas see the row on their next short poll, so the feed needs no broker.
"""

from __future__ import annotations

import asyncio
import threading
import time

from sqlalchemy import JSON, Column, Float, Integer, String, Table, delete, func, select

from kubbiai.platform.shared.adapters.db import Database, metadata

live_events = Table(
    "platform_live_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("topic", String(64), nullable=False, index=True),
    Column("type", String(32), nullable=False),
    Column("data", JSON, nullable=False),
    Column("at", Float, nullable=False),
)

# Deltas of a finished turn are only replayed while someone may still be catching up.
KEEP_SECONDS = 24 * 3600
PAGE = 500


class LiveFeed:
    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.Lock()
        self._waiters: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}

    # Writing -----------------------------------------------------------------------------

    def append(self, tx, topic: str, kind: str, data: dict) -> int:
        """Inside the caller's transaction; the topic's waiters wake once it commits."""
        seq = tx.execute(
            live_events.insert().values(topic=topic, type=kind, data=data, at=time.time())
        ).inserted_primary_key[0]
        hooks = tx.info.setdefault("after_commit_hooks", [])
        hooks.append(lambda: self.wake(topic))
        return seq

    def publish(self, topic: str, kind: str, data: dict) -> int:
        with self.db.begin() as tx:
            return self.append(tx, topic, kind, data)

    def publish_many(self, topic: str, events: list[tuple[str, dict]]) -> int:
        """Several events in one transaction (a flush of coalesced deltas); returns the last sequence."""
        seq = 0
        with self.db.begin() as tx:
            for kind, data in events:
                seq = self.append(tx, topic, kind, data)
        return seq

    def prune(self, before: float | None = None) -> int:
        with self.db.begin() as tx:
            limit = before if before is not None else time.time() - KEEP_SECONDS
            return tx.execute(delete(live_events).where(live_events.c.at < limit)).rowcount or 0

    # Reading -----------------------------------------------------------------------------

    def since(self, topic: str, after: int, limit: int = PAGE) -> list[dict]:
        query = (
            select(live_events.c.id, live_events.c.type, live_events.c.data)
            .where(live_events.c.topic == topic, live_events.c.id > after)
            .order_by(live_events.c.id)
            .limit(limit)
        )
        with self.db.read() as c:
            return [{"seq": r.id, "type": r.type, "data": r.data} for r in c.execute(query)]

    def last(self, topic: str) -> int:
        with self.db.read() as c:
            value = c.execute(select(func.max(live_events.c.id)).where(live_events.c.topic == topic)).scalar()
        return int(value or 0)

    # Waiting -----------------------------------------------------------------------------

    def wake(self, topic: str):
        """Thread-safe: called after a commit, from whichever thread committed."""
        with self._lock:
            waiters = list(self._waiters.get(topic, ()))
        for loop, event in waiters:
            if not loop.is_closed():
                loop.call_soon_threadsafe(event.set)

    async def wait(self, topic: str, seconds: float) -> bool:
        """Until something is appended to the topic here, or `seconds` (the poll for other replicas)."""
        entry = (asyncio.get_running_loop(), asyncio.Event())
        with self._lock:
            self._waiters.setdefault(topic, set()).add(entry)
        try:
            async with asyncio.timeout(seconds):
                await entry[1].wait()
            return True
        except TimeoutError:
            return False
        finally:
            with self._lock:
                waiters = self._waiters.get(topic)
                if waiters is not None:
                    waiters.discard(entry)
                    if not waiters:
                        del self._waiters[topic]
