import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AlertSourcesSection } from "../pages/integrations/AlertSources";
import { mockApi, renderApp } from "./app";

const ARTEX_CATALOG = {
  eligible: { incident: [3], siem_alert: [3] },
  kinds: [
    {
      kind: "artex",
      name: "ARTEX Security",
      category: "Red Team & ASM",
      item_type: "incident",
      available: true,
      summary: "Asset Graph, evidence-backed vulnerability findings, and HITL-governed retests.",
      permissions: "ARTEX panel credentials.",
      fields: [
        { key: "base_url", label: "ARTEX Panel URL", type: "url", required: true, default: null, hint: null, placeholder: "https://artex.internal:8787", options: [] },
        { key: "username", label: "Username", type: "string", required: true, default: "ARTEX", hint: null, placeholder: null, options: [] },
        { key: "password", label: "Password", type: "secret", required: true, default: null, hint: null, placeholder: null, options: [] },
        { key: "webhook_secret", label: "Webhook secret", type: "secret", required: false, default: null, hint: "Optional shared secret", placeholder: null, options: [] },
      ],
      every_seconds: 60,
      has_limits: true,
      reads_alerts: true,
      edges: true,
      actions: [
        { id: "list_assets", label: "Query Asset Graph", description: "Query assets", write: false, params: [] },
        { id: "asset_counts", label: "Asset counts by type", description: "Counts", write: false, params: [] },
        { id: "list_findings", label: "Search vulnerability findings", description: "Findings", write: false, params: [] },
        { id: "get_finding", label: "Get finding & report detail", description: "Detail", write: false, params: [] },
        { id: "search_traffic", label: "Search recorded HTTP traffic", description: "Traffic", write: false, params: [] },
        { id: "list_tasks", label: "List assessment tasks", description: "Tasks", write: false, params: [] },
        { id: "start_finding_retest", label: "Retest finding (post-fix / WAF)", description: "Retest", write: true, params: [] },
        { id: "create_task", label: "Create scoped assessment task", description: "Task", write: true, params: [] },
      ],
    },
  ],
  sources: [
    {
      id: 42,
      kind: "artex",
      name: "ARTEX Security · Red Team & ASM",
      base_url: "https://artex.internal:8787",
      config: { base_url: "https://artex.internal:8787", username: "ARTEX" },
      team_id: 3,
      team_name: "SecOps",
      item_type: "incident",
      settings: { min_severity: "medium", edge: "central" },
      enabled: true,
      has_credential: true,
      webhook_url: "/kubbi/platform/api/integrations/alert-sources/42/webhook",
      cursors: {},
      last_poll_at: "2026-12-08T12:00:00Z",
      last_error: null,
      last_count: 3,
      total_count: 3,
      opened: 3,
      sla: true,
      created_by: "ana",
      version: 1,
    },
  ],
  item_types: ["siem_alert", "incident"],
  read_seconds: 60,
  demo: null,
};

describe("ARTEX Security in AlertSources UI", () => {
  it("renders ARTEX card with collapsible actions, webhook InfoTip, and optional webhook_secret in connect dialog", async () => {
    mockApi({
      "GET /integrations/alert-sources": ARTEX_CATALOG,
      "GET /integrations/edges": {
        data: [{ key: "central", name: "Central Cluster", description: null, central: true, enabled: true, online: true, executors: [], connections: {}, token: null }],
        can_manage: true,
      },
      "GET /integrations/tools/calls/pending": { data: [] },
    });

    renderApp("/integrations", <AlertSourcesSection />);

    expect(await screen.findByText("ARTEX Security")).toBeTruthy();
    expect(screen.getByText("Red Team & ASM")).toBeTruthy();

    // Only first 6 action chips shown initially; clicking "+2 more" reveals HITL write actions.
    expect(screen.queryByText(/Retest finding/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "+2 more" }));
    expect(screen.getByText(/Retest finding/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show fewer" })).toBeTruthy();

    // Real-time webhook URL lives cleanly inside an InfoTip popover.
    await userEvent.click(screen.getByRole("button", { name: "Real-time webhook push URL" }));
    expect(screen.getByText(/\/kubbi\/platform\/api\/integrations\/alert-sources\/42\/webhook/)).toBeTruthy();
    expect(screen.getByText(/X-Webhook-Secret/)).toBeTruthy();

    // Connect dialog allows submitting without optional webhook_secret.
    await userEvent.click(screen.getByRole("button", { name: "Connect another team" }));
    const urlInput = await screen.findByLabelText(/ARTEX Panel URL/i);
    const pwdInput = screen.getByLabelText(/^Password/i);
    await userEvent.type(urlInput, "https://artex-lab.internal:8787");
    await userEvent.type(pwdInput, "super-secret-pass");

    await waitFor(() => {
      const connectBtn = screen.getByRole("button", { name: "Connect" }) as HTMLButtonElement;
      expect(connectBtn.disabled).toBe(false);
    });
  });
});
