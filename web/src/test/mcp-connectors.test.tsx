import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp } from "./app";

class QuietEventSource {
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {}
  addEventListener() {}
  close() {}
}

const MCP_CONNECTOR_EMPTY = {
  id: 42,
  kind: "mcp",
  name: "KubbiAI SRE MCP Server",
  owner: "ana",
  team_id: 1,
  base_url: "https://mcp.example.com/mcp",
  auth_scheme: "bearer",
  auth_header: null,
  created_at: "2026-12-07T10:00:00Z",
  operations: [],
  credentials: [{ scope: "team", subject: null, configured: true }],
  mcp: { protocol_version: "2025-03-26", server_info: null, synced_at: null },
};

const MCP_CONNECTOR_SYNCED = {
  ...MCP_CONNECTOR_EMPTY,
  mcp: {
    protocol_version: "2025-03-26",
    server_info: { name: "kubbiai-sre-mcp", version: "1.0.0" },
    synced_at: "2026-12-07T10:01:00Z",
  },
  operations: [
    {
      operation_id: "lookup_service_health",
      method: "READ",
      path: "mcp://lookup_service_health",
      summary: "Inspect Kubernetes pod health",
      read_only: true,
      body: "required",
      parameters: [
        { name: "service", in: "body", required: true, type: "string", enum: ["gateway", "workers"] },
      ],
    },
    {
      operation_id: "trigger_rollback",
      method: "WRITE",
      path: "mcp://trigger_rollback",
      summary: "Roll back a deployment",
      read_only: false,
      body: "required",
      parameters: [
        { name: "service", in: "body", required: true, type: "string", enum: ["gateway", "workers"] },
      ],
    },
  ],
};

