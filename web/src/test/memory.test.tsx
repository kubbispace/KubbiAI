import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockApi, renderApp } from "./app";

const ACTIVE = {
  id: 7,
  text: "The juice-shop frontend tests take about 11 minutes.",
  category: "fact",
  scope: "team",
  team_id: 3,
  product_id: null,
  status: "active",
  origin: "learned",
  seen: 3,
  sources: [{ kind: "run", id: 41, ref: "JUI-2", why: "the check did not finish" }],
  owner: "ana",
  version: 1,
  last_used_at: "2026-12-08T10:00:00Z",
  allowed_actions: ["edit", "forget"],
};

const PROPOSAL = {
  ...ACTIVE,
  id: 8,
  text: "Run make check before pushing the branch.",
  category: "lesson",
  status: "pending",
  seen: 1,
  review_id: 31,
  proposed_by: "kubbiai:run:42",
  can_decide: true,
  allowed_actions: [],
};

describe("Memory", () => {
  it("lists memories with where they came from and decides a proposal", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /knowledge/memories": (_call: unknown, query: URLSearchParams) =>
        query.get("status") === "proposed" ? { data: [PROPOSAL], total: 1, next_offset: null } : { data: [ACTIVE], total: 1, next_offset: null },
      "POST /knowledge/reviews/31/approve": { id: 31, status: "approved" },
    });
    renderApp("/memoria");

    expect(await screen.findByText("The juice-shop frontend tests take about 11 minutes.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "JUI-2" }).getAttribute("href")).toBe("/itens/JUI-2");
    expect(screen.getByText("×3")).toBeTruthy();

    await user.click(screen.getByRole("tab", { name: /Proposals/ }));
    const proposals = await screen.findByRole("list", { name: "Proposals" });
    expect(within(proposals).getByText("Run make check before pushing the branch.")).toBeTruthy();
    await user.click(within(proposals).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/knowledge/reviews/31/approve")).toBe(true));
  });

  it("writes a personal memory", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /knowledge/memories": { data: [], total: 0, next_offset: null },
      "POST /knowledge/memories": { status: 201, body: { ...ACTIVE, id: 9, scope: "personal", status: "active", duplicate: false } },
    });
    renderApp("/memoria");
    await user.click(await screen.findByRole("button", { name: "New memory" }));
    await user.type(screen.getByRole("textbox", { name: /What to remember/ }), "I prefer short answers.");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      const sent = calls.find((c) => c.method === "POST" && c.path === "/knowledge/memories");
      expect(sent?.body).toEqual({ text: "I prefer short answers.", category: "fact", scope: "personal" });
    });
  });
});
