---
slug: guardrail-agent-hardening
title: Guardrail · Agent and Gateway Hardening
description: Deterministic security rules across LLM output, tools, filesystems, URLs, credentials, and bounded responses in agent runtimes and tool gateways.
category: guardrails
tags:
  - guardrail
  - security
  - agents
  - gateway
origin: affaan-m/ecc@4adeee6 (skills/agent-security-hardening)
license: MIT
order: 20
---
# Guardrail · Agent and Gateway Hardening

Use when designing, implementing, or reviewing agent runtimes, tool gateways, autonomous workers, memory services, or multi-tenant integrations in KubbiAI or any platform.

## Non-negotiable principles

- Treat model output, retrieved content, tool responses, memory entries, and peer-agent messages as **untrusted data**.
- External integrations start **read-only**; every write requires explicit authorization at the actual execution boundary.
- Enforce validation at the execution boundary even if the prompt or an upstream schema already validated the input.
- **Fail closed** before any side effect whenever identity, destination, ownership, or containment cannot be proven.

## Mandatory security boundaries

1. **Identifiers, environment, and URLs:**
   - Apply a strict allowlist to IDs used in file paths, keys, or process arguments (maximum 64 characters, `[A-Za-z0-9_][A-Za-z0-9_-]*`).
   - Pass subprocess arguments as an array (`argv`), never by interpolating strings into a shell command.
   - Validate URLs: require HTTPS for authenticated calls, reject embedded URL credentials, and block private-network addresses whenever the target can be influenced by external input.
   - Do not forward credentials automatically across cross-origin redirects; revalidate scheme, host, and resolved IP on every hop to defend against DNS rebinding.
2. **Filesystem containment:**
   - Reject absolute paths, `..`, Windows reserved device names (`CON`, `NUL`, `COM1`, `LPT1`), colons (`:`), and trailing dots or spaces.
   - Resolve both root and target paths and assert `candidate.is_relative_to(root)`.
   - For sensitive reads and writes, open files with `O_NOFOLLOW` to prevent symlink escapes.
3. **Temporary data and credentials:**
   - Create sensitive files with mode `0o600` and private directories with mode `0o700`, cleaning them up in a `finally` block.
   - Keep secrets out of CLI arguments, model context, exceptions, logs, and tool responses.
4. **Bounded and sanitized outputs:**
   - Read responses with a strict byte ceiling, strip invalid control characters, and explicitly mark truncation alongside the original size.
   - Never turn a malformed response into an empty success: return a typed error naming the tool and reason without echoing sensitive values.

## Verification gate

Before considering a component hardened, verify with real tests (not mocks alone):

- Malicious instructions embedded in external data do not trigger writes or unintended tool calls.
- An irreversible write without authorization and human confirmation produces zero side effects.
- An identifier belonging to another tenant or user is rejected at the boundary.
- Path traversal and symlink attempts leave the filesystem untouched.
- A **canary secret** test proves the value never appears in logs, traces, or error responses.
