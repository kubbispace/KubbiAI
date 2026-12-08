---
slug: postgresql-patterns
title: PostgreSQL Patterns and Safe Migrations
description: Best practices for schema modeling, indexing, query optimization, tenant isolation, and zero-downtime migrations without locking production tables.
category: architecture
tags:
  - postgresql
  - sql
  - database
origin: affaan-m/ecc@4adeee6 (skills/postgres-patterns)
license: MIT
order: 110
---
# PostgreSQL Patterns and Safe Migrations

Use when modeling tables, writing hot-path queries, reviewing SQL performance, or planning schema changes.

## Indexing and queries

- Index columns filtered in `WHERE`, foreign keys joined in `JOIN`, and frequently sorted columns.
- For tag or ACL lookups in arrays or JSONB, prefer a `GIN` index; for work queues, use a partial index (`WHERE status = 'queued'`) and `SELECT … FOR UPDATE SKIP LOCKED`.
- Avoid `SELECT *` on wide tables and avoid queries without `LIMIT`.
- Diagnose slow queries with `EXPLAIN (ANALYZE, BUFFERS)` before guessing indexes.

## Consistency and concurrency

- Prefer `INSERT … ON CONFLICT DO NOTHING / DO UPDATE` for idempotent writes across concurrent replicas.
- Never hold a database transaction open while making an external HTTP request or waiting on the network.
- In shared multi-tenant databases, always filter by `tenant`/`team`/`subject` before ranking or aggregating.

## Zero-downtime migrations

- Add new columns as nullable (or with a lightweight default) so the previous API version stays compatible during rollout.
- Avoid destructive `ALTER TABLE` statements or long table locks in a single deploy step; use phased migrations (expand → backfill → contract).
