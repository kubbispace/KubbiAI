"""One SQLAlchemy MetaData for every context's tables, on the gateway's engine and Fernet key.

`Database` is the unit of work: `begin()` is one transaction; the repositories of every context
receive its connection as an opaque handle. Callbacks registered with `after_commit` run once the
transaction that published outbox events commits (the outbox consumer wakes up).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import contextmanager

from sqlalchemy import MetaData
from sqlalchemy.dialects import postgresql, sqlite

metadata = MetaData()


def row(value) -> dict | None:
    return dict(value) if value is not None else None


def _insert(tx, table):
    return (postgresql if tx.dialect.name == "postgresql" else sqlite).insert(table)


def insert_new(tx, table, values: dict, keys: list[str]) -> bool:
    """`INSERT … ON CONFLICT (keys) DO NOTHING`: True when this transaction created the row. Two
    requests (or two replicas) creating the same row never fail; the loser just finds it there."""
    statement = _insert(tx, table).values(**values).on_conflict_do_nothing(index_elements=keys)
    # RETURNING, not rowcount: the PostgreSQL driver reports -1 for this statement.
    return tx.execute(statement.returning(table.c[keys[0]])).first() is not None


def upsert(tx, table, values: dict, keys: list[str]) -> None:
    """`INSERT … ON CONFLICT (keys) DO UPDATE`: create or replace the row atomically."""
    changes = {k: v for k, v in values.items() if k not in keys}
    statement = _insert(tx, table).values(**values)
    tx.execute(statement.on_conflict_do_update(index_elements=keys, set_=changes))


class Database:
    def __init__(self, engine, cipher):
        self.engine, self.cipher = engine, cipher
        self._after_commit: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def after_commit(self, callback: Callable[[], None]):
        with self._lock:
            self._after_commit.append(callback)

    @contextmanager
    def begin(self):
        with self.engine.begin() as connection:
            try:
                yield connection
            except BaseException:
                connection.info.pop("after_commit_hooks", None)
                raise
            published = connection.info.pop("outbox_published", False)
            hooks = connection.info.pop("after_commit_hooks", [])
        if published:
            for callback in list(self._after_commit):
                callback()
        # Per-transaction hooks (the live feed's waiters), only once the transaction committed.
        for hook in hooks:
            hook()

    @contextmanager
    def read(self):
        with self.engine.connect() as connection:
            yield connection

    def encrypt(self, value: str) -> str:
        return self.cipher.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        return self.cipher.decrypt(value.encode()).decode()


class Queries:
    """Read helpers for SQL repositories: inside the caller's transaction, or on their own."""

    db: Database

    def _one(self, query, tx=None):
        if tx is not None:
            return row(tx.execute(query).mappings().first())
        with self.db.read() as c:
            return row(c.execute(query).mappings().first())

    def _all(self, query, tx=None) -> list[dict]:
        if tx is not None:
            return [dict(r) for r in tx.execute(query).mappings()]
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]
