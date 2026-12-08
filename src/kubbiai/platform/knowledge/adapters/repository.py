"""SQL for knowledge resources, versions, reviews, ingestion state, sections, blocks and the ledger
of what runs read."""

from __future__ import annotations

import hashlib
import time

from sqlalchemy import and_, delete, func, insert, or_, select, update

from kubbiai.platform.knowledge.adapters.tables import (
    chunks,
    ingestions,
    memories,
    resources,
    reviews,
    sections,
    user_skills,
    uses,
    versions,
)
from kubbiai.platform.knowledge.domain.access import acl, facets
from kubbiai.platform.knowledge.domain.memory import add_source
from kubbiai.platform.shared.adapters.db import Database, row, upsert
from kubbiai.platform.shared.domain.errors import Conflict


class SqlKnowledgeRepository:
    def __init__(self, db: Database, index):
        self.db, self.index = db, index

    def _one(self, query, tx=None):
        if tx is not None:
            return row(tx.execute(query).mappings().first())
        with self.db.read() as c:
            return row(c.execute(query).mappings().first())

    # Resources ---------------------------------------------------------------------------

    def insert_resource(self, tx, values: dict) -> int:
        now = time.time()
        return tx.execute(
            insert(resources).values(**values, created_at=now, updated_at=now)
        ).inserted_primary_key[0]

    def resource(self, resource_id, tx=None) -> dict | None:
        return self._one(select(resources).where(resources.c.id == resource_id), tx)

    def by_source_key(self, tx, key: str) -> dict | None:
        return self._one(select(resources).where(resources.c.source_key == key), tx)

    def source_keys(self, tx, prefix: str) -> list[dict]:
        return [
            dict(r)
            for r in tx.execute(select(resources).where(resources.c.source_key.like(prefix + "%"))).mappings()
        ]

    def resources(self, *, kind=None, scope=None, status=None, exclude_kind=None) -> list[dict]:
        query = select(resources).order_by(resources.c.updated_at.desc()).limit(2000)
        if exclude_kind is not None:
            query = query.where(resources.c.kind != exclude_kind)
        for column, value in (
            (resources.c.kind, kind),
            (resources.c.scope, scope),
            (resources.c.status, status),
        ):
            if value is not None:
                query = query.where(column == value)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def update_resource(self, tx, resource_id, **values):
        tx.execute(
            update(resources).where(resources.c.id == resource_id).values(updated_at=time.time(), **values)
        )

    # Versions ----------------------------------------------------------------------------

    def next_number(self, tx, resource_id) -> int:
        return (
            tx.scalar(select(func.max(versions.c.number)).where(versions.c.resource_id == resource_id)) or 0
        ) + 1

    def insert_version(self, tx, values: dict):
        tx.execute(insert(versions).values(**values, created_at=time.time()))

    def version(self, resource_id, number, tx=None) -> dict | None:
        return self._one(
            select(versions).where(versions.c.resource_id == resource_id, versions.c.number == number), tx
        )

    def versions(self, resource_id) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(versions)
                    .where(versions.c.resource_id == resource_id)
                    .order_by(versions.c.number.desc())
                ).mappings()
            ]

    def set_version(self, tx, resource_id, number, **values):
        tx.execute(
            update(versions)
            .where(versions.c.resource_id == resource_id, versions.c.number == number)
            .values(**values)
        )

    # Reviews -----------------------------------------------------------------------------

    def insert_review(self, tx, values: dict) -> int:
        return tx.execute(
            insert(reviews).values(**values, status="pending", created_at=time.time())
        ).inserted_primary_key[0]

    def review(self, review_id) -> dict | None:
        return self._one(select(reviews).where(reviews.c.id == review_id))

    def resource_reviews(self, resource_id) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(reviews).where(reviews.c.resource_id == resource_id).order_by(reviews.c.id.desc())
                ).mappings()
            ]

    def reviews(self, status=None) -> list[dict]:
        query = select(reviews).order_by(reviews.c.id.desc()).limit(500)
        if status:
            query = query.where(reviews.c.status == status)
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def pending_reviews(self, resource_ids) -> dict[int, list[dict]]:
        result: dict[int, list[dict]] = {}
        ids = list(resource_ids)
        if not ids:
            return result
        with self.db.read() as c:
            for r in c.execute(
                select(reviews).where(reviews.c.status == "pending", reviews.c.resource_id.in_(ids))
            ).mappings():
                result.setdefault(r["resource_id"], []).append(dict(r))
        return result

    def decide(self, tx, review_id, status, decider, comment):
        changed = tx.execute(
            update(reviews)
            .where(reviews.c.id == review_id, reviews.c.status == "pending")
            .values(status=status, decided_by=decider, comment=comment, decided_at=time.time())
        ).rowcount
        if not changed:
            raise Conflict("review_not_pending")

    # Ingestion and index -----------------------------------------------------------------

    def set_ingestion(self, tx, resource_id, number, status, reason=None):
        values = {"status": status, "reason": reason, "updated_at": time.time()}
        upsert(
            tx,
            ingestions,
            {"resource_id": resource_id, "version": number, **values},
            ["resource_id", "version"],
        )

    def ingestion(self, resource_id, number=None) -> dict | None:
        query = select(ingestions).where(ingestions.c.resource_id == resource_id)
        if number is not None:
            query = query.where(ingestions.c.version == number)
        return self._one(query.order_by(ingestions.c.version.desc()).limit(1))

    def replace_index(self, tx, resource: dict, number, found_sections, found_blocks, model, vectors):
        """Sections and blocks of one version, replaced as a whole (a re-ingestion is idempotent)."""
        resource_id = resource["id"]
        old = [
            r.id
            for r in tx.execute(
                select(chunks.c.id).where(chunks.c.resource_id == resource_id, chunks.c.version == number)
            )
        ]
        self.index.remove(tx, old)
        tx.execute(delete(chunks).where(chunks.c.resource_id == resource_id, chunks.c.version == number))
        tx.execute(
            delete(sections).where(sections.c.resource_id == resource_id, sections.c.version == number)
        )
        ids = []
        for ordinal, item in enumerate(found_sections):
            ids.append(
                tx.execute(
                    insert(sections).values(
                        resource_id=resource_id,
                        version=number,
                        ordinal=ordinal,
                        path=item.path[:1000],
                        anchor=item.anchor[:200],
                        level=item.level,
                        text=item.text,
                        tokens=item.tokens,
                    )
                ).inserted_primary_key[0]
            )
        indexed = []
        for ordinal, block in enumerate(found_blocks):
            chunk_id = tx.execute(
                insert(chunks).values(
                    resource_id=resource_id,
                    version=number,
                    section_id=ids[block.section],
                    ordinal=ordinal,
                    context_header=block.context_header,
                    context_source=block.context_source,
                    text=block.text,
                    content_sha256=hashlib.sha256(
                        (block.context_header + "\n" + block.text).encode()
                    ).hexdigest(),
                    acl=acl(resource),
                    facets=facets(resource),
                    searchable=False,
                )
            ).inserted_primary_key[0]
            self.index.add(
                tx, chunk_id, found_sections[block.section].path, block.context_header + "\n" + block.text
            )
            indexed.append(chunk_id)
        if vectors is not None:
            self.index.add_vectors(tx, model, list(zip(indexed, vectors, strict=True)))

    def refresh_index(self, tx, resource_id: int):
        """Access tokens, filters and `searchable` of every block of a resource, after any change of
        scope, teams, tags, status or current version."""
        resource = self.resource(resource_id, tx)
        current = resource["status"] == "active"
        tx.execute(
            update(chunks)
            .where(chunks.c.resource_id == resource_id)
            .values(
                acl=acl(resource),
                facets=facets(resource),
                searchable=(chunks.c.version == resource["current_version"]) if current else False,
            )
        )

    def add_vectors(self, model: str, items: list[tuple[int, list[float]]]):
        with self.db.begin() as tx:
            self.index.add_vectors(tx, model, items)

    def sections(self, resource_id, number) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(sections)
                    .where(sections.c.resource_id == resource_id, sections.c.version == number)
                    .order_by(sections.c.ordinal)
                ).mappings()
            ]

    def blocks(self, chunk_ids) -> dict[int, dict]:
        ids = list(chunk_ids)
        if not ids:
            return {}
        with self.db.read() as c:
            rows = c.execute(
                select(
                    chunks.c.id,
                    chunks.c.resource_id,
                    chunks.c.version,
                    chunks.c.text,
                    chunks.c.searchable,
                    sections.c.path,
                    sections.c.anchor,
                    sections.c.tokens.label("section_tokens"),
                )
                .join(sections, sections.c.id == chunks.c.section_id)
                .where(chunks.c.id.in_(ids))
            ).mappings()
            return {r["id"]: dict(r) for r in rows}

    def current_sections(self, pairs: dict[int, int]) -> list[dict]:
        """Sections of the given (resource → version) pairs, in document order."""
        if not pairs:
            return []
        with self.db.read() as c:
            rows = c.execute(
                select(sections)
                .where(sections.c.resource_id.in_(list(pairs)))
                .order_by(sections.c.resource_id, sections.c.ordinal)
            ).mappings()
            return [dict(r) for r in rows if pairs.get(r["resource_id"]) == r["version"]]

    def current_versions(self, pairs: dict[int, int]) -> dict[int, dict]:
        if not pairs:
            return {}
        with self.db.read() as c:
            rows = c.execute(
                select(
                    versions.c.resource_id, versions.c.number, versions.c.summary, versions.c.outline
                ).where(versions.c.resource_id.in_(list(pairs)))
            ).mappings()
            return {r["resource_id"]: dict(r) for r in rows if pairs.get(r["resource_id"]) == r["number"]}

    # Memories (docs/memory.md) ----------------------------------------------------------

    def insert_memory(self, tx, values: dict):
        tx.execute(insert(memories).values(**values, created_at=time.time()))

    def update_memory(self, tx, resource_id: int, **values):
        tx.execute(update(memories).where(memories.c.resource_id == resource_id).values(**values))

    def bump_memory(self, tx, resource_id: int, source: dict | None):
        """The memory came back: one more sighting, the new source kept."""
        found = self._one(select(memories).where(memories.c.resource_id == resource_id), tx)
        if found is None:
            return
        self.update_memory(
            tx, resource_id, seen=found["seen"] + 1, sources=add_source(found["sources"], source)
        )
        tx.execute(update(resources).where(resources.c.id == resource_id).values(updated_at=time.time()))

    def touch_memories(self, tx, resource_ids, now: float):
        if resource_ids:
            tx.execute(
                update(memories)
                .where(memories.c.resource_id.in_(list(resource_ids)))
                .values(last_used_at=now)
            )

    @staticmethod
    def _memory_query(reviewed=False):
        """Memories with the text of their current version, or (reviewed) of the version an open
        review is about."""
        source = resources.join(memories, memories.c.resource_id == resources.c.id)
        number = resources.c.current_version
        if reviewed:
            source = source.join(reviews, reviews.c.resource_id == resources.c.id)
            number = reviews.c.version
        source = source.join(
            versions, and_(versions.c.resource_id == resources.c.id, versions.c.number == number)
        )
        return (
            select(
                resources.c.id.label("resource_id"),
                resources.c.scope,
                resources.c.team_id,
                resources.c.product_id,
                resources.c.owner,
                resources.c.status,
                resources.c.title,
                resources.c.current_version,
                resources.c.created_at,
                resources.c.updated_at,
                memories.c.category,
                memories.c.seen,
                memories.c.sources,
                memories.c.origin,
                memories.c.valid_until,
                memories.c.last_used_at,
                versions.c.number.label("version"),
                versions.c.content_md.label("text"),
            )
            .select_from(source)
            .where(resources.c.kind == "memory")
        )

    @staticmethod
    def _memory_row(found) -> dict:
        """A memory as its use cases see it: the text without the Markdown's final newline."""
        item = dict(found)
        item["text"] = (item["text"] or "").strip()
        return item

    @staticmethod
    def _reach(query, subject: str | None, team_ids):
        """Organization, the person's own and their teams' memories; None subject = everything."""
        if subject is None:
            return query
        return query.where(
            or_(
                resources.c.scope == "organization",
                and_(resources.c.scope == "personal", resources.c.owner == subject),
                and_(resources.c.scope == "team", resources.c.team_id.in_(sorted(team_ids or []))),
            )
        )

    def memories(
        self,
        *,
        subject: str | None,
        team_ids=(),
        statuses=("active",),
        scope=None,
        team_id=None,
        product_id=None,
        q=None,
        limit=500,
        offset=0,
    ) -> tuple[list[dict], int]:
        """Memories in reach with their current text, newest first, and how many match."""
        query = self._reach(self._memory_query(), subject, team_ids)
        query = query.where(resources.c.status.in_(list(statuses)))
        for column, value in (
            (resources.c.scope, scope),
            (resources.c.team_id, team_id),
            (resources.c.product_id, product_id),
        ):
            if value is not None:
                query = query.where(column == value)
        if q:
            query = query.where(versions.c.content_md.ilike(f"%{q}%"))
        with self.db.read() as c:
            total = c.scalar(select(func.count()).select_from(query.subquery()))
            rows = c.execute(
                query.order_by(resources.c.updated_at.desc(), resources.c.id.desc())
                .limit(limit)
                .offset(offset)
            ).mappings()
            return [self._memory_row(r) for r in rows], total

    def memory(self, resource_id: int, tx=None) -> dict | None:
        found = self._one(self._memory_query().where(resources.c.id == resource_id), tx)
        return self._memory_row(found) if found is not None else None

    def repository_instructions(self, repo: str, limit=20) -> list[dict]:
        """Active instruction files synchronized from a repository (`AGENTS.md`, `.github/instructions`)
        with their current text."""
        query = (
            select(resources, versions.c.content_md)
            .join(
                versions,
                and_(
                    versions.c.resource_id == resources.c.id, versions.c.number == resources.c.current_version
                ),
            )
            .where(
                resources.c.source == "github",
                resources.c.kind == "instruction",
                resources.c.status == "active",
                resources.c.source_key.startswith(repo + ":", autoescape=True),
            )
            .order_by(resources.c.source_key)
            .limit(limit)
        )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def memory_proposals(self, *, subject: str | None, team_ids=(), limit=200) -> list[dict]:
        """Open reviews of memories in reach, with the proposed text of the version under review."""
        query = (
            self._reach(self._memory_query(reviewed=True), subject, team_ids)
            .add_columns(
                reviews.c.id.label("review_id"),
                reviews.c.requested_by,
                reviews.c.reviewer,
                reviews.c.to_scope,
                reviews.c.team_id.label("review_team_id"),
                reviews.c.created_at.label("proposed_at"),
            )
            .where(reviews.c.status == "pending")
            .order_by(reviews.c.id.desc())
            .limit(limit)
        )
        with self.db.read() as c:
            return [self._memory_row(r) for r in c.execute(query).mappings()]

    # Ledger of what runs read ------------------------------------------------------------

    def add_uses(self, tx, rows: list[dict]):
        now = time.time()
        for item in rows:
            tx.execute(insert(uses).values(**item, at=now))

    def mark_cited(self, tx, run_id: int, resource_id: int, version: int, anchor) -> int:
        query = update(uses).where(
            uses.c.run_id == run_id, uses.c.resource_id == resource_id, uses.c.version == version
        )
        if anchor:
            query = query.where(uses.c.anchor == anchor)
        return tx.execute(query.values(cited=True)).rowcount

    def uses(self, resource_id: int, limit=200) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(uses)
                    .where(uses.c.resource_id == resource_id)
                    .order_by(uses.c.id.desc())
                    .limit(limit)
                ).mappings()
            ]

    # Per-user skill activation (ADR 0018) ------------------------------------------------

    def user_skill_states(self, subject: str) -> dict[int, bool]:
        with self.db.read() as c:
            rows = c.execute(
                select(user_skills.c.resource_id, user_skills.c.enabled).where(
                    user_skills.c.subject == subject
                )
            ).mappings()
            return {int(r["resource_id"]): bool(r["enabled"]) for r in rows}

    def set_user_skill_state(self, tx, subject: str, resource_id: int, enabled: bool):
        upsert(
            tx,
            user_skills,
            {
                "subject": subject,
                "resource_id": resource_id,
                "enabled": enabled,
                "updated_at": time.time(),
            },
            ["subject", "resource_id"],
        )
