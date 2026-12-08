"""SQL of the saved dashboards (ADR 0012). Ciphertexts come in and go out as opaque text."""

from __future__ import annotations

from sqlalchemy import and_, delete, insert, or_, select, update

from kubbiai.platform.operations.adapters.tables import (
    dashboard_cache,
    dashboard_shares,
    dashboard_snapshots,
    dashboard_versions,
    dashboards,
)
from kubbiai.platform.shared.adapters.db import Database, Queries, upsert


class SqlDashboards(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Dashboards ------------------------------------------------------------------------------

    def add(self, tx, values: dict) -> None:
        tx.execute(insert(dashboards).values(**values))

    def get(self, dashboard_id: str, tx=None) -> dict | None:
        return self._one(select(dashboards).where(dashboards.c.id == dashboard_id), tx)

    def candidates(self, subject: str, team_ids: list[int], admin: bool) -> list[dict]:
        """What the list may show (the policy decides): the person's own, their teams', shared with
        them or with everyone. Admins see every saved one."""
        own = dashboards.c.created_by == subject
        shared = select(dashboard_shares.c.dashboard_id).where(
            or_(
                and_(dashboard_shares.c.kind == "pessoa", dashboard_shares.c.ref == subject),
                and_(
                    dashboard_shares.c.kind == "time", dashboard_shares.c.ref.in_([str(t) for t in team_ids])
                ),
            )
        )
        visible = or_(
            dashboards.c.org_view.is_(True),
            dashboards.c.team_id.in_(team_ids or [-1]),
            dashboards.c.id.in_(shared),
        )
        if admin:
            visible = dashboards.c.id.is_not(None)
        query = (
            select(dashboards)
            .where(dashboards.c.deleted_at.is_(None))
            .where(or_(own, and_(dashboards.c.expires_at.is_(None), visible)))
            .order_by(dashboards.c.updated_at.desc())
            .limit(500)
        )
        return self._all(query)

    def update(self, tx, dashboard_id: str, values: dict) -> None:
        tx.execute(update(dashboards).where(dashboards.c.id == dashboard_id).values(**values))

    def bump(self, tx, dashboard_id: str, expected: int, values: dict) -> bool:
        """Compare-and-set on the version: False when someone changed it in between."""
        done = tx.execute(
            update(dashboards)
            .where(dashboards.c.id == dashboard_id, dashboards.c.version == expected)
            .values(**values)
        )
        return bool(done.rowcount)

    # Versions -------------------------------------------------------------------------------

    def add_version(self, tx, values: dict) -> None:
        tx.execute(insert(dashboard_versions).values(**values))

    def versions(self, dashboard_id: str) -> list[dict]:
        return self._all(
            select(dashboard_versions)
            .where(dashboard_versions.c.dashboard_id == dashboard_id)
            .order_by(dashboard_versions.c.version.desc())
            .limit(200)
        )

    def version(self, dashboard_id: str, version: int) -> dict | None:
        return self._one(
            select(dashboard_versions).where(
                dashboard_versions.c.dashboard_id == dashboard_id, dashboard_versions.c.version == version
            )
        )

    # Shares ---------------------------------------------------------------------------------

    def shares(self, dashboard_id: str, tx=None) -> list[dict]:
        return self._all(
            select(dashboard_shares)
            .where(dashboard_shares.c.dashboard_id == dashboard_id)
            .order_by(dashboard_shares.c.kind, dashboard_shares.c.ref),
            tx,
        )

    def shares_of(self, dashboard_ids: list[str]) -> dict[str, list[dict]]:
        found: dict[str, list[dict]] = {}
        if not dashboard_ids:
            return found
        for share in self._all(
            select(dashboard_shares).where(dashboard_shares.c.dashboard_id.in_(dashboard_ids))
        ):
            found.setdefault(share["dashboard_id"], []).append(share)
        return found

    def set_shares(self, tx, dashboard_id: str, shares: list[dict]) -> None:
        tx.execute(delete(dashboard_shares).where(dashboard_shares.c.dashboard_id == dashboard_id))
        for share in shares:
            tx.execute(insert(dashboard_shares).values(dashboard_id=dashboard_id, **share))

    # Cache (ciphertexts) -------------------------------------------------------------------

    def cached(self, key: str, now: float) -> dict | None:
        return self._one(
            select(dashboard_cache).where(dashboard_cache.c.key == key, dashboard_cache.c.expires_at > now)
        )

    def remember(self, key: str, dashboard_id: str, payload: str, now: float, seconds: float) -> None:
        with self.db.begin() as tx:
            upsert(
                tx,
                dashboard_cache,
                {
                    "key": key,
                    "dashboard_id": dashboard_id,
                    "payload": payload,
                    "created_at": now,
                    "expires_at": now + seconds,
                },
                ["key"],
            )

    def forget(self, tx, dashboard_id: str) -> None:
        tx.execute(delete(dashboard_cache).where(dashboard_cache.c.dashboard_id == dashboard_id))

    # Snapshots (ciphertexts) ---------------------------------------------------------------

    def add_snapshot(self, tx, values: dict) -> None:
        tx.execute(insert(dashboard_snapshots).values(**values))

    def snapshot(self, snapshot_id: str) -> dict | None:
        return self._one(select(dashboard_snapshots).where(dashboard_snapshots.c.id == snapshot_id))

    def snapshots(self, dashboard_id: str | None = None) -> list[dict]:
        columns = [c for c in dashboard_snapshots.c if c.name != "payload"]
        query = select(*columns).order_by(dashboard_snapshots.c.created_at.desc()).limit(500)
        if dashboard_id is not None:
            query = query.where(dashboard_snapshots.c.dashboard_id == dashboard_id)
        return self._all(query)

    def delete_snapshot(self, tx, snapshot_id: str) -> None:
        tx.execute(delete(dashboard_snapshots).where(dashboard_snapshots.c.id == snapshot_id))

    # Housekeeping ---------------------------------------------------------------------------

    def prune(self, now: float, trash_seconds: float) -> int:
        """Expired temporaries, dashboards deleted long ago (with everything of theirs), expired
        snapshots and cache entries."""
        with self.db.begin() as tx:
            gone = [
                r[0]
                for r in tx.execute(
                    select(dashboards.c.id).where(
                        or_(
                            dashboards.c.expires_at <= now,
                            dashboards.c.deleted_at <= now - trash_seconds,
                        )
                    )
                )
            ]
            for table in (dashboard_versions, dashboard_shares, dashboard_snapshots, dashboard_cache):
                if gone:
                    tx.execute(delete(table).where(table.c.dashboard_id.in_(gone)))
            if gone:
                tx.execute(delete(dashboards).where(dashboards.c.id.in_(gone)))
            tx.execute(delete(dashboard_snapshots).where(dashboard_snapshots.c.expires_at <= now))
            tx.execute(delete(dashboard_cache).where(dashboard_cache.c.expires_at <= now))
        return len(gone)
