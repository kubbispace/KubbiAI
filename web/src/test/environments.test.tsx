import { screen, waitFor } from "@testing-library/react";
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

const VIEW = {
  repo: "acme/api",
  sha: "0123456789abcdef0123456789abcdef01234567",
  environment: {
    tools: { node: { version: "20.11.0", source: ".nvmrc" }, pnpm: { version: "9.15.0", source: "package.json packageManager" } },
    installs: [{ dir: ".", run: "pnpm install --frozen-lockfile", source: "pnpm-lock.yaml" }],
    setup: null,
    checks: [],
    hints: [
      { name: "test", run: "pnpm test", source: "package.json scripts" },
      { name: "pnpm", run: "pnpm e2e", source: ".github/workflows/ci.yml" },
    ],
    services: [],
    warnings: ["compose_without_services"],
  },
  last_workspace: { id: 4, kind: "code", state: "failed", error: "prepare failed: pnpm ERR", prepare_seconds: null },
};

describe("Environments", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("searches repositories page by page and shows what the workspace installs and runs", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /repos": (call: { path: string }) => ({ data: [{ id: 1, full_name: "acme/api" }], total: 45, path: call.path }),
      "GET /workspaces/environment": VIEW,
    });
    renderApp("/ambientes");
    await screen.findByRole("button", { name: "acme/api" });
    expect(screen.getByText("1 / 3")).toBeTruthy();
    await user.type(screen.getByRole("textbox", { name: "Search repositories" }), "api");
    await waitFor(() => expect(calls.some((c) => c.method === "GET" && c.path === "/repos")).toBe(true));
    await user.click(screen.getByRole("button", { name: "acme/api" }));
    expect(await screen.findByText("20.11.0")).toBeTruthy();
    expect(screen.getByText(".nvmrc")).toBeTruthy();
    expect(screen.getByText("pnpm install --frozen-lockfile")).toBeTruthy();
    // Inferred checks, never a CI workflow's steps.
    expect(screen.getByText("pnpm test")).toBeTruthy();
    expect(screen.queryByText("pnpm e2e")).toBeNull();
    expect(screen.getByText("Docker Compose found, no services declared")).toBeTruthy();
    expect(screen.getByText("failed")).toBeTruthy();
    expect(screen.getByText(/prepare failed: pnpm ERR/)).toBeTruthy();
    expect(screen.getByText("0123456")).toBeTruthy();
  });
});
