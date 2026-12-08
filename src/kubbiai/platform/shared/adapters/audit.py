"""Audit trail (`platform_events`): every write records who did what; card events are its timeline."""

from __future__ import annotations

import time

from sqlalchemy import JSON, Column, Float, Integer, String, Table, insert, select

from kubbiai.platform.shared.adapters.db import Database, metadata

events = Table(
    "platform_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # The card the event belongs to, when it does (no foreign key: the audit outlives contexts).
    Column("card_id", Integer, index=True),
    Column("actor", String(300), nullable=False),
    Column("type", String(40), nullable=False),
    Column("data", JSON, nullable=False),
    Column("created_at", Float, nullable=False),
)


class SqlAudit:
    def __init__(self, db: Database):
        self.db = db

    def record(self, tx, actor: str, kind: str, data: dict, *, card_id=None):
        tx.execute(
            insert(events).values(card_id=card_id, actor=actor, type=kind, data=data, created_at=time.time())
        )

    def record_now(self, actor: str, kind: str, data: dict, *, card_id=None):
        with self.db.begin() as tx:
            self.record(tx, actor, kind, data, card_id=card_id)

    def timeline(self, card_id: int, limit=300) -> list[dict]:
        with self.db.read() as c:
            rows = c.execute(
                select(events).where(events.c.card_id == card_id).order_by(events.c.id.desc()).limit(limit)
            ).mappings()
            return [dict(r) for r in reversed(list(rows))]
