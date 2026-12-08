"""Search index adapters: SQLite FTS5 + vectors in a table (demo and tests) and PostgreSQL
`tsvector` + `pgvector` (production; text only when the `vector` extension is missing).

- Both index `index_text(...)` and query with the same normalization (accents, identifiers), in
  three weighted fields: the section path (`head`), the identifiers found (`ids`) and the block
  (`body`). FTS5 ranks with `bm25(head 3, ids 5, body 1)`; PostgreSQL with `setweight` A (ids),
  B (head) and D (body) and `ts_rank_cd` weights {0.1, 0.2, 0.4, 1.0}.
- Both rank only blocks that are `searchable` and share an access token with the searcher (`acl`)
  and every filter group (`facets`): the filter is in the query, before ranking. PostgreSQL keeps
  GIN indexes on both token arrays.
- Vectors are kept per embedding model. PostgreSQL has one `vector(N)` table per model (fixed
  dimension, so an HNSW index is possible; created when pgvector ≥ 0.8, whose iterative scan keeps
  filtered searches from returning fewer than `limit`); a new model fills its own table while the
  old one keeps serving until the configuration changes.
"""

from __future__ import annotations

import hashlib
import logging
from array import array

from sqlalchemy import text

from kubbiai.platform.knowledge.domain.ranking import fts_query, identifiers, index_text, ts_query

log = logging.getLogger("kubbiai.platform")
FTS = "platform_knowledge_fts"
CHUNKS = "platform_knowledge_chunks"
MODELS = "platform_knowledge_vector_models"
TOKEN_COLUMNS = ("acl", "facets")


def fields(head: str, body: str) -> tuple[str, str, str]:
    """(head, ids, body) as indexed: one normalization for every field."""
    found = " ".join(identifiers(head + "\n" + body))
    return index_text(head), index_text(found), index_text(body)


def pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def unpack(blob: bytes) -> array:
    values = array("f")
    values.frombytes(blob)
    return values


def _literal(vector) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"


def _cosine_top(rows, vector: list[float], limit: int, floor: float = 0.0) -> list[int]:
    """Nearest blocks (vectors are normalized, so the dot product is the cosine), at least `floor`."""
    query = array("f", vector)
    scored = []
    for chunk_id, blob in rows:
        candidate = unpack(blob)
        if len(candidate) == len(query):
            similarity = sum(a * b for a, b in zip(candidate, query, strict=True))
            if similarity >= floor:
                scored.append((similarity, chunk_id))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [chunk_id for _, chunk_id in scored[:limit]]


def _groups(groups: list[tuple[str, list[str]]], sqlite: bool) -> tuple[str, dict]:
    """`AND` of groups, each an `OR` of tokens of one column, as bound parameters only."""
    clauses, params = [], {}
    for index, (column, tokens) in enumerate(groups):
        if column not in TOKEN_COLUMNS:
            raise ValueError("unknown_token_column")
        if not tokens:
            return " AND 1 = 0", {}
        if sqlite:
            names = []
            for position, token in enumerate(tokens):
                params[f"g{index}_{position}"] = token
                names.append(f":g{index}_{position}")
            clauses.append(
                # Column from TOKEN_COLUMNS, values as bound parameters.
                f" AND EXISTS (SELECT 1 FROM json_each(c.{column}) WHERE value IN ({', '.join(names)}))"  # nosec B608
            )
        else:
            params[f"g{index}"] = list(tokens)
            clauses.append(f" AND c.{column} && CAST(:g{index} AS varchar[])")
    return "".join(clauses), params


