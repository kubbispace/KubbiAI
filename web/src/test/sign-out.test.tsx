import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp } from "./app";

// "Sign out" lived in a <form> inside the account menu: the menu unmounted it on select, before the
// browser could submit, so nothing reached /kubbi/logout. Now it is a POST from the item itself.
describe("Sign out", () => {
  const original = window.location;
  const replace = vi.fn();

  beforeEach(() => {
    replace.mockReset();
    Object.defineProperty(window, "location", { configurable: true, value: { ...original, replace } });
  });
  afterEach(() => {
    Object.defineProperty(window, "location", { configurable: true, value: original });
  });

  async function clickSignOut() {
    const user = userEvent.setup();
    await user.click(await screen.findByText("Administrator"));
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));
  }

  it("ends the session and lands on the signed-out page, not on the OIDC provider", async () => {
    const { calls } = mockApi({ "POST /kubbi/logout": { status: "signed_out" } });
    renderApp("/");
    await clickSignOut();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/kubbi/saiu"));
    expect(calls.filter((c) => c.path === "/kubbi/logout").map((c) => c.method)).toEqual(["POST"]);
  });

  it("says so and stays when the gateway did not sign out", async () => {
    mockApi({ "POST /kubbi/logout": { status: 503, body: { error: "identity_state_unavailable" } } });
    renderApp("/");
    await clickSignOut();
    expect(await screen.findByText("Could not sign out. Please try again.")).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });
});
