"""SQL of the alert sources (ADR 0009); the credential is Fernet-encrypted and never listed."""

from __future__ import annotations

import json
import time

from sqlalchemy import insert, select, update

from kubbiai.platform.integrations.adapters.tables import alert_sources
from kubbiai.platform.shared.adapters.db import Database, row

PUBLIC = [c for c in alert_sources.c if c.name != "secret"]


class SqlAlertSources:
    def __init__(self, db: Database):
        self.db = db

    def sources(self, team_ids=None) -> list[dict]:
        query = select(*PUBLIC, (alert_sources.c.secret.is_not(None)).label("has_secret")).order_by(
            alert_sources.c.id
        )
        query = query.where(alert_sources.c.archived_at.is_(None))
        if team_ids is not None:
            query = query.where(alert_sources.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def source(self, source_id: int, tx=None) -> dict | None:
        query = select(*PUBLIC, (alert_sources.c.secret.is_not(None)).label("has_secret")).where(
            alert_sources.c.id == source_id, alert_sources.c.archived_at.is_(None)
        )
        if tx is not None:
            return row(tx.execute(query).mappings().first())
        with self.db.read() as c:
            return row(c.execute(query).mappings().first())

    def add(self, tx, values: dict, secrets: dict, subject: str) -> int:
        now = time.time()
        return tx.execute(
            insert(alert_sources).values(
                **values,
                secret=self.db.encrypt(json.dumps(secrets)),
                created_by=subject,
                created_at=now,
                next_poll_at=now,
                last_count=0,
                total_count=0,
                version=1,
            )
        ).inserted_primary_key[0]

    def update(self, tx, source_id: int, values: dict, secrets: dict | None = None):
        changes = dict(values)
        if secrets is not None:
            changes["secret"] = self.db.encrypt(json.dumps(secrets))
        changes["version"] = alert_sources.c.version + 1
        tx.execute(update(alert_sources).where(alert_sources.c.id == source_id).values(**changes))

    def remove(self, tx, source_id: int) -> bool:
        """Archives the source and drops its credential (the row and its id stay, never reused)."""
        return bool(
            tx.execute(
                update(alert_sources)
                .where(alert_sources.c.id == source_id, alert_sources.c.archived_at.is_(None))
                .values(archived_at=time.time(), enabled=False, secret=None)
            ).rowcount
        )

    def secrets(self, source_id: int) -> dict:
        """The secret fields; an older row (a bare key) reads as nothing to use."""
        with self.db.read() as c:
            value = c.scalar(select(alert_sources.c.secret).where(alert_sources.c.id == source_id))
        if not value:
            return {}
        try:
            found = json.loads(self.db.decrypt(value))
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}

    def claim_due(self, now: float, every: float, limit: int = 20) -> list[dict]:
        """Sources due for a read, each claimed by moving its next read (one replica reads it)."""
        claimed = []
        with self.db.begin() as tx:
            due = tx.execute(
                select(*PUBLIC)
                .where(
                    alert_sources.c.enabled.is_(True),
                    alert_sources.c.archived_at.is_(None),
                    alert_sources.c.next_poll_at <= now,
                )
                .order_by(alert_sources.c.next_poll_at)
                .limit(limit)
            ).mappings()
            for found in [dict(r) for r in due]:
                moved = tx.execute(
                    update(alert_sources)
                    .where(
                        alert_sources.c.id == found["id"],
                        alert_sources.c.next_poll_at == found["next_poll_at"],
                    )
                    .values(next_poll_at=now + every)
                ).rowcount
                if moved:
                    claimed.append(found)
        return claimed

    def record_read(self, tx, source_id: int, *, cursors: dict, count: int, error: str | None, now: float):
        """The streams read move their cursors even when a later stream failed (no gap, no repeat)."""
        values = {
            "last_poll_at": now,
            "last_error": error,
            "last_count": count,
            "cursors": cursors,
            "total_count": alert_sources.c.total_count + count,
        }
        tx.execute(update(alert_sources).where(alert_sources.c.id == source_id).values(**values))
