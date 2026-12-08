import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockApi, renderApp } from "./app";

const PERSONAL_SKILL = {
  id: 10,
  kind: "skill",
  scope: "personal",
  status: "active",
  title: "Verification guardrail",
  description: "Run tests before declaring completion.",
  owner: "ana",
  source: "editor",
  current_version: 1,
  tags: ["guardrail", "verification"],
  enabled: true,
  editable: true,
  promotable: true,
  archivable: true,
};

const TEAM_SKILL = {
  id: 20,
  kind: "skill",
  scope: "team",
  team_id: 3,
  status: "active",
  title: "SecOps Checklist",
  description: "Response standard for the SecOps team.",
  owner: "github",
  source: "github",
  current_version: 2,
  tags: ["secops"],
  enabled: true,
  editable: false,
  promotable: false,
  archivable: false,
};

const CATALOG_ITEM = {
  slug: "guardrail-verification-loop",
  title: "Verification loop guardrail",
  description: "Requires fresh evidence before claiming a task is complete.",
  category: "guardrails",
  category_label: "Guardrails",
  tags: ["guardrail", "verification"],
  origin: "affaan-m/ecc@4adeee6",
  license: "MIT",
  installed_resource_id: null,
};

const CATALOG_RESPONSE = {
  data: [CATALOG_ITEM],
  total: 1,
  categories: [
    { id: "guardrails", label: "Guardrails" },
    { id: "quality", label: "Quality" },
  ],
};

describe("My skills", () => {
  it("lists user skills, toggles active state, and copies a team skill", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /knowledge/skills/mine": { data: [PERSONAL_SKILL, TEAM_SKILL], total: 2, active_count: 2, limit: 50, offset: 0, next_offset: null },
      "GET /knowledge/skills/catalog": CATALOG_RESPONSE,
      "PUT /knowledge/skills/10/state": { resource_id: 10, enabled: false },
      "POST /knowledge/skills/20/copy": { status: 201, body: { ...PERSONAL_SKILL, id: 21, title: "SecOps Checklist (my copy)" } },
      "GET /knowledge/resources/21": {
        ...PERSONAL_SKILL,
        id: 21,
        title: "SecOps Checklist (my copy)",
        version: { version: 1, content_md: "## Steps\n1. Check alert.\n" },
        versions: [{ version: 1 }],
      },
    });

    renderApp("/skills");

    expect(await screen.findByText("Verification guardrail")).toBeTruthy();
    expect(screen.getByText("SecOps Checklist")).toBeTruthy();

    // Toggle switch pauses the personal skill for the caller.
    await user.click(screen.getByRole("switch", { name: "Pause Verification guardrail" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/knowledge/skills/10/state" && (c.body as { enabled: boolean }).enabled === false)).toBe(true),
    );

    // Copy a shared team skill creates a personal copy and opens the editor.
    await user.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/knowledge/skills/20/copy")).toBe(true));
    expect(await screen.findByRole("heading", { name: "Edit skill" })).toBeTruthy();
  });

  it("browses the curated catalog, previews markdown, and installs a personal copy", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /knowledge/skills/mine": { data: [], total: 0, active_count: 0, limit: 50, offset: 0, next_offset: null },
      "GET /knowledge/skills/catalog": CATALOG_RESPONSE,
      "GET /knowledge/skills/catalog/guardrail-verification-loop": {
        ...CATALOG_ITEM,
        content_md: "## When to use\nBefore finishing any task.\n",
      },
      "POST /knowledge/skills/catalog/guardrail-verification-loop/install": { status: 201, body: PERSONAL_SKILL },
    });

    renderApp("/skills?aba=catalogo");

    expect(await screen.findByText("Verification loop guardrail")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "View" }));
    expect(await screen.findByText("Before finishing any task.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add to my skills" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.path === "/knowledge/skills/catalog/guardrail-verification-loop/install")).toBe(true),
    );
  });

  it("creates a new personal skill and edits an existing one", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /knowledge/skills/mine": { data: [PERSONAL_SKILL], total: 1, active_count: 1, limit: 50, offset: 0, next_offset: null },
      "GET /knowledge/skills/catalog": CATALOG_RESPONSE,
      "POST /knowledge/resources": { status: 201, body: { ...PERSONAL_SKILL, id: 15, title: "My SQL rule" } },
      "GET /knowledge/resources/10": {
        ...PERSONAL_SKILL,
        version: { version: 1, content_md: "## When to use\nAlways.\n" },
        versions: [{ version: 1 }],
      },
      "PATCH /knowledge/resources/10": { ...PERSONAL_SKILL, title: "Updated guardrail" },
      "POST /knowledge/resources/10/versions": { status: 201, body: { version: 2 } },
    });

    renderApp("/skills");
    expect(await screen.findByText("Verification guardrail")).toBeTruthy();

    // Create flow
    await user.click(screen.getByRole("button", { name: "New skill" }));
    expect(await screen.findByRole("heading", { name: "New personal skill" })).toBeTruthy();
    await user.type(screen.getByLabelText("Title"), "My SQL rule");
    await user.type(screen.getByLabelText(/Tags/), "sql, postgres");
    await user.type(screen.getByLabelText("Description"), "Apply when reviewing SQL migrations.");
    await user.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/knowledge/resources")).toBe(true));
    const createdCall = calls.find((c) => c.method === "POST" && c.path === "/knowledge/resources");
    expect(createdCall?.body).toMatchObject({
      kind: "skill",
      scope: "personal",
      title: "My SQL rule",
      description: "Apply when reviewing SQL migrations.",
      tags: ["sql", "postgres"],
    });

    // Edit flow
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("heading", { name: "Edit skill" })).toBeTruthy();
    const titleInput = screen.getByLabelText("Title");
    await waitFor(() => expect((titleInput as HTMLInputElement).value).toBe("Verification guardrail"));
    await user.clear(titleInput);
    await user.type(titleInput, "Updated guardrail");
    const bodyInput = screen.getByLabelText("Content (Markdown)");
    await user.type(bodyInput, "\n- Check logs.\n");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === "/knowledge/resources/10")).toBe(true));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/knowledge/resources/10/versions")).toBe(true));
  });
});
