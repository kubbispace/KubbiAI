// Adaptado de Paperclip — ui/src/hooks/useKeyboardShortcuts.ts (commit fb66325).
// Copyright (c) 2025 Paperclip AI. Licença MIT: veja web/THIRD_PARTY_NOTICES.md.
// Alterações: acordes "g i/e/h", Ctrl+K também dentro de campos, sem painel lateral, "c" cria item.
import { useEffect, useRef } from "react";
import {
  focusPageSearchShortcutTarget,
  hasBlockingShortcutDialog,
  hasModifier,
  isKeyboardShortcutTextInputTarget,
} from "../lib/keyboardShortcuts";

export interface ShortcutHandlers {
  onCommandPalette?: () => void;
  onCreateItem?: () => void;
  onToggleSidebar?: () => void;
  onShowShortcuts?: () => void;
  onGo?: (target: "inbox" | "esteira" | "inicio") => void;
}

const GO_TARGETS: Record<string, "inbox" | "esteira" | "inicio"> = { i: "inbox", e: "esteira", h: "inicio" };

export function useKeyboardShortcuts(handlers: ShortcutHandlers): void {
  const ref = useRef(handlers);
  ref.current = handlers;

  useEffect(() => {
    let goArmed = false;
    let goTimer: number | undefined;
    const disarm = () => {
      goArmed = false;
      window.clearTimeout(goTimer);
    };

    function onKeyDown(event: KeyboardEvent) {
      const h = ref.current;
      // Ctrl/Cmd+K opens the palette from anywhere, text fields included.
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        if (hasBlockingShortcutDialog()) return;
        event.preventDefault();
        h.onCommandPalette?.();
        return;
      }
      if (event.defaultPrevented || isKeyboardShortcutTextInputTarget(event.target) || hasBlockingShortcutDialog()) {
        disarm();
        return;
      }
      if (hasModifier(event)) return;

      if (goArmed) {
        const target = GO_TARGETS[event.key];
        disarm();
        if (target) {
          event.preventDefault();
          h.onGo?.(target);
          return;
        }
      }
      if (event.key === "g") {
        goArmed = true;
        window.clearTimeout(goTimer);
        goTimer = window.setTimeout(disarm, 1200);
        return;
      }
      if (event.key === "/") {
        event.preventDefault();
        if (!focusPageSearchShortcutTarget()) h.onCommandPalette?.();
        return;
      }
      if (event.key === "?") {
        event.preventDefault();
        h.onShowShortcuts?.();
        return;
      }
      if (event.key === "c") {
        event.preventDefault();
        h.onCreateItem?.();
        return;
      }
      if (event.key === "[") {
        event.preventDefault();
        h.onToggleSidebar?.();
      }
    }

    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", disarm, true);
    return () => {
      disarm();
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", disarm, true);
    };
  }, []);
}
