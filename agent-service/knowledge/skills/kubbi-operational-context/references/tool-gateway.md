# KubbiAI Tool Gateway & Cluster Zone Executors

This reference summarizes how the KubbiAI Tool Gateway routes tool calls, enforces approvals, and coordinates cluster/zone executors.

## Architecture Overview

1. **Control Plane (KubbiAI API + Gateway)**:
   - Authenticates users via standard OIDC (or local demo mode in development).
   - Serves the web SPA at `/kubbi/app`, platform API at `/kubbi/platform/api`, auth flows at `/kubbi/auth/start` and `/kubbi/login`, workspaces at `/kubbi/workspaces`, and operator approvals at `/kubbi/approvals`.
   - Exposes stateless Streamable HTTP MCP endpoints (`/kubbi/mcp/<workspace_id>`) to managed agent runtimes.

2. **Tool Gateway Execution Model**:
   - All connector actions pass through fair queueing with administrator-configured concurrency limits per source and per zone.
   - Read-only actions execute immediately and return `{ status, result, partial }`.
   - Mutating/write actions pause in `awaiting_approval` until an authorized operator approves or rejects them out-of-band.
   - Idempotency keys prevent duplicate execution across agent retries or runtime restarts.

3. **Cluster / Zone Tool Executor (`kubbiai tool-executor`)**:
   - Stateless Kubernetes worker running inside each private cluster or network zone.
   - Started with:
     `kubbiai tool-executor --zone <zone> --platform <gateway-url> --token-file /run/executor/token`
   - Supports multiple zones in one deployment via `--zone zone-a,zone-b --token-dir /run/executor` (one file per zone name).
   - Watches token file stat metadata so rotated Kubernetes Secrets take effect without restarting pods.
   - Uses outbound HTTPS only (`POST /kubbi/platform/executors/<zone>/claim` and `POST /kubbi/platform/executors/<zone>/calls/<call_id>`).

4. **Multi-Zone Fan-Out**:
   - Supported read queries (such as log searches) can target specific zones or all authorized zones simultaneously.
   - Responses include per-zone status so partial availability (for example, one offline zone executor or one timed-out cluster) is visible to both the agent and the user.
   - Always check whether all requested zones responded before concluding that an indicator is absent.

5. **Code Execution Runners (`kubbi runner`)**:
   - Separate from connector executors, KubbiAI runs AI-generated Python and Bash scripts in network-isolated sandboxes using cluster runner pools (`--isolation kubernetes` or `--warm-pool`) or personal container runners (`podman`/`docker`).
   - Cluster runner tokens use the `kbai_` prefix and execute jobs in a locked namespace (such as `kubbiai-jobs`) with `PodSecurity: restricted` and deny-all NetworkPolicies.

## Operational Verification Checklist

- Confirm authorized tools and connector actions with `context` before calling them.
- Verify time windows and filters in `result.query` before summarizing counts or trends.
- Distinguish `awaiting_approval`, `denied`, `timeout`, and `0 records`.
- When reporting findings across multiple zones, list which zones responded and which (if any) failed or timed out.
- Never claim a write action has taken effect until the operator approves it and `job` confirms `status: "succeeded"`.
