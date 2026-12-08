import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { mockApi, renderApp } from "./app";
import { item, SCHEMA } from "./fixtures";

const where = () => screen.getByTestId("location").textContent;

beforeEach(() => {
  window.localStorage.clear();
});

describe("Inbox: j / k / Enter / r / a", () => {
  const notes = [
    { id: 1, card_key: "HAR-1", title: "Spec pronta para revisão", body: "HAR-1 · Alertas", read: false, created_at: "2026-12-01T10:00:00Z" },
    { id: 2, card_key: "HAR-2", title: "Check falhou", body: "HAR-2 · Logs", read: false, created_at: "2026-12-01T09:00:00Z" },
  ];
  const current = () => document.querySelector("[data-inbox-row][aria-current='true']")?.getAttribute("data-inbox-row");

  it("moves with j/k, marks read with r, archives with a and opens with Enter", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({ "GET /notifications": { data: notes, unread: 2 }, "POST /notifications/1/read": {}, "POST /notifications/2/read": {} });
    renderApp("/inbox");
    await screen.findByText("Spec pronta para revisão");
    await waitFor(() => expect(current()).toBe("1"));
    await user.keyboard("j");
    expect(current()).toBe("2");
    await user.keyboard("k");
    expect(current()).toBe("1");
    await user.keyboard("r");
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/notifications/1/read")).toBe(true));
    await user.keyboard("a");
    await waitFor(() => expect(document.querySelector("[data-inbox-row='1']")).toBeNull());
    expect(current()).toBe("2");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(where()).toBe("/itens/HAR-2"));
  });
});

describe("Trabalho (Lista): j / k / Enter / v", () => {
  it("moves the cursor, opens the item and switches to the board", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /work/schema": SCHEMA,
      "POST /work/items/search": { data: [item("SOC-1", "Primeiro"), item("SOC-2", "Segundo")] },
    });
    renderApp("/trabalho/3/lista");
    await screen.findByText("Primeiro");
    const cursor = () => document.querySelector("[data-card-row][aria-current='true']")?.getAttribute("data-card-row");
    await user.keyboard("j");
    expect(cursor()).toBe("SOC-1");
    await user.keyboard("j");
    expect(cursor()).toBe("SOC-2");
    await user.keyboard("k");
    expect(cursor()).toBe("SOC-1");
    await user.keyboard("v");
    await waitFor(() => expect(where()).toContain("/trabalho/3/quadro"));
    await user.keyboard("v");
    await waitFor(() => expect(where()).toContain("/trabalho/3/lista"));
    await screen.findByText("Primeiro");
    await user.keyboard("j");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(where()).toBe("/itens/SOC-1"));
  });
});

describe("c: Create item in the right context", () => {
  it("inside a space, opens Create item with that space selected and the title focused", async () => {
    const user = userEvent.setup();
    mockApi({ "GET /work/schema": SCHEMA, "POST /work/items/search": { data: [] } });
    renderApp("/trabalho/3/quadro");
    await screen.findByRole("tab", { hidden: true, name: /List/ }).catch(() => undefined);
    await screen.findAllByText(/SecOps/);
    await user.keyboard("c");
    const dialog = await screen.findByRole("dialog", { name: "Create item" });
    expect((within(dialog).getByLabelText("Space") as HTMLSelectElement).value).toBe("3");
    await waitFor(() => expect(document.activeElement).toBe(within(dialog).getByLabelText("Title")));
    expect(screen.queryByText("New requirement")).toBeNull();
  });

  it("anywhere else, opens the same dialog on the space used last", async () => {
    const user = userEvent.setup();
    window.localStorage.setItem("kubbiai.espaco", "3");
    mockApi({ "GET /work/schema": SCHEMA });
    renderApp("/inbox");
    await screen.findByRole("heading", { name: "Inbox" });
    await user.keyboard("c");
    const dialog = await screen.findByRole("dialog", { name: "Create item" });
    expect((within(dialog).getByLabelText("Space") as HTMLSelectElement).value).toBe("3");
  });
});

describe("Ctrl+K", () => {
  it("focuses the search, filters as you type and Enter runs the filtered item", async () => {
    const user = userEvent.setup();
    mockApi();
    renderApp("/inbox");
    await screen.findByRole("heading", { name: "Inbox" });
    await user.keyboard("{Control>}k{/Control}");
    const input = await screen.findByPlaceholderText(/Search items, pages/);
    await waitFor(() => expect(document.activeElement).toBe(input));
    await user.keyboard("Preferen");
    expect((input as HTMLInputElement).value).toBe("Preferen");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(where()).toBe("/preferencias"));
  });
});
