import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { setLocale } from "../i18n";
import { mockApi, renderApp } from "./app";

describe("i18n language switching", () => {
  afterEach(() => {
    setLocale("en");
    window.localStorage.clear();
  });

  it("defaults to English, switches live to Português (BR), persists in localStorage, and switches back", async () => {
    const user = userEvent.setup();
    mockApi();
    renderApp("/");

    // Default English UI and <html lang="en">
    expect(await screen.findByRole("link", { name: "My skills" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Library" })).toBeTruthy();
    expect(document.documentElement.lang).toBe("en");

    // Open user menu and switch language to pt-BR
    await user.click(screen.getByText("Administrator"));
    await user.click(await screen.findByRole("menuitem", { name: /Language: English/i }));

    await waitFor(() => {
      expect(screen.getByRole("link", { name: "Minhas skills" })).toBeTruthy();
      expect(screen.getByRole("link", { name: "Biblioteca" })).toBeTruthy();
      expect(document.documentElement.lang).toBe("pt-BR");
      expect(window.localStorage.getItem("kubbiai.locale")).toBe("pt-BR");
    });

    // Switch back to English
    await user.click(screen.getByText("Administrador"));
    await user.click(await screen.findByRole("menuitem", { name: /Idioma: Português \(BR\)/i }));

    await waitFor(() => {
      expect(screen.getByRole("link", { name: "My skills" })).toBeTruthy();
      expect(document.documentElement.lang).toBe("en");
      expect(window.localStorage.getItem("kubbiai.locale")).toBe("en");
    });
  });
});
