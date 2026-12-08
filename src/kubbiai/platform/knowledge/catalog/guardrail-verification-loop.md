---
slug: guardrail-verification-loop
title: Guardrail · 6-Phase Verification Loop
description: Enforces build, type checking, linting, tests with coverage, secret scanning, and diff review before completing a change, separating local checks from target environment validation.
category: guardrails
tags:
  - guardrail
  - verification
  - ci
  - quality-gate
origin: affaan-m/ecc@4adeee6 (skills/verification-loop)
license: MIT
order: 10
---
# Guardrail · 6-Phase Verification Loop

Use this skill before opening or updating a pull request, after finishing a feature or refactor, or whenever a quality gate must be demonstrated with evidence.

## When to use

- After completing any code or configuration change.
- Before declaring a task done or ready for review.
- After fixing a bug or resolving a merge conflict.

## The 6 mandatory phases

Run them in order. If Phase 1 (build) fails, fix it before proceeding.

1. **Build:** run the repository's real build command (`make`, `npm run build`, `go build`, `uv run ...`) with `set -o pipefail` so failures inside pipes are never masked.
2. **Types:** run the static type checker (`tsc --noEmit`, `pyright`/`mypy`, `go vet`). Fix every type error.
3. **Lint and formatting:** run `ruff`, `biome`, `eslint`, or equivalent. **Never modify linter configuration files (`.ruff.toml`, `biome.json`, `.eslintrc*`, `*ignore`) to silence an error — fix the code.**
4. **Tests and coverage:** run the relevant test suite and report total, passed, failed, and coverage (minimum target: 80% on modified code).
5. **Quick security scan:** inspect the diff to ensure no hardcoded secret, token, leftover debug output (`console.log`/`print`), or broad lint/security suppression entered without justification.
6. **Diff review:** run `git diff --stat` and review file by file for out-of-scope edits, missing error handling, and unhandled edge cases.

## Target environment acceptance

Always separate **local checks** from **target environment validation** (dev/staging/prod):

- Passing local tests or merging a PR does not prove behavior in the target environment.
- Report explicitly: `VERIFIED` (with command/evidence and version), `FAILED`, `NOT PERFORMED` (naming the missing access dependency), or `NOT APPLICABLE` (local-only task).
- Never access production or run external mutations without explicit authorization.

## Final report format

```text
VERIFICATION REPORT
- Build:        [PASS/FAIL]
- Types:        [PASS/FAIL] (N errors)
- Lint:         [PASS/FAIL] (N warnings)
- Tests:        [PASS/FAIL] (X/Y, Z% coverage)
- Security:     [PASS/FAIL] (N findings)
- Diff:         [N files changed]
- Target (dev): [VERIFIED/FAILED/NOT PERFORMED/NOT APPLICABLE] — evidence
```
