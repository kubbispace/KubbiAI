import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { SecuritySurfacePage } from "../pages/security/SecuritySurfacePage";
import { mockApi, renderApp } from "./app";

const SUMMARY = {
  assets_total: 4,
  assets_by_type: { root_domain: 1, subdomain: 2, ip: 1 },
  findings_total: 2,
  findings_open: 1,
  findings_by_severity: { critical: 1 },
  investigations_total: 1,
  investigations_active: 1,
  pending_verifications: 1,
  open_questions: 1,
  scopes_total: 2,
  artex_connected: true,
};

const ASSET = {
  id: 1,
  team_id: 3,
  edge: "zone-3",
  type: "subdomain",
  value: "zone-3-app-api-09.kubbiai.example",
  fingerprint: "abc",
  source: "artex",
  attrs: { dns: { ips: ["203.0.113.45"] }, http: { status_code: 200 }, tls: { protocol: "TLSv1.3" } },
  risk_score: 90,
  findings_count: 1,
  first_seen_at: "2026-12-08T12:00:00Z",
  last_seen_at: "2026-12-08T12:05:00Z",
};

const FINDING = {
  id: 10,
  team_id: 3,
  asset_id: 1,
  asset: { id: 1, type: "subdomain", value: "zone-3-app-api-09.kubbiai.example", edge: "zone-3" },
  investigation_id: 1,
  work_item_key: "SECOPS-1",
  external_source: "artex",
  external_id: "101",
  title: "Unauthenticated internal metrics endpoint exposed on API edge",
  vuln_class: "Broken Access Control",
  severity: "critical",
  status: "confirmed",
  poe_level: 3,
  summary: "GET /internal/metrics returns 200 OK without auth.",
  counterevidence: "Database subnet unreachable from zone-3.",
  remediation_md: null,
  created_by: "integration:artex",
  created_at: "2026-12-08T12:00:00Z",
  updated_at: "2026-12-08T12:05:00Z",
  verifications: [
    {
      id: 77,
      team_id: 3,
      finding_id: 10,
      requested_by: "demo-secops",
      by_agent: true,
      status: "pending_approval",
      approved_by: null,
      notes: "Verify ingress block before closing SECOPS-1",
      evidence_id: null,
      artex_call_id: null,
      created_at: "2026-12-08T12:05:00Z",
      decided_at: null,
    },
  ],
  evidence: [
    {
      id: 50,
      team_id: 3,
      asset_id: 1,
      investigation_id: 1,
      finding_id: 10,
      kind: "http_exchange",
      title: "Captured HTTP 200 on /internal/metrics",
      summary: "Perimeter receipt.",
      payload: { status: 200 },
      content_sha256: "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
      created_by: "ana",
      created_at: "2026-12-08T12:00:00Z",
    },
  ],
};

const INVESTIGATION = {
  id: 1,
  team_id: 3,
  work_item_key: "SECOPS-1",
  kind: "soc_incident",
  title: "Perimeter Exposure · zone-3-app-api-09",
  goal: "Correlate alerts and prove containment.",
  status: "waiting_operator",
  coverage: {
    nodes_total: 3,
    goals_total: 1,
    goals_done: 0,
    hypotheses_total: 1,
    hypotheses_resolved: 1,
    checks_total: 0,
    facts_count: 1,
    findings_count: 0,
    counterevidence_count: 1,
    mitigations_count: 0,
    open_questions: 1,
    coverage_pct: 50,
  },
  created_by: "ana",
  created_at: "2026-12-08T12:00:00Z",
  updated_at: "2026-12-08T12:05:00Z",
  nodes: [
    { id: 1, investigation_id: 1, kind: "goal", status: "running", title: "Confirm exposure", detail: null, asset_id: 1, evidence_id: null, answer: null, answered_by: null, answered_at: null, created_by: "ana", created_at: "2026-12-08T12:00:00Z" },
    { id: 2, investigation_id: 1, kind: "side_question", status: "pending", title: "Enforce mTLS immediately?", detail: null, asset_id: null, evidence_id: null, answer: null, answered_by: null, answered_at: null, created_by: "ana", created_at: "2026-12-08T12:01:00Z" },
  ],
  edges: [],
  evidence: [],
  findings: [],
};

describe("Native SecuritySurfacePage (Dual-Graph UI)", () => {
  it("supports Asset Graph enrichment, HITL finding verification, investigation side-questions, and live scope check", async () => {
    const { calls } = mockApi({
      "GET /security/summary": SUMMARY,
      "GET /security/assets": { data: [ASSET] },
      "GET /security/assets/graph": { nodes: [ASSET], edges: [] },
      "POST /security/assets/1/enrich": { asset: ASSET, evidence: FINDING.evidence[0], edges_created: 1 },
      "POST /security/artex/sync": { ok: true, assets_synced: 6, findings_synced: 3 },
      "GET /security/findings": { data: [FINDING] },
      "GET /security/findings/10": FINDING,
      "POST /security/verifications/77/approve": { ...FINDING.verifications[0], status: "verified_fixed" },
      "GET /security/investigations": { data: [INVESTIGATION] },
      "GET /security/investigations/1": INVESTIGATION,
      "POST /security/investigations/1/nodes/2/answer": { ...INVESTIGATION.nodes[1], status: "done", answer: "Stage first" },
      "GET /security/scopes": {
        data: [{ id: 1, team_id: 3, edge: "zone-3", kind: "domain", pattern: "*.kubbiai.example", effect: "allow", notes: "Authorized", created_by: "ana", created_at: "2026-12-08T12:00:00Z" }],
      },
      "POST /security/scopes/check": { target: "169.254.169.254", allowed: false, reason: "blocked_metadata_or_link_local", matched_scope_id: null, matched_pattern: null },
    });

    renderApp("/superficie", <SecuritySurfacePage />);

    // 1. Asset Graph tab + Enrich + Hybrid Sync ARTEX.
    expect(await screen.findByText("zone-3-app-api-09.kubbiai.example")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Enrich" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/security/assets/1/enrich")).toBe(true));
    await userEvent.click(screen.getByRole("button", { name: "Sync ARTEX" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/security/artex/sync")).toBe(true));

    // 2. Findings & Retests tab -> Receipts & HITL approve.
    await userEvent.click(screen.getByRole("tab", { name: /Findings & Retests/i }));
    expect(await screen.findByText(/Unauthenticated internal metrics endpoint/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Receipts & lineage" }));
    expect(await screen.findByText(/sha256:abcdef012345/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Approve & verify" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/security/verifications/77/approve")).toBe(true));

    // 3. Investigations tab -> Answer operator side-question.
    await userEvent.click(screen.getByRole("tab", { name: /Investigations/i }));
    expect(await screen.findByText("Enforce mTLS immediately?")).toBeTruthy();
    await userEvent.type(screen.getByPlaceholderText(/Answer operator side-question/i), "Stage behind Cloudflare Access first");
    await userEvent.click(screen.getByRole("button", { name: "Submit answer" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/security/investigations/1/nodes/2/answer")).toBe(true));

    // 4. Target Scopes & Guardrails tab -> Live Scope Gate check.
    await userEvent.click(screen.getByRole("tab", { name: /Target Scopes & Guardrails/i }));
    await userEvent.type(await screen.findByPlaceholderText(/169\.254\.169\.254/i), "169.254.169.254");
    await userEvent.click(screen.getByRole("button", { name: "Check target" }));
    expect(await screen.findByText(/blocked_metadata_or_link_local/)).toBeTruthy();
  });
});
