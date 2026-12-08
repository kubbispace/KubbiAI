---
slug: architecture-decision-records
title: Architecture Decision Records (ADR)
description: Captures durable technical decisions in numbered ADRs with context, concrete decisions, rejected alternatives, accepted risks, and verifiable consequences.
category: quality
tags:
  - adr
  - architecture
  - documentation
origin: affaan-m/ecc@4adeee6 (skills/architecture-decision-records)
license: MIT
order: 90
---
# Architecture Decision Records (ADR)

Use when choosing technologies, defining boundaries between modules, changing the security or data model, or deciding trade-offs that are expensive to reverse.

## Minimum ADR structure

1. **Header:** sequential number, concise present-tense title, `Status` (`proposed`, `accepted`, `superseded by ADR NNNN`), date, and references consulted.
2. **Context:** the concrete problem that triggered the decision, environment or security constraints, and observed facts.
3. **Decision:** an explicit blueprint of what will be built — contracts, numeric limits, permissions, and failure modes (*fail closed* vs. *fail open*).
4. **Rejected alternatives:** at least one real alternative considered and the concrete reason it was ruled out (prevents revisiting the same debate months later).
5. **Accepted risks and consequences:** what changes in the system, what is explicitly out of scope for this version, and how to validate it in production.

## Writing rules

- Be concise and concrete: prefer rule tables and contracts over generic prose.
- Never delete an old ADR: mark it as `superseded` pointing to the replacement number.
- Update the architecture index (`docs/architecture/catalog.md` or `README.md`) in the same change.
