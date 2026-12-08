"""Transactional outbox: events written with the change, consumed later with a lease.

`publish` inserts the event in the caller's transaction, so a reaction exists only if the change
committed. The consumer claims pending events by compare-and-set on the lease (safe across
replicas on SQLite and PostgreSQL), runs the single handler registered for the type and marks the
event processed. A handler that writes to the database marks the event inside its own transaction
(`done`), so its effect and the "processed" mark commit together: a replay after a crash finds the
event already processed. Failures back off and give up after `MAX_ATTEMPTS`.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import JSON, Column, Float, Integer, String, Table, func, insert, or_, select, update

from kubbiai.errors import reason
from kubbiai.platform.shared.adapters.db import Database, metadata
from kubbiai.platform.shared.domain.errors import Conflict
from kubbiai.platform.shared.domain.events import DomainEvent

log = logging.getLogger("kubbiai.platform")
LEASE_SECONDS = 120
MAX_ATTEMPTS = 8
BATCH = 50

outbox = Table(
    "platform_outbox",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("type", String(60), nullable=False, index=True),
    Column("payload", JSON, nullable=False),
    Column("status", String(10), nullable=False, index=True),
    Column("attempts", Integer, nullable=False, default=0),
    Column("available_at", Float, nullable=False),
    Column("lease_owner", String(40)),
    Column("leased_until", Float),
    Column("error", String(300)),
    Column("created_at", Float, nullable=False),
    Column("processed_at", Float),
)


@dataclass(frozen=True)
class OutboxEvent:
    id: int
    type: str
    data: dict


Handler = Callable[[OutboxEvent], Awaitable[None]]


class SqlOutbox:
    """Writer side (the `Outbox` port) and the processed mark used by handlers."""

    def __init__(self, db: Database):
        self.db = db
        self.owner = "w-" + secrets.token_hex(8)

    def publish(self, tx, event: DomainEvent):
        now = time.time()
        tx.execute(
            insert(outbox).values(
                type=event.type,
                payload=event.data,
                status="pending",
                attempts=0,
                available_at=now,
                created_at=now,
            )
        )
        tx.info["outbox_published"] = True

    def done(self, tx, event: OutboxEvent):
        """Marks the event processed in the handler's transaction; fails if the lease was lost."""
        changed = tx.execute(
            update(outbox)
            .where(outbox.c.id == event.id, outbox.c.status == "pending", outbox.c.lease_owner == self.owner)
            .values(status="processed", processed_at=time.time(), leased_until=None)
        ).rowcount
        if not changed:
            raise Conflict("outbox_lease_lost")

    def pending(self) -> int:
        with self.db.read() as c:
            return c.scalar(select(func.count()).select_from(outbox).where(outbox.c.status == "pending"))


class OutboxConsumer:
    def __init__(self, db: Database, writer: SqlOutbox):
        self.db, self.writer = db, writer
        self.handlers: dict[str, Handler] = {}
        self.wakeup: asyncio.Event | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.lock: asyncio.Lock | None = None
        db.after_commit(self.wake)

    def register(self, kind: str, handler: Handler):
        if kind in self.handlers:
            raise ValueError("one_handler_per_event_type")
        self.handlers[kind] = handler

    def start(self):
        self.loop = asyncio.get_running_loop()
        self.wakeup, self.lock = asyncio.Event(), asyncio.Lock()
        self.wakeup.set()  # events left pending by a previous process

    def wake(self):
        """Thread-safe: called after a commit that published events."""
        if self.loop is not None and self.wakeup is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.wakeup.set)

    def _claim(self) -> list[OutboxEvent]:
        now = time.time()
        claimed = []
        with self.db.begin() as tx:
            candidates = tx.execute(
                select(outbox.c.id, outbox.c.type, outbox.c.payload)
                .where(
                    outbox.c.status == "pending",
                    outbox.c.available_at <= now,
                    or_(outbox.c.leased_until.is_(None), outbox.c.leased_until < now),
                )
                .order_by(outbox.c.id)
                .limit(BATCH)
            ).all()
            for item in candidates:
                taken = tx.execute(
                    update(outbox)
                    .where(
                        outbox.c.id == item.id,
                        outbox.c.status == "pending",
                        or_(outbox.c.leased_until.is_(None), outbox.c.leased_until < now),
                    )
                    .values(lease_owner=self.writer.owner, leased_until=now + LEASE_SECONDS)
                ).rowcount
                if taken:
                    claimed.append(OutboxEvent(item.id, item.type, item.payload))
        return claimed

    def _finish(self, event: OutboxEvent, error: str | None):
        now = time.time()
        with self.db.begin() as tx:
            current = tx.execute(
                select(outbox.c.attempts, outbox.c.status).where(
                    outbox.c.id == event.id, outbox.c.lease_owner == self.writer.owner
                )
            ).first()
            if current is None or current.status != "pending":
                return
            if error is None:
                values = {"status": "processed", "processed_at": now, "leased_until": None}
            else:
                attempts = current.attempts + 1
                values = {
                    "attempts": attempts,
                    "error": error[:300],
                    "leased_until": None,
                    "available_at": now + min(300, 2**attempts),
                    **({"status": "failed", "processed_at": now} if attempts >= MAX_ATTEMPTS else {}),
                }
            tx.execute(update(outbox).where(outbox.c.id == event.id).values(**values))

    async def drain(self) -> int:
        """Processes every event that is due; returns how many were handled."""
        handled = 0
        async with self.lock:
            while batch := await asyncio.to_thread(self._claim):
                for event in batch:
                    handler = self.handlers.get(event.type)
                    error = None
                    if handler is not None:
                        try:
                            await handler(event)
                        except Exception as failure:  # noqa: BLE001 - recorded and retried with backoff
                            error = getattr(failure, "code", None) or reason(failure)
                            log.warning("platform_outbox_failed type=%s reason=%s", event.type, error)
                    await asyncio.to_thread(self._finish, event, error)
                    handled += 1
        return handled

    async def run(self, idle_seconds: float = 2.0):
        while True:
            try:
                await asyncio.wait_for(self.wakeup.wait(), idle_seconds)
            except TimeoutError:
                pass
            self.wakeup.clear()
            try:
                await self.drain()
            except Exception as error:  # noqa: BLE001 - the consumer outlives one failed batch
                log.error("platform_outbox_batch_failed reason=%s", reason(error))
