"""SQL of an item's conversation messages (ADR 0008)."""

from __future__ import annotations

import time

from sqlalchemy import Integer, func, insert, or_, select, update

from kubbiai.platform.shared.adapters.db import Database, row
from kubbiai.platform.work.adapters.tables import card_messages, cards

BODY_CHARS = 8_000


class SqlConversation:
    def __init__(self, db: Database):
        self.db = db

    def add(self, tx, card_id: int, author: str, body: str, status: str) -> dict:
        now = time.time()
        values = {
            "card_id": card_id,
            "author": author,
            "body": body[:BODY_CHARS],
            "status": status,
            "created_at": now,
            "sent_at": now if status == "sent" else None,
        }
        message_id = tx.execute(insert(card_messages).values(**values)).inserted_primary_key[0]
        return {"id": message_id, **values}

    def message(self, tx, message_id: int) -> dict | None:
        return row(
            tx.execute(select(card_messages).where(card_messages.c.id == message_id)).mappings().first()
        )

    def messages(self, card_id: int, tx=None) -> list[dict]:
        query = select(card_messages).where(card_messages.c.card_id == card_id).order_by(card_messages.c.id)
        if tx is not None:
            return [dict(r) for r in tx.execute(query).mappings()]
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def queued(self, tx, card_id: int) -> list[dict]:
        query = (
            select(card_messages)
            .where(card_messages.c.card_id == card_id, card_messages.c.status == "queued")
            .order_by(card_messages.c.id)
        )
        return [dict(r) for r in tx.execute(query).mappings()]

    def hand_over(self, tx, message_ids: list[int]) -> list[int]:
        """Queued messages sent to the turn about to start (its input lists them); the ids it took."""
        taken = []
        for message_id in message_ids:
            changed = tx.execute(
                update(card_messages)
                .where(card_messages.c.id == message_id, card_messages.c.status == "queued")
                .values(status="sent", sent_at=time.time())
            ).rowcount
            if changed:
                taken.append(message_id)
        return taken

    def cancel(self, tx, message_id: int) -> bool:
        return bool(
            tx.execute(
                update(card_messages)
                .where(card_messages.c.id == message_id, card_messages.c.status == "queued")
                .values(status="cancelled")
            ).rowcount
        )

    def recent(self, team_ids, subject: str, *, mine: bool, limit: int = 30) -> list[dict]:
        """Items on the AI pipeline the person sees, latest activity first, with their last message.

        `team_ids` None means every team (an admin); `mine` keeps the ones the person asked for or
        wrote in."""
        last = (
            select(
                card_messages.c.card_id,
                func.max(card_messages.c.id).label("last_id"),
                func.max(card_messages.c.created_at).label("last_at"),
                func.count().label("messages"),
                func.sum((card_messages.c.author == subject).cast(Integer)).label("mine"),
            )
            .where(card_messages.c.status == "sent")
            .group_by(card_messages.c.card_id)
            .subquery()
        )
        activity = func.coalesce(last.c.last_at, cards.c.updated_at)
        query = (
            select(
                cards.c.id,
                cards.c.key,
                cards.c.title,
                cards.c.team_id,
                cards.c.stage,
                cards.c.status_detail,
                cards.c.requester,
                cards.c.updated_at,
                last.c.last_id,
                last.c.messages,
                last.c.mine,
                activity.label("activity"),
            )
            .select_from(cards.outerjoin(last, last.c.card_id == cards.c.id))
            .where(cards.c.pipeline.is_(True))
        )
        if team_ids is not None:
            query = query.where(or_(cards.c.team_id.in_(list(team_ids)), cards.c.requester == subject))
        if mine:
            query = query.where(or_(cards.c.requester == subject, last.c.mine > 0))
        with self.db.read() as c:
            rows = [dict(r) for r in c.execute(query.order_by(activity.desc()).limit(limit)).mappings()]
            ids = [r["last_id"] for r in rows if r["last_id"]]
            bodies = {
                m["id"]: m
                for m in c.execute(
                    select(card_messages.c.id, card_messages.c.author, card_messages.c.body).where(
                        card_messages.c.id.in_(ids)
                    )
                ).mappings()
            }
        for r in rows:
            r["last_message"] = dict(bodies[r["last_id"]]) if r["last_id"] in bodies else None
        return rows
