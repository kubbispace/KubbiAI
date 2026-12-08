---
slug: operator-approval-contract
title: Human Approval Contract for External Actions
description: "Discipline for agents proposing external writes or messages: baseline state checks, approved payload hashing, immutable snapshots, and unknown-state reconciliation."
category: operations
tags:
  - hitl
  - approval
  - operations
  - security
origin: affaan-m/ecc@4adeee6 (skills/operator-approval-loop)
license: MIT
order: 130
---
# Human Approval Contract for External Actions

Use when designing or operating workflows where an agent proposes actions with external side effects (firewall blocks, opening or updating an incident or change request, sending external messages, or mutating production systems).

## Approval lifecycle rules

1. **Baseline gate before proposing:** inspect the target system's current state before opening a new request so duplicate or contradictory proposals are avoided (for example, opening a second incident for the same event or blocking an IP that is already mitigated).
2. **Hash and epoch binding:** every proposal displays exactly what will be executed along with an immutable digest/hash. If the draft changes, the epoch increments and any prior approval becomes invalid.
3. **Immutable snapshot:** execution reads exclusively from the snapshot recorded at approval time — never regenerate text or re-read a mutable draft at dispatch time.
4. **Single dispatch per decision:** claim execution atomically (`claimed → dispatching → delivered`) before calling the external system, closing the database transaction before the network request begins.
5. **Uncertain failures become `unknown`:** if a worker crashes or times out after starting dispatch, record the state as `unknown`. **Never blindly retry** an unknown state: require reconciliation against evidence in the target system to prevent duplicate side effects.

## Visibility boundaries

- Internal approval metadata (approver identity, payload hash, internal audit trail) never appears in external channels or customer-facing outputs.
- No model-triggered code path can approve its own proposal.
