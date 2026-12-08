import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type Call, mockApi, renderApp } from "./app";
import { item, SCHEMA } from "./fixtures";

describe("Quadro: a refused gate reverts the drag", () => {
  // jsdom has no layout: give each board cell a column slot and each card a row inside it.
  const rect = (x: number, y: number, width: number, height: number) => ({ x, y, left: x, top: y, width, height, right: x + width, bottom: y + height, toJSON: () => ({}) }) as DOMRect;
  let restore: () => void;
  beforeEach(() => {
    const original = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const cell = this.closest("[data-board-cell]");
      // The drag overlay (outside the cells) starts where the card was: first slot of the first column.
      if (!cell) return this.classList.contains("rotate-1") || this.firstElementChild?.classList.contains("rotate-1") ? rect(8, 8, 256, 60) : rect(0, 0, 0, 0);
      const cells = Array.from(document.querySelectorAll("[data-board-cell]"));
      const left = cells.indexOf(cell) * 300;
      if (this === cell) return rect(left, 0, 272, 600);
      const card = this.closest("[data-card-row]");
      const row = card ? Array.from(cell.querySelectorAll(":scope > [data-card-row]")).indexOf(card) : 0;
      return rect(left + 8, 8 + row * 70, 256, 60);
    };
    restore = () => {
      Element.prototype.getBoundingClientRect = original;
    };
  });
  afterEach(() => restore());

  it("moves the card back and says why when the server answers 409 gate", async () => {
    const { calls } = mockApi({
      "GET /work/schema": SCHEMA,
      "POST /work/items/search": { data: [item("SOC-7", "Mascarar CPF nos logs")] },
      "POST /work/items/SOC-7/transitions": { status: 409, body: { detail: "gate:revisao" } },
    });
    renderApp("/trabalho/3/quadro");
    await screen.findByText("Mascarar CPF nos logs");
    const cellOf = () => document.querySelector("[data-card-row='SOC-7']")?.closest("[data-board-cell]")?.getAttribute("data-board-cell");
    const start = cellOf();
    expect(start).toBeTruthy();
    // Pointer drag (dnd-kit PointerSensor): press on the card, move past the 6 px threshold, then one column right, release.
    const card = document.querySelector("[data-card-row='SOC-7']") as HTMLElement;
    const wait = () => new Promise((r) => setTimeout(r, 30));
    fireEvent.pointerDown(card, { pointerId: 1, isPrimary: true, button: 0, buttons: 1, clientX: 20, clientY: 20 });
    await wait();
    fireEvent.pointerMove(document, { pointerId: 1, isPrimary: true, buttons: 1, clientX: 30, clientY: 20 });
    await wait();
    fireEvent.pointerMove(document, { pointerId: 1, isPrimary: true, buttons: 1, clientX: 320, clientY: 20 });
    await wait();
    fireEvent.pointerUp(document, { pointerId: 1, isPrimary: true, button: 0, clientX: 320, clientY: 20 });
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/work/items/SOC-7/transitions")).toBe(true));
    await waitFor(() => expect(screen.getByText(/SOC-7 returned to/)).toBeTruthy());
    expect(cellOf()).toBe(start);
  });
});

describe("Integrations → Slack & Google Chat", () => {
  it("saves the workspace with a PATCH that carries only slack_team_id", async () => {
    const user = userEvent.setup();
    const settings = { slack_team_id: "T0OLD", slack_workspace_url: "https://kubbiai.slack.com", google_chat_enabled: true };
    const { calls } = mockApi({
      "GET /org/contact": settings,
      "PATCH /org/contact": (call: Call) => ({ ...settings, ...(call.body as object) }),
    });
    renderApp("/integracoes");
    const card = (await screen.findByRole("heading", { name: /Slack.*Google Chat/ })).closest("section") as HTMLElement;
    const input = await within(card).findByLabelText(/Workspace ID|ID do workspace/);
    await waitFor(() => expect((input as HTMLInputElement).value).toBe("T0OLD"));
    await user.clear(input);
    await user.type(input, "t0new");
    await user.click(within(card).getByRole("button", { name: /^(Save|Salvar)$/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === "/org/contact")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH" && c.path === "/org/contact");
    expect(patch?.body).toEqual({ slack_team_id: "T0NEW" });
    expect(calls.some((c) => c.method === "PUT" && c.path === "/org/contact")).toBe(false);
  });
});

vi.setConfig({ testTimeout: 15_000 });
