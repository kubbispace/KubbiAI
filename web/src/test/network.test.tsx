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

const POLICY = { preset: true, agent: "admin", team_rules: "yes", deny: [], max_days: 30, learning: false, version: 1, preset_version: "2026.12" };
const PRESET = { id: "preset:registry.npmjs.org", scope: "preset", host: "registry.npmjs.org", subdomains: false, path_prefix: null, methods: "read", phase: "prepare", reason: "Package registries preset 2026.12", expires_at: null };
const BLOCKED = {
  id: 1,
  host: "nexus.acme.example",
  port: 443,
  method: "GET",
  path: "/repository/npm/left-pad",
  phase: "prepare",
  step: "npm ci",
  count: 2,
  first_seen: "2026-12-07T10:00:00Z",
  last_seen: "2026-12-07T10:05:00Z",
  suggestion: { host: "nexus.acme.example", subdomains: false, path_prefix: null, methods: "read" },
};
const PENDING = {
  id: 5,
  requested_by: "bruno",
  scope: "repository",
  team_id: 3,
  repo: "acme/api",
  host: "api.github.com",
  subdomains: false,
  path_prefix: null,
  methods: "read",
  phase: "agent",
  duration: "run",
  days: null,
  reason: "release notes",
  status: "pending",
  approver: "tech_lead",
  created_at: "2026-12-07T10:00:00Z",
};

describe("Network", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("turns a blocked connection into the narrowest rule and decides a request", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /network/policy": POLICY,
      "GET /network/rules": { data: [], total: 0, page: 0 },
      "GET /network/requests": { data: [PENDING], total: 1, page: 0 },
      "GET /network/effective": { data: [PRESET], policy: POLICY },
      "GET /network/observed": { data: [BLOCKED], total: 1, page: 0 },
      "POST /network/rules": { status: 201, body: { rule: { ...PRESET, id: 9, scope: "repository", host: "nexus.acme.example" }, request: null } },
      "POST /network/requests/5/decision": { ...PENDING, status: "approved" },
    });
    renderApp("/rede");
    expect(await screen.findByText("Organization policy")).toBeTruthy();
    await user.selectOptions(screen.getByLabelText("Team"), "3");
    await user.type(screen.getByLabelText("Repository"), "acme/api");
    expect(await screen.findByText("registry.npmjs.org")).toBeTruthy();
    await user.click(await screen.findByRole("button", { name: "Allow" }));
    const dialog = await screen.findByRole("dialog");
    expect((within(dialog).getByLabelText("Host") as HTMLInputElement).value).toBe("nexus.acme.example");
    await user.type(within(dialog).getByLabelText("Reason"), "npm mirror");
    await user.click(within(dialog).getByRole("button", { name: "Add rule" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/network/rules")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/network/rules")?.body).toMatchObject({
      scope: "repository",
      team_id: 3,
      repo: "acme/api",
      host: "nexus.acme.example",
      methods: "read",
      phase: "prepare",
      reason: "npm mirror",
    });
    await user.click(await screen.findByRole("button", { name: "Approve api.github.com" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/network/requests/5/decision")).toBe(true));
    expect(calls.find((c) => c.path === "/network/requests/5/decision")?.body).toEqual({ approve: true });
  });
});
