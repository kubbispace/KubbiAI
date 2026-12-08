"""SQL of the code runners and their jobs (ADR 0016)."""

from __future__ import annotations

from sqlalchemy import and_, delete, insert, or_, select, update

from kubbiai.platform.operations.adapters.tables import code_files, code_jobs, code_runners, code_settings
from kubbiai.platform.shared.adapters.db import Database, Queries


class SqlCode(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Runners -------------------------------------------------------------------------------

    def add_runner(self, tx, values: dict) -> int:
        return tx.execute(insert(code_runners).values(**values)).inserted_primary_key[0]

    def runner(self, runner_id: int, tx=None) -> dict | None:
        return self._one(select(code_runners).where(code_runners.c.id == runner_id), tx)

    def runner_by_token(self, token_hash: str) -> dict | None:
        return self._one(
            select(code_runners).where(
                code_runners.c.token_hash == token_hash, code_runners.c.revoked_at.is_(None)
            )
        )

    def runners(self, subject: str | None = None, kind: str | None = None) -> list[dict]:
        query = select(code_runners).where(code_runners.c.revoked_at.is_(None))
        if subject is not None:
            query = query.where(code_runners.c.subject == subject)
        if kind is not None:
            query = query.where(code_runners.c.kind == kind)
        return self._all(query.order_by(code_runners.c.id))

    def change_runner(self, tx, runner_id: int, values: dict) -> None:
        tx.execute(update(code_runners).where(code_runners.c.id == runner_id).values(**values))

    # Jobs ----------------------------------------------------------------------------------

    def add_job(self, tx, values: dict) -> int:
        return tx.execute(insert(code_jobs).values(**values)).inserted_primary_key[0]

    def job(self, job_id: int, tx=None) -> dict | None:
        return self._one(select(code_jobs).where(code_jobs.c.id == job_id), tx)

    def queued(self, tx, runner: dict) -> list[dict]:
        """The oldest waiting jobs this runner could take (the domain makes the last check)."""
        query = select(code_jobs).where(code_jobs.c.status == "queued")
        if runner["kind"] == "cluster":
            query = query.where(code_jobs.c.placement.in_(("auto", "cluster")))
        else:
            query = query.where(
                code_jobs.c.subject == runner["subject"], code_jobs.c.placement.in_(("auto", "local"))
            )
        return [dict(r) for r in tx.execute(query.order_by(code_jobs.c.id).limit(20)).mappings()]

    def take(self, tx, job_id: int, runner: dict, instance: str, now: float, lease_until: float) -> bool:
        """queued → running for this runner's process, once (two runners never take the same job)."""
        result = tx.execute(
            update(code_jobs)
            .where(code_jobs.c.id == job_id, code_jobs.c.status == "queued")
            .values(
                status="running",
                runner_id=runner["id"],
                runner_kind=runner["kind"],
                runner_instance=instance,
                claimed_at=now,
                lease_until=lease_until,
            )
        )
        return bool(result.rowcount)

    def finish(self, tx, job_id: int, runner_id: int | None, status: str, result: dict, now: float) -> bool:
        condition = [code_jobs.c.id == job_id, code_jobs.c.status.in_(("queued", "running"))]
        if runner_id is not None:
            condition.append(code_jobs.c.runner_id == runner_id)
        done = tx.execute(
            update(code_jobs)
            .where(and_(*condition))
            .values(status=status, result=result, finished_at=now, lease_until=None)
        )
        return bool(done.rowcount)

    def running_of(self, subject: str) -> int:
        rows = self._all(
            select(code_jobs.c.id).where(
                code_jobs.c.subject == subject, code_jobs.c.status.in_(("queued", "running"))
            )
        )
        return len(rows)

    def running_on(self, tx, runner_id: int, instance: str) -> int:
        rows = tx.execute(
            select(code_jobs.c.id).where(
                code_jobs.c.status == "running",
                code_jobs.c.runner_id == runner_id,
                code_jobs.c.runner_instance == instance,
            )
        ).all()
        return len(rows)

    def busy(self) -> list[dict]:
        return self._all(select(code_jobs).where(code_jobs.c.status == "running"))

    def stale(self, now: float, queue_before: float) -> list[dict]:
        """Jobs nobody took in time, and taken ones whose runner stopped answering."""
        return self._all(
            select(code_jobs).where(
                or_(
                    and_(code_jobs.c.status == "queued", code_jobs.c.created_at < queue_before),
                    and_(code_jobs.c.status == "running", code_jobs.c.lease_until < now),
                )
            )
        )

    # Files ---------------------------------------------------------------------------------

    def add_file(self, tx, values: dict) -> int:
        return tx.execute(insert(code_files).values(**values)).inserted_primary_key[0]

    def file(self, file_id: int) -> dict | None:
        return self._one(select(code_files).where(code_files.c.id == file_id))

    def prune_files(self, tx, before: float) -> int:
        return tx.execute(delete(code_files).where(code_files.c.created_at < before)).rowcount or 0

    # Settings ------------------------------------------------------------------------------

    def settings(self) -> dict:
        return {r["key"]: r["value"] for r in self._all(select(code_settings))}

    def put_setting(self, tx, key: str, value, subject: str, now: float) -> None:
        current = tx.execute(select(code_settings.c.key).where(code_settings.c.key == key)).first()
        values = {"value": value, "updated_by": subject, "updated_at": now}
        if current is None:
            tx.execute(insert(code_settings).values(key=key, **values))
        else:
            tx.execute(update(code_settings).where(code_settings.c.key == key).values(**values))
