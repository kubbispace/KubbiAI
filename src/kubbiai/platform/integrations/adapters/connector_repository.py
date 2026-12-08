"""SQL for connectors, credentials (Fernet-encrypted) and connector calls."""

from __future__ import annotations

import time

from sqlalchemy import and_, delete, insert, or_, select, update

from kubbiai.platform.integrations.adapters.tables import (
    TEAM_CREDENTIAL,
    connector_calls,
    connectors,
    credentials,
)
from kubbiai.platform.shared.adapters.db import Database, row


class SqlConnectorRepository:
    def __init__(self, db: Database):
        self.db = db

    def connectors_for(self, subject, admin, team_ids) -> list[dict]:
        query = select(connectors).order_by(connectors.c.name)
        if not admin:
            query = query.where(
                or_(
                    connectors.c.owner == subject,
                    connectors.c.team_id.in_(list(team_ids)),
                    connectors.c.published.is_(True),
                )
            )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def connector(self, connector_id) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(connectors).where(connectors.c.id == connector_id)).mappings().first()
            )

    def add_connector(self, tx, values: dict, owner: str) -> int:
        return tx.execute(
            insert(connectors).values(**values, owner=owner, created_at=time.time())
        ).inserted_primary_key[0]

    def update_spec(self, tx, connector_id: int, spec: str):
        tx.execute(update(connectors).where(connectors.c.id == connector_id).values(spec=spec))

    def update_connector(self, tx, connector_id: int, values: dict):
        tx.execute(update(connectors).where(connectors.c.id == connector_id).values(**values))

    def delete_credentials(self, tx, connector_id: int) -> int:
        return tx.execute(delete(credentials).where(credentials.c.connector_id == connector_id)).rowcount

    def delete_connector(self, tx, connector_id: int):
        """The connector with its keys and its call history (the audit log keeps who did what)."""
        tx.execute(delete(connector_calls).where(connector_calls.c.connector_id == connector_id))
        self.delete_credentials(tx, connector_id)
        tx.execute(delete(connectors).where(connectors.c.id == connector_id))

    def credential_status(self, connector_id, subject) -> list[dict]:
        with self.db.read() as c:
            rows = c.execute(
                select(credentials.c.scope, credentials.c.subject).where(
                    credentials.c.connector_id == connector_id,
                    or_(
                        and_(credentials.c.scope == "user", credentials.c.subject == subject),
                        credentials.c.scope == "team",
                    ),
                )
            ).all()
        return [
            {"scope": scope, "subject": owner if scope == "user" else None, "configured": True}
            for scope, owner in rows
        ]

    def _where(self, connector_id, scope, subject):
        owner = subject if scope == "user" else TEAM_CREDENTIAL
        return (
            credentials.c.connector_id == connector_id,
            credentials.c.scope == scope,
            credentials.c.subject == owner,
        )

    def put_credential(self, tx, connector_id, scope, subject, value: str):
        tx.execute(delete(credentials).where(*self._where(connector_id, scope, subject)))
        tx.execute(
            insert(credentials).values(
                connector_id=connector_id,
                scope=scope,
                subject=subject if scope == "user" else TEAM_CREDENTIAL,
                secret=self.db.encrypt(value),
                updated_at=time.time(),
            )
        )

    def delete_credential(self, tx, connector_id, scope, subject) -> bool:
        return bool(
            tx.execute(delete(credentials).where(*self._where(connector_id, scope, subject))).rowcount
        )

    def secret(self, connector_id, scope, subject) -> str | None:
        with self.db.read() as c:
            value = c.scalar(select(credentials.c.secret).where(*self._where(connector_id, scope, subject)))
        return self.db.decrypt(value) if value else None

    def add_call(self, tx, values: dict) -> int:
        return tx.execute(
            insert(connector_calls).values(**values, created_at=time.time())
        ).inserted_primary_key[0]

    def call(self, call_id) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(connector_calls).where(connector_calls.c.id == call_id)).mappings().first()
            )

    def calls(self, connector_id, subject=None, limit=100) -> list[dict]:
        query = (
            select(connector_calls)
            .where(connector_calls.c.connector_id == connector_id)
            .order_by(connector_calls.c.id.desc())
            .limit(limit)
        )
        if subject is not None:
            query = query.where(connector_calls.c.subject == subject)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def pending_calls(self, subject: str | None = None, limit: int = 100) -> list[dict]:
        query = (
            select(connector_calls)
            .where(connector_calls.c.status == "pending_approval")
            .order_by(connector_calls.c.id.desc())
            .limit(limit)
        )
        if subject is not None:
            query = query.where(connector_calls.c.subject == subject)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def decide_pending(self, tx, call_id, subject, status, *, http_status=None, response=None) -> bool:
        """Compare-and-set from pending: a second decision (or approval) finds nothing pending."""
        return bool(
            tx.execute(
                update(connector_calls)
                .where(
                    connector_calls.c.id == call_id,
                    connector_calls.c.subject == subject,
                    connector_calls.c.status == "pending_approval",
                )
                .values(status=status, http_status=http_status, response=response)
            ).rowcount
        )

    def settle_call(self, tx, call_id, status, http_status, response):
        tx.execute(
            update(connector_calls)
            .where(connector_calls.c.id == call_id)
            .values(status=status, http_status=http_status, response=response)
        )
