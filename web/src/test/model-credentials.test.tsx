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

const POLICY = {
  areas: { personal: ["personal", "team", "organization"], engineering: ["organization", "team", "personal"], soc: ["organization"] },
  allowed_domains: [],
  auth_kinds: { personal: ["api_key", "openrouter_oauth"], team: ["api_key", "anthropic_wif", "openai_wif"], organization: ["api_key", "anthropic_wif", "openai_wif"] },
  key_max_age_days: null,
  version: 1,
};

const IDENTITY = {
  data: {
    anthropic_wif: {
      configured: true,
      issuer: "https://kubernetes.default.svc.cluster.local",
      subject: "system:serviceaccount:kubbiai:kubbiai-gateway",
      audience: ["https://api.anthropic.com"],
      kid: "k1",
      default_audience: "https://api.anthropic.com",
    },
    openai_wif: { configured: false, issuer: null, subject: null, audience: null, kid: null, default_audience: "https://api.openai.com/v1" },
  },
};

const CONNECTION = { id: 7, name: "Anthropic (cluster)", kind: "anthropic_wif", status: "active", config: { organization_id: "1b4e28ba-2fa1-11d2-883f-0016d3cca427", federation_rule_id: "fdrl_01" }, providers: 0, version: 1 };

const routes = (extra: Record<string, unknown> = {}) => ({
  "GET /models/providers": { data: [] },
  "GET /models/policy": POLICY,
  "GET /models/catalog": { data: [] },
  "GET /models/identity": IDENTITY,
  "GET /models/connections": { data: [] },
  ...extra,
});

describe("Keyless model credentials", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("registers a connection with what to copy to the vendor and no secret", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi(routes({ "POST /models/connections": { status: 201, body: CONNECTION } }));
    renderApp("/modelos");
    await user.click(await screen.findByRole("button", { name: "New connection" }));
    const dialog = await screen.findByRole("dialog");
    // The pod's own identity, ready to paste in the vendor's console.
    expect(within(dialog).getByText("system:serviceaccount:kubbiai:kubbiai-gateway")).toBeTruthy();
    expect(within(dialog).getByText("https://kubernetes.default.svc.cluster.local")).toBeTruthy();
    await user.type(within(dialog).getByLabelText("Name"), "Anthropic (cluster)");
    await user.type(within(dialog).getByLabelText("Organization ID"), CONNECTION.config.organization_id);
    await user.type(within(dialog).getByLabelText("Federation rule ID"), "fdrl_01");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/models/connections")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/models/connections")?.body).toEqual({
      name: "Anthropic (cluster)",
      kind: "anthropic_wif",
      config: { organization_id: CONNECTION.config.organization_id, federation_rule_id: "fdrl_01" },
    });
  });

  it("adds a team provider on the organization's connection, without a key", async () => {
    const user = userEvent.setup();
    const created = { id: 11, scope: "team", team_id: 3, name: "Claude do time", kind: "anthropic", base_url: "https://api.anthropic.com/v1", auth: "anthropic_wif", connection_id: 7, target: { workspace_id: "wrkspc_secops" }, has_credential: true, version: 1 };
    const { calls } = mockApi(routes({ "GET /models/connections": { data: [CONNECTION] }, "POST /models/providers": { status: 201, body: created } }));
    renderApp("/modelos");
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: /Team/ }));
    await user.click(await within(dialog).findByRole("button", { name: "Organization connection, no key" }));
    // No key, URL or preset to fill in this mode.
    expect(within(dialog).queryByLabelText("API key")).toBeNull();
    expect(within(dialog).queryByLabelText("Base URL")).toBeNull();
    await user.clear(within(dialog).getByLabelText("Name"));
    await user.type(within(dialog).getByLabelText("Name"), "Claude do time");
    await user.selectOptions(within(dialog).getByLabelText("Connection"), "7");
    await user.selectOptions(within(dialog).getByLabelText("Team"), "3");
    await user.type(within(dialog).getByLabelText(/Workspace ID/), "wrkspc_secops");
    await user.click(within(dialog).getByRole("button", { name: "Add provider" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/models/providers")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/models/providers")?.body).toEqual({
      scope: "team",
      team_id: 3,
      name: "Claude do time",
      connection_id: 7,
      target: { workspace_id: "wrkspc_secops" },
    });
  });

  it("offers Connect OpenRouter in Preferences when the policy allows it", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const { calls } = mockApi(routes({ "POST /models/openrouter/start": { url: "https://openrouter.ai/auth?state=x" }, "GET /models/preferences/me": { choice: null } }));
    renderApp("/preferencias");
    await user.click(await screen.findByRole("button", { name: "Connect OpenRouter" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/models/openrouter/start")).toBe(true));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://openrouter.ai/auth?state=x"));
  });
});
