---
slug: search-first
title: Research Real Implementations Before Coding
description: Requires checking the repository and proven open-source ecosystems (official SDKs, MIT/Apache references) before building custom code or abstractions from scratch.
category: quality
tags:
  - research
  - architecture
  - oss
origin: affaan-m/ecc@4adeee6 (skills/search-first)
license: MIT
order: 80
---
# Research Real Implementations Before Coding

Use before starting a new integration, selecting a library, designing a new module, or proposing an architectural pattern.

## Mandatory research order

1. **Inside this repository:** search existing utilities, contracts, ADRs, and established patterns (`rg`) so you never duplicate what already exists.
2. **Official SDKs and documentation:** confirm real fields, limits, error codes, and authentication models — never guess API contracts from memory.
3. **Proven open-source references:** inspect how mature projects solve the same problem using compatible licenses (prefer MIT or Apache-2.0).
4. **Mainstream sanity check:** be skeptical of approaches found only in niche edge cases; prefer patterns proven in production.

## Decision matrix

| Signal | Decision |
| --- | --- |
| Mature, actively maintained MIT/Apache solution | **Adopt** directly |
| Strong foundation with a small gap for our domain | **Extend / wrap** behind a port |
| Restrictive license (AGPL/GPL/EE/proprietary) | **Study the pattern only** and implement cleanly from scratch |
| Nothing meets the requirements | **Build**, explicitly documenting what was evaluated and discarded |

## Honesty rule

State clearly what was verified against real code or documentation and what could not be verified (due to missing access or environment). Never present assumptions about license tiers, API limits, or production behavior as confirmed facts.
