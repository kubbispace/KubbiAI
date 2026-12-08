---
slug: guardrail-security-review
title: Guardrail · Application Security Review
description: Security checklist for new or modified code covering authentication, authorization, input validation, SQLi, XSS, CSRF, secrets, and error exposure.
category: guardrails
tags:
  - guardrail
  - security
  - owasp
  - review
origin: affaan-m/ecc@4adeee6 (skills/security-review + rules/common/security.md)
license: MIT
order: 30
---
# Guardrail · Application Security Review

Use whenever modifying authentication, authorization, HTTP endpoints, database queries, file handling, webhooks, cryptography, or sensitive data flows.

## Mandatory checklist before approval

- **Secrets:** no hardcoded keys, passwords, tokens, or certificates in code, tests, or fixtures with real data; load everything from a vault or startup-validated environment variables.
- **Authentication and session:** derive caller identity solely from server-verified tokens or sessions, never from client-supplied parameters.
- **Authorization (BOLA/IDOR):** verify on the server for every read and write that the actor holds the required role and scope for that specific resource (including cross-team and cross-user tests).
- **Input validation:** enforce typed validation at every boundary (Pydantic/Zod) with strict bounds on payload size, list lengths, and string lengths.
- **Injection prevention:** always use parameterized SQL queries; invoke subprocesses with argument lists (never `shell=True`); forbid `eval` and unsafe deserialization.
- **XSS and CSP:** sanitize rendered Markdown/HTML consistently; disallow dynamic `<style>` injection or raw third-party HTML.
- **CSRF and origin checks:** validate `Origin`/`Referer` or a CSRF token on cookie-authenticated mutations; verify webhook HMAC signatures in constant time and protect against replay.
- **Limits and error handling:** configure rate limits, timeouts, and payload caps; keep stack traces, SQL fragments, and credentials out of client-facing error responses.

## Vulnerability response protocol

1. Stop feature work immediately.
2. Classify severity (`CRITICAL` blocks merge; `HIGH` requires remediation or formal risk acceptance).
3. Fix at the root cause (the shared guard or helper), not only in one isolated caller.
4. Add a regression test proving the blocked attempt is rejected.
5. If credential exposure occurred, trigger immediate rotation.
