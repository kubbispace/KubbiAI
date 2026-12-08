"""SQL of the edges (ADR 0011): the datacenters and the executors that asked for work lately."""

from __future__ import annotations

import time

from sqlalchemy import select, update

from kubbiai.platform.integrations.adapters.tables import edge_executors, edges
from kubbiai.platform.shared.adapters.db import Database, Queries, insert_new, upsert
from kubbiai.platform.shared.domain.errors import Conflict


class SqlEdges(Queries):
    def __init__(self, db: Database):
        self.db = db

    def all(self) -> list[dict]:
        return self._all(select(edges).order_by(edges.c.key))

    def edge(self, key: str) -> dict | None:
        return self._one(select(edges).where(edges.c.key == key))

    def add(self, tx, values: dict, subject: str) -> None:
        if not insert_new(tx, edges, {**values, "created_by": subject, "created_at": time.time()}, ["key"]):
            raise Conflict("edge_exists")

    def ensure(self, values: dict) -> None:
        with self.db.begin() as tx:
            insert_new(tx, edges, {**values, "created_by": "system", "created_at": time.time()}, ["key"])

    def update(self, tx, key: str, values: dict) -> bool:
        return bool(tx.execute(update(edges).where(edges.c.key == key).values(**values)).rowcount)

    def set_token(self, tx, key: str, token_hash: str, subject: str, at: float) -> None:
        tx.execute(
            update(edges)
            .where(edges.c.key == key)
            .values(token_hash=token_hash, token_created_at=at, token_created_by=subject[:256])
        )

    def seen(self, edge: str, name: str) -> None:
        with self.db.begin() as tx:
            upsert(
                tx,
                edge_executors,
                {"edge": edge, "name": name[:80], "last_seen": time.time()},
                ["edge", "name"],
            )

    def executors(self, edge: str | None = None) -> list[dict]:
        query = select(edge_executors)
        if edge is not None:
            query = query.where(edge_executors.c.edge == edge)
        return self._all(query)
