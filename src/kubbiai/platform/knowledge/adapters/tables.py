"""Knowledge tables: resources, immutable versions, sections, indexed blocks, reviews, ingestion
and the ledger of what runs read.

Teams are referenced by id only (identity owns them). The text index (FTS5 or tsvector) and the
vectors (a table per embedding model in PostgreSQL) are managed by the search index adapter."""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY

from kubbiai.platform.shared.adapters.db import metadata

resources = Table(
    "platform_knowledge_resources",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(12), nullable=False),
    Column("title", String(200), nullable=False),
    Column("description", String(300)),
    Column("scope", String(12), nullable=False, index=True),
    Column("team_id", Integer, index=True),
    # Every team owning the repository of a GitHub resource; [team_id] otherwise.
    Column("team_ids", JSON, nullable=False),
    # docs/memory.md: the product (of the team) a team resource is about; None for the whole team.
    Column("product_id", Integer, index=True),
    Column("owner", String(256), nullable=False, index=True),
    Column("status", String(10), nullable=False, index=True),
    Column("source", String(8), nullable=False),
    Column("source_ref", String(500)),
    # org/repo:path of a GitHub resource, unique: one resource per file.
    Column("source_key", String(400), unique=True),
    Column("current_version", Integer, nullable=False),
    Column("tags", JSON, nullable=False, default=list),
    # Free metadata {key: text | [text]} (exposed as `metadata`).
    Column("meta", JSON, nullable=False, default=dict),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
)
versions = Table(
    "platform_knowledge_versions",
    metadata,
    Column("resource_id", Integer, ForeignKey("platform_knowledge_resources.id"), nullable=False),
    Column("number", Integer, nullable=False),
    # processing → approved | pending (review) | rejected (review or ingestion refused it).
    Column("status", String(10), nullable=False),
    Column("content_md", Text, nullable=False),
    Column("original_object", String(300)),
    Column("media_type", String(120), nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("author", String(256), nullable=False),
    Column("outline", JSON, nullable=False),
    Column("source_ref", String(500)),
    Column("summary", Text),
    # Ingestion notes: tables_not_extracted, docling_unavailable, block_clipped_for_embedding…
    Column("warnings", JSON, nullable=False, default=list),
    # How it was indexed (conv=…|cut=…|ctx=…|emb=…), to know what a reindex must redo.
    Column("pipeline", String(300)),
    Column("created_at", Float, nullable=False),
    PrimaryKeyConstraint("resource_id", "number"),
)
sections = Table(
    "platform_knowledge_sections",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("resource_id", Integer, nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("ordinal", Integer, nullable=False),
    Column("path", String(1000), nullable=False),
    Column("anchor", String(200), nullable=False),
    Column("level", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("tokens", Integer, nullable=False),
    UniqueConstraint("resource_id", "version", "ordinal"),
)
# Access and filter tokens: JSON lists in SQLite, `varchar[]` with GIN indexes in PostgreSQL.
Tokens = JSON().with_variant(ARRAY(String(300)), "postgresql")
chunks = Table(
    "platform_knowledge_chunks",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("resource_id", Integer, nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("section_id", Integer, ForeignKey("platform_knowledge_sections.id"), nullable=False),
    Column("ordinal", Integer, nullable=False),
    Column("context_header", Text, nullable=False),
    Column("context_source", String(10), nullable=False),
    Column("text", Text, nullable=False),
    Column("content_sha256", String(64), nullable=False),
    # `org`, `team:<id>` or `user:<subject>`: who finds this block (recomputed on every change of
    # scope, status or current version); `searchable` = current approved version of an active resource.
    Column("acl", Tokens, nullable=False),
    Column("facets", Tokens, nullable=False),
    Column("searchable", Boolean, nullable=False, index=True),
)
# Vectors per (block, embedding model): the portable store (SQLite). PostgreSQL keeps one
# `vector(N)` table per model instead (see the search index adapter).
embeddings = Table(
    "platform_knowledge_embeddings",
    metadata,
    Column("chunk_id", Integer, nullable=False),
    Column("model", String(120), nullable=False),
    Column("vector", LargeBinary, nullable=False),
    PrimaryKeyConstraint("chunk_id", "model"),
)
reviews = Table(
    "platform_knowledge_reviews",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("resource_id", Integer, ForeignKey("platform_knowledge_resources.id"), nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("from_scope", String(12)),
    Column("to_scope", String(12), nullable=False),
    Column("team_id", Integer),
    Column("requested_by", String(256), nullable=False),
    # Who decides a personal review: the owner of a memory the AI proposed (docs/memory.md).
    Column("reviewer", String(256)),
    Column("status", String(10), nullable=False, index=True),
    Column("decided_by", String(256)),
    Column("comment", String(2000)),
    Column("created_at", Float, nullable=False),
    Column("decided_at", Float),
)
ingestions = Table(
    "platform_knowledge_ingestions",
    metadata,
    Column("resource_id", Integer, nullable=False),
    Column("version", Integer, nullable=False),
    Column("status", String(12), nullable=False),
    Column("reason", String(300)),
    Column("updated_at", Float, nullable=False),
    PrimaryKeyConstraint("resource_id", "version"),
)
# What runs read and cited (ADR 0002: the run records which version it read).
uses = Table(
    "platform_knowledge_uses",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Integer, index=True),
    Column("subject", String(256), nullable=False),
    Column("resource_id", Integer, nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("anchor", String(200)),
    Column("tool", String(10), nullable=False),
    Column("cited", Boolean, nullable=False),
    Column("at", Float, nullable=False),
)
# docs/memory.md: what a memory adds to its resource (kind `memory`) — its category, how often it came
# back, where it came from and when a turn last used it.
memories = Table(
    "platform_knowledge_memories",
    metadata,
    Column("resource_id", Integer, ForeignKey("platform_knowledge_resources.id"), primary_key=True),
    Column("category", String(12), nullable=False),
    Column("seen", Integer, nullable=False, default=1),
    Column("sources", JSON, nullable=False),
    # `person` (someone wrote it) or `learned` (the AI proposed it after a turn).
    Column("origin", String(8), nullable=False),
    Column("valid_until", Float),
    Column("last_used_at", Float),
    Column("created_at", Float, nullable=False),
)
# Per-user active/paused switch for visible skills (ADR 0018: pausing affects only that person).
user_skills = Table(
    "platform_knowledge_user_skills",
    metadata,
    Column("subject", String(256), nullable=False),
    Column("resource_id", Integer, ForeignKey("platform_knowledge_resources.id"), nullable=False, index=True),
    Column("enabled", Boolean, nullable=False, default=True),
    Column("updated_at", Float, nullable=False),
    PrimaryKeyConstraint("subject", "resource_id"),
)