class SqliteSearchIndex:
    vectors = True

    def __init__(self, db):
        self.db = db

    @staticmethod
    def ensure(engine):
        with engine.begin() as c:
            c.exec_driver_sql(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS {FTS} "
                "USING fts5(head, ids, body, tokenize='unicode61 remove_diacritics 2')"
            )

    def add(self, tx, chunk_id: int, head: str, body: str):
        tx.exec_driver_sql(
            f"INSERT INTO {FTS}(rowid, head, ids, body) VALUES (?, ?, ?, ?)",  # nosec B608 - fixed table
            (chunk_id, *fields(head, body)),
        )

    def add_vectors(self, tx, model: str, items: list[tuple[int, list[float]]]):
        for chunk_id, vector in items:
            tx.execute(
                text(
                    "INSERT INTO platform_knowledge_embeddings (chunk_id, model, vector) "
                    "VALUES (:id, :model, :vector) "
                    "ON CONFLICT (chunk_id, model) DO UPDATE SET vector = excluded.vector"
                ),
                {"id": chunk_id, "model": model, "vector": pack(vector)},
            )

    def remove(self, tx, chunk_ids):
        for chunk_id in chunk_ids:
            tx.exec_driver_sql(f"DELETE FROM {FTS} WHERE rowid = ?", (chunk_id,))  # nosec B608 - fixed table
            tx.exec_driver_sql("DELETE FROM platform_knowledge_embeddings WHERE chunk_id = ?", (chunk_id,))

    def missing(self, model: str, limit: int) -> list[dict]:
        sql = (
            f"SELECT c.id, c.context_header, c.text FROM {CHUNKS} c WHERE c.searchable AND NOT EXISTS "  # nosec B608
            "(SELECT 1 FROM platform_knowledge_embeddings e WHERE e.chunk_id = c.id AND e.model = :model) "
            "ORDER BY c.id LIMIT :limit"
        )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(text(sql), {"model": model, "limit": limit}).mappings()]

    def text(self, query: str, groups: list[tuple[str, list[str]]], limit: int) -> list[int]:
        match = fts_query(query)
        if not match:
            return []
        where, params = _groups(groups, sqlite=True)
        sql = (
            f"SELECT f.rowid FROM {FTS} f JOIN {CHUNKS} c ON c.id = f.rowid "  # nosec B608 - fixed names
            f"WHERE {FTS} MATCH :match AND c.searchable{where} "
            f"ORDER BY bm25({FTS}, 3.0, 5.0, 1.0) LIMIT :limit"
        )
        with self.db.read() as c:
            return [r[0] for r in c.execute(text(sql), {"match": match, "limit": limit, **params})]

    def vector(self, vector: list[float], model: str, groups, limit: int, floor: float = 0.0) -> list[int]:
        where, params = _groups(groups, sqlite=True)
        sql = (
            "SELECT e.chunk_id, e.vector FROM platform_knowledge_embeddings e "  # nosec B608 - fixed names
            f"JOIN {CHUNKS} c ON c.id = e.chunk_id WHERE e.model = :model AND c.searchable{where}"
        )
        with self.db.read() as c:
            rows = c.execute(text(sql), {"model": model, **params}).all()
        return _cosine_top(rows, vector, limit, floor)


