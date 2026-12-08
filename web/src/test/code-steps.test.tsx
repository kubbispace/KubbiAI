import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import type { TurnStep } from "../api/conversation";
import { setLocale } from "../i18n";
import { StepList } from "../pages/work/conversation/ConversationPanel";

const code = (id: number, tool: string, target: string, status = "ok", detail?: string): TurnStep => ({
  step_id: id,
  name: "code",
  label: `Using ${target}`,
  tool,
  target,
  repo: "acme/api",
  status,
  detail,
});

describe("a turn's code steps (docs/task-workspaces.md)", () => {
  afterEach(() => setLocale("en"));

  it("words each step by tool in the person's language, without the rewrite note", () => {
    setLocale("pt-BR");
    render(<StepList steps={[code(1, "read_file", "src/login.py"), code(2, "search_code", "def login", "error", "search_default_branch_only")]} />);
    expect(screen.getByText("Leu")).toBeTruthy();
    expect(screen.getByText(/src\/login\.py/)).toBeTruthy();
    expect(screen.getByText(/search_default_branch_only/)).toBeTruthy();
    expect(screen.queryByText(/reescrevendo/)).toBeNull();
  });

  it("collapses many reads into a count, keeps the running one, and opens on request", async () => {
    const steps = [
      ...Array.from({ length: 5 }, (_, i) => code(i + 1, "read_file", `src/f${i}.py`)),
      code(6, "search_code", "login"),
      code(7, "run_command", "pytest -q", "running"),
      { step_id: 8, name: "validation", label: "Spec validation", status: "error", detail: "no_criteria" },
    ];
    render(<StepList steps={steps} />);
    expect(screen.getByText("5 files read · 1 search · 1 command")).toBeTruthy();
    expect(screen.queryByText(/src\/f0\.py/)).toBeNull();
    expect(screen.getByText(/pytest -q/)).toBeTruthy();
    expect(screen.getByText(/rewriting/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "show" }));
    expect(screen.getByText(/src\/f0\.py/)).toBeTruthy();
  });
});
