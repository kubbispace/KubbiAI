# Security Policy

KubbiAI is designed for operating AI agents against sensitive engineering and security infrastructure. We take vulnerability reports seriously and appreciate responsible disclosure from the community.

---

## Supported Versions

Security fixes are applied to the `main` branch and included in the latest minor release.

| Version | Supported |
| --- | --- |
| `0.1.x` (`main`) | Yes |
| Earlier snapshots | No |

---

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues, pull requests, or discussions.**

Instead, report vulnerabilities privately using one of the following channels:
1. **GitHub Security Advisories (preferred):** Navigate to the repository's **Security** tab and select **"Report a vulnerability"** to open a confidential advisory.
2. **Direct maintainer contact:** If you cannot use GitHub Security Advisories, contact the repository maintainers via the security contact address listed on the GitHub organization profile.

### What to Include
To help us triage and reproduce the issue quickly, please include:
- Affected component and version/commit SHA (e.g., `src/kubbiai/gateway.py`, `cli/`, `web/`, `deploy/helm/kubbiai`)
- Clear step-by-step reproduction instructions or a minimal proof of concept
- Expected vs. actual security boundary behavior and potential impact
- Any suggested remediation or mitigation, if you have one

### Response Targets
- **Acknowledgement:** within 3 business days
- **Initial triage & severity assessment:** within 7 business days
- **Remediation & coordinated disclosure:** prioritized by severity, with credit given to the reporter unless anonymity is requested

---

## Security Architecture & Invariants

KubbiAI enforces defense-in-depth across identity, tool execution, skills, code sandboxes, and dashboards:

1. **Per-Request OIDC Verification:** Access tokens are verified on every request (RS256 signature via JWKS, `exp`, `iat`, `iss`, `aud`, and configured subject claim). Browser login enforces `state`, `nonce`, PKCE (`S256`), `HttpOnly` session cookies, and `Origin`/CSRF validation. Session tokens are encrypted at rest with Fernet.
2. **Mandatory Human-in-the-Loop (HITL) Write Approvals:** Any connector action marked `write: true` (or mutating OpenAPI operation) enters `pending_approval` and cannot execute until approved by the requesting human or an administrator. All model, MCP, sandbox, and `X-Tool-Caller: agent` paths are strictly blocked from approving write actions.
3. **Scoped, Guarded Tool Gateway:** Connectors validate URLs (`https` required in production; loopback/link-local/metadata IPs blocked), enforce parameter guards before queuing, redact secrets from echoed responses, and isolate network-segmented tools behind stateless outward-polling `kubbiai tool-executor` workers.
4. **Deterministic Skill & Knowledge Guardrails:** All curated and user-authored skills are scanned at load and write time for apparent secrets, hidden Unicode / Trojan Source bidirectional overrides (`bidi_override`) and control characters (`control_char`), prompt-override directives, approval-bypass instructions, secret-exfiltration commands, and remote pipe-to-shell patterns.
5. **Zero-Network Code Sandboxes:** AI-generated Python and Bash jobs execute in ephemeral non-root containers or pods (`runAsNonRoot`, `readOnlyRootFilesystem`, `allowPrivilegeEscalation: false`, `capabilities: drop [ALL]`, seccomp `RuntimeDefault`, optional `gVisor` `RuntimeClass`) with deny-all `NetworkPolicy` (no egress, including DNS) and no mounted service account tokens or secrets.
6. **Opaque-Origin HTML Dashboards:** Model-generated HTML dashboards render inside sandboxed iframes with an opaque origin and a network-blocking Content Security Policy (`connect-src 'none'`), preventing access to session cookies, platform APIs, or external hosts. Saved dashboards always re-execute read-only queries under the viewing user's own permissions.

---

## Hardening Reminders for Operators

- **Never expose `--demo` mode:** `make demo` / `--demo` uses synthetic keys and allows plaintext HTTP on loopback (`127.0.0.1`) solely for local evaluation. Production deployments must run with `KUBBI_MODE=production` behind TLS.
- **Inject secrets externally:** Do not commit credentials, OIDC client secrets, Fernet keys, database URLs, or executor tokens to Git. Inject them from Kubernetes Secrets or an external secret manager and rotate them regularly.
- **Enforce NetworkPolicies:** The provided Helm charts and `deploy/code-runners/pool.yaml` assume a Kubernetes CNI that enforces `NetworkPolicy` (and optionally Cilium FQDN egress policies).
- **Review OpenAPI specs & custom skills:** Even with automated guardrails, treat external API responses and uploaded documents as untrusted data, never trusted system instructions.
