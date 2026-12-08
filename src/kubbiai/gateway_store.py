import hashlib
import json
import secrets
import time
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import (
    Boolean,
    Column,
    Float,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError

metadata = MetaData()
records = Table(
    "gateway_records",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("kind", String(32), nullable=False, index=True),
    Column("subject", String(256), index=True),
    Column("workspace", String(96), index=True),
    Column("payload", String, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
    Column("consumed", Boolean, nullable=False, default=False),
)


def hashed(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class SessionLimit(Exception):
    pass


class GatewayStore:
    def __init__(self, settings):
        self.cipher = Fernet(settings.encryption_key_file.read_bytes().strip())
        args = (
            {"check_same_thread": False, "timeout": 15} if settings.database_url.startswith("sqlite") else {}
        )
        self.engine = create_engine(settings.database_url, connect_args=args, pool_pre_ping=True)
        self.settings = settings

    def initialize(self):
        from kubbiai.platform.store import upgrade

        metadata.create_all(self.engine)
        upgrade(self.engine)
        if self.engine.url.drivername == "sqlite" and self.engine.url.database != ":memory:":
            Path(self.engine.url.database).chmod(0o600)

    def put(self, kind, payload, expires_at, *, key=None):
        key = key or secrets.token_urlsafe(32)
        values = self._record(kind, payload, expires_at, key)
        with self.engine.begin() as connection:
            connection.execute(delete(records).where(records.c.expires_at <= time.time()))
            connection.execute(insert(records).values(**values))
        return key

    def _record(self, kind: str, payload: dict, expires_at: float, key: str) -> dict:
        return {
            "key": hashed(key),
            "kind": kind,
            "subject": payload.get("subject"),
            "workspace": payload.get("workspace"),
            "expires_at": expires_at,
            "consumed": False,
            "payload": self.cipher.encrypt(json.dumps(payload).encode()).decode(),
        }

    def put_session(self, payload: dict, expires_at: float, limit: int) -> str:
        key = secrets.token_urlsafe(32)
        values = self._record("session", payload, expires_at, key)
        with self.engine.begin() as connection:
            self._lock_subject(connection, payload["subject"])
            if payload.get("parent"):
                parent_expiry = connection.scalar(
                    select(records.c.expires_at).where(
                        records.c.key == payload["parent"],
                        records.c.kind == "session",
                        records.c.subject == payload["subject"],
                        records.c.expires_at > time.time(),
                        records.c.consumed.is_(False),
                    )
                )
                if parent_expiry is None:
                    raise ValueError("parent_session_revoked")
                values["expires_at"] = min(expires_at, parent_expiry)
            count = connection.scalar(
                select(func.count())
                .select_from(records)
                .where(
                    records.c.kind == "session",
                    records.c.subject == payload["subject"],
                    records.c.consumed.is_(False),
                    records.c.expires_at > time.time(),
                )
            )
            if count >= limit:
                raise SessionLimit()
            connection.execute(delete(records).where(records.c.expires_at <= time.time()))
            connection.execute(insert(records).values(**values))
        return key

    def _lock_subject(self, connection, subject: str):
        # Serialize quota/parent checks and logout across processes as well as threads.
        if self.engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        elif self.engine.dialect.name == "postgresql":
            scope = int.from_bytes(
                hashlib.sha256(("harness:session:" + subject).encode()).digest()[:8], signed=True
            )
            connection.execute(text("SELECT pg_advisory_xact_lock(:scope)"), {"scope": scope})
        else:
            raise ValueError("session_quota_requires_sqlite_or_postgres")

    def read(self, kind, key, *, digest=False):
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(records).where(
                        records.c.key == (key if digest else hashed(key)),
                        records.c.kind == kind,
                        records.c.expires_at > time.time(),
                        records.c.consumed.is_(False),
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise ValueError("expired_or_invalid_record")
            return {
                **json.loads(self.cipher.decrypt(row["payload"].encode())),
                "expires_at": row["expires_at"],
            }

    def owned(self, kind, subject, workspace, limit=50):
        """Live records of one owner in one workspace, newest expiry first."""
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(records.c.payload, records.c.expires_at)
                .where(
                    records.c.kind == kind,
                    records.c.subject == subject,
                    records.c.workspace == workspace,
                    records.c.expires_at > time.time(),
                    records.c.consumed.is_(False),
                )
                .order_by(records.c.expires_at.desc())
                .limit(limit)
            ).mappings()
            return [
                {**json.loads(self.cipher.decrypt(r["payload"].encode())), "expires_at": r["expires_at"]}
                for r in rows
            ]

    def take(self, kind, key, validate=lambda _: None):
        # UPDATE/RETURNING arbitrates redemption on both SQLite and PostgreSQL.
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    update(records)
                    .where(
                        records.c.key == hashed(key),
                        records.c.kind == kind,
                        records.c.expires_at > time.time(),
                        records.c.consumed.is_(False),
                    )
                    .values(consumed=True)
                    .returning(records.c.payload, records.c.expires_at)
                )
                .mappings()
                .first()
            )
            if row is None:
                raise ValueError("expired_or_invalid_record")
            data = {
                **json.loads(self.cipher.decrypt(row["payload"].encode())),
                "expires_at": row["expires_at"],
            }
            validate(data)
            return data

    def revoke(self, key):
        root = hashed(key)
        with self.engine.connect() as connection:
            subject = connection.scalar(select(records.c.subject).where(records.c.key == root))
        if subject is None:
            return
        with self.engine.begin() as connection:
            self._lock_subject(connection, subject)
            children = {}
            for row in connection.execute(
                select(records).where(records.c.kind == "session", records.c.subject == subject)
            ):
                parent = json.loads(self.cipher.decrypt(row.payload.encode())).get("parent")
                children.setdefault(parent, []).append(row.key)
            revoked, pending = {root}, [root]
            while pending:
                for child in children.get(pending.pop(), []):
                    if child not in revoked:
                        revoked.add(child)
                        pending.append(child)
            connection.execute(delete(records).where(records.c.key.in_(revoked)))

    def binding(self, workspace, subject, asset_fingerprint, tools):
        key = "workspace:" + workspace
        try:
            return self.read("binding", key)
        except ValueError:
            try:
                self.put(
                    "binding",
                    {
                        "subject": subject,
                        "workspace": workspace,
                        "asset_fingerprint": asset_fingerprint,
                        "tools": sorted(tools),
                    },
                    253402300799.0,
                    key=key,
                )
            except IntegrityError:
                pass
            return self.read("binding", key)

    def active_sessions(self, subject, workspace=None):
        filters = [
            records.c.kind == "session",
            records.c.subject == subject,
            records.c.consumed.is_(False),
            records.c.expires_at > time.time(),
        ]
        if workspace is not None:
            filters.append(records.c.workspace == workspace)
        with self.engine.connect() as connection:
            return [
                (r.key, json.loads(self.cipher.decrypt(r.payload.encode())), r.expires_at)
                for r in connection.execute(
                    select(records).where(*filters).order_by(records.c.expires_at.desc()).limit(100)
                )
            ]
