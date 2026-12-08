"""SQL of the items opened by external alerts (ADR 0009): one reference per source and alert id, with
the alert's last seen state (version, OCSF status and severity) to tell an update from a repeat."""

from __future__ import annotations

import time

from sqlalchemy import delete, func, select, update

from kubbiai.platform.shared.adapters.db import Database, insert_new, row
from kubbiai.platform.work.adapters.tables import item_refs

VIEW = (
    "item_id",
    "source_kind",
    "source_name",
    "external_id",
    "url",
    "severity",
    "detected_at",
    "external_status",
)


class SqlItemRefs:
    def __init__(self, db: Database):
        self.db = db

    def find(self, source_id: int, external_id: str) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(
                    select(item_refs).where(
                        item_refs.c.source_id == source_id, item_refs.c.external_id == external_id
                    )
                )
                .mappings()
                .first()
            )

    def reserve(self, source: dict, alert: dict) -> int | None:
        """The reference of a new alert (its id), or None when another read already took it."""
        with self.db.begin() as tx:
            created = insert_new(
                tx,
                item_refs,
                {
                    "source_kind": source["kind"],
                    "source_id": source["source_id"],
                    "source_name": source["name"],
                    "external_id": alert["external_id"],
                    "url": alert.get("url"),
                    "severity": alert.get("severity"),
                    "detected_at": alert.get("detected_at"),
                    "created_at": time.time(),
                    **self._state(alert),
                },
                ["source_id", "external_id"],
            )
            if not created:
                return None
            return tx.scalar(
                select(item_refs.c.id).where(
                    item_refs.c.source_id == source["source_id"],
                    item_refs.c.external_id == alert["external_id"],
                )
            )

    @staticmethod
    def _state(alert: dict) -> dict:
        return {
            "version": alert.get("version"),
            "status_id": alert.get("status_id"),
            "severity_id": alert.get("severity_id"),
            "external_status": alert.get("status"),
            "updated_at": time.time(),
        }

    def attach(self, ref_id: int, item_id: int):
        with self.db.begin() as tx:
            tx.execute(update(item_refs).where(item_refs.c.id == ref_id).values(item_id=item_id))

    def release(self, ref_id: int):
        with self.db.begin() as tx:
            tx.execute(delete(item_refs).where(item_refs.c.id == ref_id, item_refs.c.item_id.is_(None)))

    def seen(self, ref_id: int, alert: dict):
        """The alert's new state (after the item followed it)."""
        values = {**self._state(alert), "severity": alert.get("severity")}
        if alert.get("url"):
            values["url"] = alert["url"]
        with self.db.begin() as tx:
            tx.execute(update(item_refs).where(item_refs.c.id == ref_id).values(**values))

    def of_items(self, item_ids) -> dict[int, dict]:
        ids = [i for i in item_ids if i is not None]
        if not ids:
            return {}
        with self.db.read() as c:
            rows = c.execute(select(*[item_refs.c[k] for k in VIEW]).where(item_refs.c.item_id.in_(ids)))
            return {r.item_id: dict(r._mapping) for r in rows}

    def opened(self, source_ids) -> dict[int, int]:
        ids = list(source_ids)
        if not ids:
            return {}
        with self.db.read() as c:
            rows = c.execute(
                select(item_refs.c.source_id, func.count())
                .where(item_refs.c.source_id.in_(ids), item_refs.c.item_id.is_not(None))
                .group_by(item_refs.c.source_id)
            )
            return {source_id: count for source_id, count in rows}
