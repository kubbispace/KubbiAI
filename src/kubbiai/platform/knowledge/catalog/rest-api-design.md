---
slug: rest-api-design
title: Production REST API Patterns
description: Conventions for HTTP endpoints, consistent status codes, mandatory pagination, validated filters, idempotency, and standardized error envelopes.
category: architecture
tags:
  - api
  - rest
  - backend
origin: affaan-m/ecc@4adeee6 (skills/api-design)
license: MIT
order: 100
---
# Production REST API Patterns

Use when designing, implementing, or reviewing HTTP/REST endpoints in backend services.

## Contracts and HTTP semantics

- **Plural resources and stable paths:** avoid stray verbs in URLs when the HTTP method expresses the action (`GET`, `POST`, `PATCH`, `PUT`, `DELETE`).
- **Accurate status codes:** `201` on creation, `204` for empty responses, `400/422` on validation errors, `401` when unauthenticated, `403` when unauthorized, `404` when hiding resource existence, `409` on state or version conflict, and `429` on rate limiting.
- **Standardized, actionable errors:** return stable error codes (`{"detail": "<code>"}`) that the frontend can map cleanly, without exposing stack traces or internal database details.

## Pagination, limits, and concurrency

- **Every list that scales with the organization must be paginated** (`limit` with a server-enforced ceiling plus `cursor` or `offset`), returning a total count or next-page indicator.
- **Validate filters and sorting on the server** using an explicit allowlist of permitted fields.
- **Idempotency:** sensitive or retryable mutations (webhooks, external integrations, ticket creation) require an idempotency key or a database unique constraint.
- **Optimistic concurrency:** for resources edited by multiple users, use `If-Match` / `version` checks to return `409` instead of silently overwriting concurrent updates.