describe("Remote MCP Connectors", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("creates a Remote MCP Server from ConnectorDialog without requiring an OpenAPI spec", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /connectors": { data: [] },
      "GET /connectors/catalog": { data: [] },
      "POST /connectors": { status: 201, body: MCP_CONNECTOR_EMPTY },
      "GET /connectors/42": MCP_CONNECTOR_EMPTY,
      "GET /connectors/42/calls": { data: [] },
    });
    renderApp("/conectores");
    await user.click(await screen.findByRole("button", { name: "New connector" }));
    await user.click(screen.getByLabelText(/Remote MCP Server/i));
    expect(screen.queryByLabelText(/OpenAPI 3 specification/i)).toBeNull();
    await user.type(screen.getByLabelText("Name"), "KubbiAI SRE MCP Server");
    const urlInput = screen.getByLabelText(/MCP endpoint URL/i);
    await user.clear(urlInput);
    await user.type(urlInput, "https://mcp.example.com/mcp");
    await user.click(screen.getByRole("button", { name: "Create connector" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/connectors")).toBe(true));
    const createdCall = calls.find((c) => c.method === "POST" && c.path === "/connectors");
    expect(createdCall?.body).toMatchObject({
      name: "KubbiAI SRE MCP Server",
      kind: "mcp",
      base_url: "https://mcp.example.com/mcp",
      auth_scheme: "bearer",
    });
  });

  it("edits a connector's address and deletes the connector", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /connectors/42": MCP_CONNECTOR_EMPTY,
      "GET /connectors/42/calls": { data: [] },
      "PATCH /connectors/42": { ...MCP_CONNECTOR_EMPTY, base_url: "https://mcp2.example.com/mcp", credentials: [] },
      "DELETE /connectors/42": {},
      "GET /connectors": { data: [] },
      "GET /connectors/catalog": { data: [] },
    });
    renderApp("/conectores/42");
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const address = screen.getByLabelText("Address");
    await user.clear(address);
    await user.type(address, "https://mcp2.example.com/mcp");
    expect(screen.getByText("A new address removes the saved keys.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === "/connectors/42")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ base_url: "https://mcp2.example.com/mcp" });

    vi.spyOn(window, "confirm").mockReturnValue(true);
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/connectors/42")).toBe(true));
    expect(await screen.findByText("KubbiAI SRE MCP Server deleted.")).toBeTruthy();
    vi.restoreAllMocks();
  });

  it("syncs MCP tools and runs a read-only tool on ConnectorDetailPage", async () => {
    const user = userEvent.setup();
    let synced = false;
    const { calls } = mockApi({
      "GET /connectors/42": () => (synced ? MCP_CONNECTOR_SYNCED : MCP_CONNECTOR_EMPTY),
      "GET /connectors/42/calls": { data: [] },
      "POST /connectors/42/discover": () => {
        synced = true;
        return MCP_CONNECTOR_SYNCED;
      },
      "POST /connectors/42/call": {
        status: 201,
        body: {
          id: 99,
          connector_id: 42,
          subject: "ana",
          operation_id: "lookup_service_health",
          method: "READ",
          path: "mcp://lookup_service_health",
          status: "done",
          http_status: 200,
          response: '{"service":"workers","status":"degraded"}',
          created_at: "2026-12-07T10:02:00Z",
        },
      },
    });
    renderApp("/conectores/42");
    expect(await screen.findByText("KubbiAI SRE MCP Server")).toBeTruthy();
    const [syncButton] = await screen.findAllByRole("button", { name: "Sync MCP tools" });
    expect(syncButton).toBeTruthy();
    await user.click(syncButton as HTMLElement);

    await waitFor(() => expect(screen.getByText("lookup_service_health")).toBeTruthy());
    expect(screen.getByText("trigger_rollback")).toBeTruthy();

    await user.selectOptions(screen.getByLabelText(/service/i), "workers");
    await user.click(screen.getByRole("button", { name: "Run tool" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/connectors/42/call")).toBe(true));
    const toolCall = calls.find((c) => c.method === "POST" && c.path === "/connectors/42/call");
    expect(toolCall?.body).toEqual({
      operation_id: "lookup_service_health",
      arguments: { service: "workers" },
    });
  });

  it("approves a pending MCP write call directly from Chat", async () => {
    const user = userEvent.setup();
    const session = {
      id: "chat_mcp",
      title: "Rollback workers",
      status: "idle",
      created_at: "2026-12-07T10:00:00Z",
      updated_at: "2026-12-07T10:00:00Z",
      platform_model: null,
    };
    const step = {
      id: "c1",
      name: "c42__trigger_rollback",
      tool: "trigger_rollback · KubbiAI SRE MCP Server",
      status: "pending",
      anchor: 1,
      approval_id: 11,
      args: { service: "workers" },
    };
    const { calls } = mockApi({
      "GET /chat/sessions": { data: [session] },
      "GET /chat/sessions/chat_mcp/context": {
        data: { ...session, messages: [{ role: "user", text: "Roll back workers" }], steps: [step] },
      },
      "GET /integrations/tools/calls/pending": { data: [] },
      "GET /connector-calls/pending": {
        data: [
          {
            id: 11,
            source: "connector",
            connector_id: 42,
            kind: "mcp",
            connector: "KubbiAI SRE MCP Server",
            action: "trigger_rollback",
            label: "trigger_rollback",
            description: null,
            params: { service: "workers" },
            by_agent: true,
            connection: "MCP",
            subject: "ana",
            created_at: "2026-12-07T10:02:00Z",
          },
        ],
      },
      "GET /code/runners": { data: [], local_allowed: true },
      "POST /connector-calls/11/approve": { status: "done" },
      "POST /chat/sessions/chat_mcp/prompt": { status: 202, body: { data: { accepted: true } } },
    });
    renderApp("/chat/chat_mcp");
    const thread = await screen.findByRole("region", { name: "Conversation" });
    await waitFor(() =>
      expect(within(thread).getByRole("region", { name: "Approval: trigger_rollback" })).toBeTruthy(),
    );
    await user.click(within(thread).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/connector-calls/11/approve")).toBe(true));
  });
});
