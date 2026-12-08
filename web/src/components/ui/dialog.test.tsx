import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { Button } from "./button";
import { Dialog } from "./dialog";
import { Tooltip, TooltipProvider } from "./tooltip";

const tooltips = () => screen.queryAllByRole("tooltip");

function Harness({ variant = "modal", withField = true, onClose }: { variant?: "modal" | "drawer" | "peek"; withField?: boolean; onClose?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <TooltipProvider delayDuration={400}>
      <Button onClick={() => setOpen(true)}>Abrir</Button>
      <Dialog
        open={open}
        variant={variant}
        title={variant === "peek" ? undefined : "Novo agente"}
        header={variant === "peek" ? <span hidden /> : undefined}
        label={variant === "peek" ? "Ana Ribeiro" : undefined}
        onClose={() => {
          onClose?.();
          setOpen(false);
        }}
      >
        {variant === "peek" && (
          <>
            <Tooltip content="Fechar" shortcut="Esc">
              <button type="button" aria-label="Fechar" onClick={() => setOpen(false)}>
                x
              </button>
            </Tooltip>
            <h2>Ana Ribeiro</h2>
          </>
        )}
        {withField && <input aria-label="Nome" />}
        <Tooltip content="Ajuda do campo">
          <button type="button">Ajuda</button>
        </Tooltip>
      </Dialog>
    </TooltipProvider>
  );
}

describe("Dialog: initial focus", () => {
  it("opens with the focus on the first field, never on Fechar, and shows no tooltip", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: "Abrir" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Nome" })));
    expect(tooltips()).toHaveLength(0);
  });

  it("opened from the keyboard also starts on the field (no tooltip from the shortcut key)", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    screen.getByRole("button", { name: "Abrir" }).focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Nome" })));
    expect(tooltips()).toHaveLength(0);
  });

  it("a peek without fields starts on its title, not on the close button", async () => {
    const user = userEvent.setup();
    render(<Harness variant="peek" withField={false} />);
    await user.click(screen.getByRole("button", { name: "Abrir" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Ana Ribeiro" })));
    expect(document.activeElement?.getAttribute("aria-label")).not.toBe("Fechar");
    expect(tooltips()).toHaveLength(0);
  });
});

describe("Dialog: one Esc closes", () => {
  it("closes a modal with a single Esc", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    await user.click(screen.getByRole("button", { name: "Abrir" }));
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes with a single Esc even with a tooltip open (the same Esc closes both)", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    await user.click(screen.getByRole("button", { name: "Abrir" }));
    await user.tab(); // field → "Ajuda": Tab focus opens its tooltip
    await waitFor(() => expect(tooltips().length).toBeGreaterThan(0));
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(tooltips()).toHaveLength(0));
  });

  it("closes a peek with a single Esc", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Harness variant="peek" withField={false} onClose={onClose} />);
    await user.click(screen.getByRole("button", { name: "Abrir" }));
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

function Single() {
  return (
    <TooltipProvider delayDuration={400}>
      <input aria-label="Antes" />
      <Tooltip content="Fechar" shortcut="Esc">
        <button type="button">X</button>
      </Tooltip>
    </TooltipProvider>
  );
}

describe("Tooltip: when it opens", () => {
  it("does not open on focus moved by script", async () => {
    render(<Single />);
    act(() => screen.getByRole("button", { name: "X" }).focus());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(tooltips()).toHaveLength(0);
  });

  it("does not open on click", async () => {
    const user = userEvent.setup();
    render(<Single />);
    await user.click(screen.getByRole("button", { name: "X" }));
    expect(tooltips()).toHaveLength(0);
  });

  it("opens on keyboard focus (Tab)", async () => {
    const user = userEvent.setup();
    render(<Single />);
    screen.getByRole("textbox", { name: "Antes" }).focus();
    await user.tab();
    await waitFor(() => expect(tooltips().length).toBeGreaterThan(0));
    expect(tooltips()[0]?.textContent).toContain("Fechar");
  });

  it("opens on hover only after the delay", async () => {
    const user = userEvent.setup();
    render(<Single />);
    await user.hover(screen.getByRole("button", { name: "X" }));
    expect(tooltips()).toHaveLength(0);
    await waitFor(() => expect(tooltips().length).toBeGreaterThan(0), { timeout: 1500 });
  });
});
