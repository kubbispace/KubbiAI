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

const MEMBER = { subject: "bob", name: "Bob", display_name: "Bob", admin: false, memberships: [{ team_id: 3, team: "SecOps", product_id: 1, product: "SOC", role: "dev" }], onboarding: { completed: true }, github: { connected: true, login: "bob" } };

describe("Connecting GitHub through the platform (docs/github.md)", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("lets the admin create the App: the browser posts the manifest to GitHub", async () => {
    const user = userEvent.setup();
    const posted: { action: string; manifest: string }[] = [];
    vi.spyOn(HTMLFormElement.prototype, "submit").mockImplementation(function (this: HTMLFormElement) {
      posted.push({ action: this.action, manifest: (this.elements.namedItem("manifest") as HTMLInputElement).value });
    });
    const { calls } = mockApi({
      "GET /integrations/github": { configured: false, can_create_app: true, app: null, installations: [] },
      "POST /integrations/github/app": { action: "https://github.com/organizations/acme/settings/apps/new?state=s1", manifest: '{"name":"KubbiAI test"}' },
    });
    renderApp("/integracoes");
    const name = await screen.findByLabelText("App name");
    await user.clear(name);
    await user.type(name, "KubbiAI test");
    await user.click(screen.getByLabelText("An organization I own"));
    await user.type(screen.getByLabelText("Organization"), "acme");
    await user.click(screen.getByRole("button", { name: "Create on GitHub" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(calls.find((c) => c.method === "POST" && c.path === "/integrations/github/app")?.body).toEqual({ owner: "organization", org: "acme", name: "KubbiAI test", public: false });
    expect(posted[0]).toEqual({ action: "https://github.com/organizations/acme/settings/apps/new?state=s1", manifest: '{"name":"KubbiAI test"}' });
  });

  it("tells a person to ask an admin, and lets them install on their own account once it exists", async () => {
    mockApi({ "GET /me": MEMBER, "GET /integrations/github": { configured: false, can_create_app: false, app: null, installations: [] } });
    const first = renderApp("/integracoes");
    expect(await screen.findByText("Ask an administrator to connect GitHub.")).toBeTruthy();
    first.unmount();
    mockApi({
      "GET /me": MEMBER,
      "GET /integrations/github": {
        configured: true,
        user_auth: true,
        install_url: "https://github.com/apps/kubbiai-test/installations/new",
        app: { source: "platform", name: "KubbiAI test", owner: "bob", owner_type: "User", public: false, html_url: "https://github.com/apps/kubbiai-test" },
        installations: [],
      },
    });
    renderApp("/integracoes");
    const install = await screen.findByRole("link", { name: "Install on my account" });
    expect(install.getAttribute("href")).toBe("https://github.com/apps/kubbiai-test/installations/new");
  });

  it("links a repository to a team, with GitHub's own team repositories marked", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /teams/3/repos": { data: [{ full_name: "acme/api", source: "github" }], can_link: true },
      "GET /teams/3/repos/linkable": { data: [{ full_name: "ana/juice-shop", private: false }], total: 1 },
      "POST /teams/3/repos": { data: [{ full_name: "acme/api", source: "github" }, { full_name: "ana/juice-shop", source: "manual" }], can_link: true },
    });
    renderApp("/produtos?tab=times");
    expect(await screen.findByText("acme/api")).toBeTruthy();
    expect(screen.getByText("· GitHub")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Link repository" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("ana/juice-shop")).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "Link" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/teams/3/repos")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/teams/3/repos")?.body).toEqual({ repo: "ana/juice-shop" });
  });
});
