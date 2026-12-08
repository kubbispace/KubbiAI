// Adapted from shadcn/ui (MIT, see web/THIRD_PARTY_NOTICES.md): Radix Tooltip with KubbiAI tokens.
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";
import { focusFromTab } from "../../lib/focusIntent";
import { usePortalContainer } from "./portal";

export const TooltipProvider = TooltipPrimitive.Provider;

interface TooltipProps {
  content: ReactNode;
  shortcut?: string;
  side?: "top" | "right" | "bottom" | "left";
  children: ReactNode;
}

export function Tooltip({ content, shortcut, side = "top", children }: TooltipProps) {
  const container = usePortalContainer();
  return (
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger
        asChild
        onFocus={(event) => {
          // Tab focus opens the tooltip; focus moved by script (a dialog opening, autofocus, focus
          // coming back after Esc) or by a click does not, so it never pops up alone.
          if (!focusFromTab()) event.preventDefault();
        }}
      >
        {children}
      </TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal container={container}>
        <TooltipPrimitive.Content
          side={side}
          sideOffset={6}
          className={cn(
            "z-50 flex items-center gap-2 rounded-md bg-fg px-2 py-1 text-xs font-semibold text-surface shadow-pop",
          )}
        >
          {content}
          {shortcut && (
            <kbd className="rounded border border-white/25 px-1 font-mono text-xs font-medium">{shortcut}</kbd>
          )}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
