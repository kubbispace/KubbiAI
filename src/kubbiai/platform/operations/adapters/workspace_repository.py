"""SQL of task workspaces (docs/task-workspaces.md): workspaces per agent turn and their tool calls."""

from __future__ import annotations

import time

from sqlalchemy import insert, select, update

from kubbiai.platform.operations.adapters.tables import code_runners, workspace_calls, workspaces
from kubbiai.platform.shared.adapters.db import Database, Queries


class SqlWorkspaces(Queries):
    def __init__(self, db: Database):
        self.db = db

    def workspace(self, workspace_id: int, tx=None) -> dict | None:
        return self._one(select(workspaces).where(workspaces.c.id == workspace_id), tx)

    def insert(self, tx, values: dict) -> int:
        return tx.execute(insert(workspaces).values(**values)).inserted_primary_key[0]

    def change(self, tx, workspace_id: int, values: dict, *, expected: tuple | None = None) -> bool:
        """Compare-and-set on the state when `expected` is given (two runners never take one)."""
        query = update(workspaces).where(workspaces.c.id == workspace_id)
        if expected is not None:
            query = query.where(workspaces.c.state.in_(expected))
        return bool(tx.execute(query.values(**values)).rowcount)

    def requested(self, tx, limit: int = 10) -> list[dict]:
        return self._all(
            select(workspaces)
            .where(workspaces.c.state == "requested")
            .order_by(workspaces.c.id)
            .limit(limit),
            tx,
        )

    def live(self) -> list[dict]:
        return self._all(
            select(workspaces).where(workspaces.c.state.in_(("requested", "preparing", "ready", "closing")))
        )

    def owned(self, runner_id: int) -> list[dict]:
        return self._all(
            select(workspaces.c.id, workspaces.c.state).where(
                workspaces.c.runner_id == runner_id,
                workspaces.c.state.in_(("preparing", "ready", "closing")),
            )
        )

    def last_for_repo(self, repo: str) -> dict | None:
        return self._one(
            select(workspaces).where(workspaces.c.repo == repo).order_by(workspaces.c.id.desc()).limit(1)
        )

    # Runners that serve workspaces ---------------------------------------------------------

    def seen(self, tx, runner_id: int, now: float):
        tx.execute(update(code_runners).where(code_runners.c.id == runner_id).values(workspaces_seen=now))

    def capable(self, since: float) -> bool:
        return (
            self._one(
                select(code_runners.c.id)
                .where(
                    code_runners.c.kind == "cluster",
                    code_runners.c.revoked_at.is_(None),
                    code_runners.c.workspaces_seen >= since,
                )
                .limit(1)
            )
            is not None
        )

    # Calls ---------------------------------------------------------------------------------

    def call(self, call_id: int, tx=None) -> dict | None:
        return self._one(select(workspace_calls).where(workspace_calls.c.id == call_id), tx)

    def insert_call(self, tx, workspace_id: int, tool: str, args: dict) -> int:
        return tx.execute(
            insert(workspace_calls).values(
                workspace_id=workspace_id, tool=tool, args=args, status="queued", created_at=time.time()
            )
        ).inserted_primary_key[0]

    def next_call(self, tx, workspace_id: int) -> dict | None:
        return self._one(
            select(workspace_calls)
            .where(workspace_calls.c.workspace_id == workspace_id, workspace_calls.c.status == "queued")
            .order_by(workspace_calls.c.id)
            .limit(1),
            tx,
        )

    def take_call(self, tx, call_id: int, lease_until: float) -> bool:
        return bool(
            tx.execute(
                update(workspace_calls)
                .where(workspace_calls.c.id == call_id, workspace_calls.c.status == "queued")
                .values(status="running", lease_until=lease_until)
            ).rowcount
        )

    def finish_call(self, tx, call_id: int, status: str, result: dict) -> bool:
        return bool(
            tx.execute(
                update(workspace_calls)
                .where(workspace_calls.c.id == call_id, workspace_calls.c.status.in_(("queued", "running")))
                .values(status=status, result=result, finished_at=time.time())
            ).rowcount
        )

    def fail_open_calls(self, tx, workspace_id: int, reason: str):
        tx.execute(
            update(workspace_calls)
            .where(
                workspace_calls.c.workspace_id == workspace_id,
                workspace_calls.c.status.in_(("queued", "running")),
            )
            .values(status="failed", result={"error": reason}, finished_at=time.time())
        )

    def expired_calls(self, now: float) -> list[dict]:
        return self._all(
            select(workspace_calls).where(
                workspace_calls.c.status == "running", workspace_calls.c.lease_until < now
            )
        )
