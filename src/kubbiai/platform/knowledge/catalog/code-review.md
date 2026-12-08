---
slug: code-review
title: Severity-Structured Code Review
description: Objective code review criteria classifying findings as CRITICAL, HIGH, MEDIUM, and LOW with focus on security, root cause, clarity, and performance.
category: quality
tags:
  - code-review
  - quality
  - pull-request
origin: affaan-m/ecc@4adeee6 (rules/common/code-review.md)
license: MIT
order: 70
---
# Severity-Structured Code Review

Use when reviewing diffs, evaluating pull requests, or running a clean-context self-review before requesting team approval.

## Review sequence

1. Read the full diff and compare it against the task's acceptance criteria (`AC-NN`).
2. Check security first (authentication, authorization, input validation, injection, secrets).
3. Check correctness and root cause: when fixing a bug, inspect all other callers of the same function (a single guard in the shared helper beats scattered patches).
4. Check code quality, performance, and real test coverage.

## Severity levels

| Level | Meaning | Action |
| --- | --- | --- |
| `CRITICAL` | Security vulnerability, data exposure, or state loss/corruption | **BLOCKS** — must fix before merge |
| `HIGH` | Functional bug, race condition, contract violation, or missing test on a critical flow | **ALERT** — fix before merge |
| `MEDIUM` | Maintainability issue (function > 50 lines, file > 800 lines without rationale, nesting > 4 levels, N+1 query, unbounded query without `LIMIT`) | **WARNING** — fix or document rationale |
| `LOW` | Minor style note or optional suggestion | **NOTE** — optional |

## Commonly missed defects

- N+1 queries or unpaginated lists that grow without bound as organization data scales.
- Swallowed errors (`except Exception: pass`) or failures logged without actionable context.
- Mutations to shared state or missing idempotency on webhooks and background jobs.
- Stale comments or dead code that contradict actual runtime behavior.

## Verdict

Always cite `file:line`, concrete impact, and a recommended fix. In AI-assisted reviews, the report **flags and blocks critical findings**, while final release sign-off remains human.