class PostgresSearchIndex:
    """`tsvector` (config `simple` over `index_text`) + `pgvector` when available."""

    def __init__(self, db):
        self.db = db
        self.vectors = False
        self.hnsw = False

    @staticmethod
    def _version(connection) -> tuple[int, ...] | None:
        found = connection.exec_driver_sql(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        ).scalar()
        return tuple(int(p) for p in found.split(".")[:3] if p.isdigit()) if found else None

    def ensure(self, engine):
        with engine.begin() as c:
            c.exec_driver_sql(f"ALTER TABLE {CHUNKS} ADD COLUMN IF NOT EXISTS tsv tsvector")
            c.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {CHUNKS}_tsv ON {CHUNKS} USING gin(tsv)")
            for column in TOKEN_COLUMNS:
                c.exec_driver_sql(
                    f"CREATE INDEX IF NOT EXISTS {CHUNKS}_{column} ON {CHUNKS} USING gin({column})"
                )
            c.exec_driver_sql(
                f"CREATE TABLE IF NOT EXISTS {MODELS} (model varchar(120) PRIMARY KEY, "
                "dims integer NOT NULL, table_name varchar(63) NOT NULL)"
            )
        try:
            with engine.begin() as c:
                c.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        except Exception as error:  # noqa: BLE001 - no extension or privilege: text search only
            log.warning("platform_knowledge_pgvector_unavailable reason=%s", type(error).__name__)
        self.detect(engine)

    def detect(self, engine):
        with engine.connect() as c:
            version = self._version(c)
        self.vectors = version is not None
        self.hnsw = version is not None and version >= (0, 8)

    def add(self, tx, chunk_id: int, head: str, body: str):
        head_, ids, body_ = fields(head, body)
        tx.execute(
            text(
                f"UPDATE {CHUNKS} SET tsv = setweight(to_tsvector('simple', :ids), 'A') || "  # nosec B608
                "setweight(to_tsvector('simple', :head), 'B') || "
                "setweight(to_tsvector('simple', :body), 'D') "
                "WHERE id = :id"
            ),
            {"head": head_, "ids": ids, "body": body_, "id": chunk_id},
        )

    def _table(self, tx, model: str, dims: int | None = None) -> str | None:
        """The `vector(dims)` table of a model, created on its first vectors."""
        query = f"SELECT table_name, dims FROM {MODELS} WHERE model = :m"  # nosec B608 - fixed table
        found = tx.execute(text(query), {"m": model}).first()
        if found is not None:
            if dims is not None and found.dims != dims:
                raise ValueError("embedding_dimension_changed")
            return found.table_name
        if dims is None:
            return None
        name = "platform_knowledge_vec_" + hashlib.blake2b(model.encode(), digest_size=6).hexdigest()
        tx.exec_driver_sql(
            f"CREATE TABLE IF NOT EXISTS {name} (chunk_id integer PRIMARY KEY "  # nosec B608 - hex name
            f"REFERENCES {CHUNKS}(id) ON DELETE CASCADE, embedding vector({int(dims)}) NOT NULL)"
        )
        if self.hnsw:
            tx.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS {name}_hnsw ON {name} USING hnsw (embedding vector_cosine_ops)"
            )
        tx.execute(
            text(
                f"INSERT INTO {MODELS} (model, dims, table_name) VALUES (:m, :d, :t) ON CONFLICT DO NOTHING"  # nosec B608
            ),
            {"m": model, "d": dims, "t": name},
        )
        return name

    def add_vectors(self, tx, model: str, items: list[tuple[int, list[float]]]):
        if not self.vectors or not items:
            return
        table = self._table(tx, model, len(items[0][1]))
        for chunk_id, vector in items:
            tx.execute(
                text(
                    f"INSERT INTO {table} (chunk_id, embedding) VALUES (:id, CAST(:v AS vector)) "  # nosec B608
                    "ON CONFLICT (chunk_id) DO UPDATE SET embedding = EXCLUDED.embedding"
                ),
                {"id": chunk_id, "v": _literal(vector)},
            )

    def remove(self, tx, chunk_ids):
        return None  # rows go with their blocks (ON DELETE CASCADE)

    def missing(self, model: str, limit: int) -> list[dict]:
        if not self.vectors:
            return []
        with self.db.read() as c:
            table = self._table(c, model)
            # The table name is ours (a hex digest of the model name), never input.
            absent = f"AND NOT EXISTS (SELECT 1 FROM {table} v WHERE v.chunk_id = c.id) " if table else ""  # nosec B608
            sql = (
                f"SELECT c.id, c.context_header, c.text FROM {CHUNKS} c WHERE c.searchable "  # nosec B608
                f"{absent}ORDER BY c.id LIMIT :limit"
            )
            return [dict(r) for r in c.execute(text(sql), {"limit": limit}).mappings()]

    def text(self, query: str, groups, limit: int) -> list[int]:
        found = ts_query(query)
        if not found:
            return []
        where, params = _groups(groups, sqlite=False)
        sql = (
            f"SELECT c.id FROM {CHUNKS} c, to_tsquery('simple', :query) q "  # nosec B608 - fixed names
            f"WHERE c.tsv @@ q AND c.searchable{where} "
            "ORDER BY ts_rank_cd('{0.1, 0.2, 0.4, 1.0}', c.tsv, q) DESC, c.id LIMIT :limit"
        )
        with self.db.read() as c:
            return [r[0] for r in c.execute(text(sql), {"query": found, "limit": limit, **params})]

    def vector(self, vector: list[float], model: str, groups, limit: int, floor: float = 0.0) -> list[int]:
        if not self.vectors:
            return []
        where, params = _groups(groups, sqlite=False)
        if floor > 0:
            # Cosine distance = 1 - similarity: blocks below the floor are not candidates at all.
            where += " AND (v.embedding <=> CAST(:v AS vector)) <= :distance"
            params["distance"] = 1.0 - floor
        with self.db.read() as c:
            table = self._table(c, model)
            if table is None:
                return []
            if self.hnsw:
                c.exec_driver_sql("SET LOCAL hnsw.iterative_scan = relaxed_order")
            sql = (
                f"SELECT v.chunk_id FROM {table} v JOIN {CHUNKS} c ON c.id = v.chunk_id "  # nosec B608
                f"WHERE c.searchable{where} ORDER BY v.embedding <=> CAST(:v AS vector) LIMIT :limit"
            )
            return [r[0] for r in c.execute(text(sql), {"v": _literal(vector), "limit": limit, **params})]


def search_index(db):
    return PostgresSearchIndex(db) if db.engine.dialect.name == "postgresql" else SqliteSearchIndex(db)
