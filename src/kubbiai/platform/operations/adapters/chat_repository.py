"""SQL of the Chat (ADR 0015): conversations, their messages and their tool steps."""

from __future__ import annotations

from sqlalchemy import and_, insert, select, update

from kubbiai.platform.operations.adapters.tables import chat_messages, chat_sessions, chat_steps
from kubbiai.platform.shared.adapters.db import Database, Queries


class SqlChats(Queries):
    def __init__(self, db: Database):
        self.db = db

    # Sessions ------------------------------------------------------------------------------

    def add(self, tx, values: dict) -> None:
        tx.execute(insert(chat_sessions).values(**values))

    def session(self, session_id: str, tx=None) -> dict | None:
        return self._one(select(chat_sessions).where(chat_sessions.c.id == session_id), tx)

    def sessions(self, subject: str, limit: int) -> list[dict]:
        return self._all(
            select(chat_sessions)
            .where(chat_sessions.c.subject == subject)
            .order_by(chat_sessions.c.updated_at.desc())
            .limit(limit)
        )

    def change(self, tx, session_id: str, values: dict) -> None:
        tx.execute(update(chat_sessions).where(chat_sessions.c.id == session_id).values(**values))

    def start_turn(self, tx, session_id: str, now: float, values: dict) -> bool:
        """Idle (or failed) → running, once: two prompts at the same time start one turn."""
        result = tx.execute(
            update(chat_sessions)
            .where(chat_sessions.c.id == session_id, chat_sessions.c.status != "running")
            .values(status="running", turn_started_at=now, cancel=False, updated_at=now, **values)
        )
        return bool(result.rowcount)

    def running(self) -> list[dict]:
        return self._all(select(chat_sessions).where(chat_sessions.c.status == "running"))

    def cancel_requested(self, session_id: str) -> bool:
        found = self._one(select(chat_sessions.c.cancel).where(chat_sessions.c.id == session_id))
        return bool(found and found["cancel"])

    # Messages ------------------------------------------------------------------------------

    def add_message(self, tx, values: dict) -> int:
        return tx.execute(insert(chat_messages).values(**values)).inserted_primary_key[0]

    def messages(self, session_id: str, tx=None) -> list[dict]:
        return self._all(
            select(chat_messages)
            .where(chat_messages.c.session_id == session_id)
            .order_by(chat_messages.c.id),
            tx,
        )

    def message_count(self, session_id: str, tx=None) -> int:
        return len(self.messages(session_id, tx))

    def by_request(self, session_id: str, request_id: str, tx=None) -> dict | None:
        return self._one(
            select(chat_messages).where(
                and_(chat_messages.c.session_id == session_id, chat_messages.c.request_id == request_id)
            ),
            tx,
        )

    # Steps ---------------------------------------------------------------------------------

    def add_step(self, tx, values: dict) -> int:
        return tx.execute(insert(chat_steps).values(**values)).inserted_primary_key[0]

    def finish_step(self, tx, step_id: int, values: dict) -> None:
        tx.execute(update(chat_steps).where(chat_steps.c.id == step_id).values(**values))

    def steps(self, session_id: str) -> list[dict]:
        return self._all(
            select(chat_steps).where(chat_steps.c.session_id == session_id).order_by(chat_steps.c.id)
        )

    def close_running_steps(self, tx, session_id: str) -> None:
        tx.execute(
            update(chat_steps)
            .where(chat_steps.c.session_id == session_id, chat_steps.c.status == "running")
            .values(status="error", output="interrompido")
        )
