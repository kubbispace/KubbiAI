// The only place for an explanation on screen: a small "?" next to a label that opens a short
// popover on click (works on touch, unlike hover tooltips). See "Interface da plataforma" in
// .github/instructions/harness.instructions.md: labels stay short, the why lives here or in docs.
import { CircleHelp } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../lib/cn";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";

export function InfoTip({ children, label = "Saiba mais", className }: { children: ReactNode; label?: string; className?: string }) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={label}
          title={label}
          className={cn("inline-flex size-5 shrink-0 items-center justify-center rounded-full align-middle text-subtle hover:bg-hover hover:text-fg focus-visible:outline-2 focus-visible:outline-primary", className)}
        >
          <CircleHelp className="size-3.5" aria-hidden="true" />
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" align="start" className="w-72 p-3 text-xs leading-relaxed font-normal text-muted">
        {children}
      </PopoverContent>
    </Popover>
  );
}
