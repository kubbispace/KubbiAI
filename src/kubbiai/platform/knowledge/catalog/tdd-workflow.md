---
slug: tdd-workflow
title: TDD Workflow · Test Before Implementation
description: Guides development through red-green-refactor cycles with unit and integration tests and at least 80% coverage on modified code.
category: quality
tags:
  - tdd
  - testing
  - quality
origin: affaan-m/ecc@4adeee6 (skills/tdd-workflow + rules/common/testing.md)
license: MIT
order: 60
---
# TDD Workflow · Test Before Implementation

Use when implementing a new feature, fixing a bug, or refactoring critical domain rules.

## Mandatory cycle (Red → Green → Refactor)

1. **Define the contract first:** spell out inputs, outputs, expected error cases, and edge cases.
2. **Write the failing test (Red):** create a test that proves the desired behavior or reproduces the bug; **run it and confirm it fails for the right reason**.
3. **Implement the minimum to pass (Green):** write only the code needed to turn the test green, without introducing speculative abstractions.
4. **Refactor on green (Refactor):** remove duplication, improve naming and readability, and re-run the test suite.

## What to test for real

- **Observable behavior**, never private internal details or literal documentation text.
- **Mandatory edge cases:** empty or null inputs, size limits, permission and cross-tenant errors, idempotency, and external dependency failures.
- **Isolation:** every test sets up its own state and does not depend on execution order.
- **Coverage target:** ≥ 80% on modified code (and 100% on authorization and security rules).

## Avoid

- Writing implementation first and bolting on mocks that merely mirror the implementation.
- Loosening assertions or marking tests with `skip` just to make a build pass.
