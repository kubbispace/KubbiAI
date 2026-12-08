---
slug: agent-evaluation-harness
title: Agent Evaluation and Tool Contracts (Evals)
description: How to design predictable agent tools, measure reliability with capability and regression evals (pass@k), and validate prompt or skill changes before promotion.
category: operations
tags:
  - evals
  - agents
  - harness
  - quality
origin: affaan-m/ecc@4adeee6 (skills/eval-harness + skills/agent-harness-construction)
license: MIT
order: 140
---
# Agent Evaluation and Tool Contracts (Evals)

Use when creating or refining prompts, skills, MCP/gateway tools, or autonomous agent workflows in KubbiAI or any agent platform.

## Tool and observation contract

- **Stable names and narrow inputs:** prefer typed, purpose-built tools for critical actions over generic tools that accept arbitrary commands.
- **Actionable observation in every response:** return a consistent structure (`status`, concise summary, artifact/resource IDs, and clear next steps).
- **Clear error recovery:** every error path must state the probable cause, whether retrying is safe, and an explicit stop condition (never return opaque errors that drive infinite loops).
- **Context budget:** keep the system prompt minimal and invariant; load skills and large documents on demand by reference.

## Evaluating before promoting changes

Always maintain two separate test suites built from anonymized real-world cases:

- **Capability evals:** measure what the agent should now be able to solve (`pass@k` — at least one correct run out of `k`).
- **Regression and safety evals:** measure invariants that must never break (`pass^k` — all `k` runs correct), including prompt-injection resilience and scope-isolation checks.

## Promotion rule

Promote a new skill, prompt, or playbook version only after demonstrating measurable improvement on the evaluation suite without increasing noise, disproportionate cost, or security risk — documenting both the benchmark results and the rollback path.
