// Adapted from Paperclip — ui/src/components/IssueGroupHeader.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: optional leading icon, monospace count, KubbiAI design tokens.
import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../lib/cn";

interface GroupHeaderProps {
  label: string;
  icon?: ReactNode;
  count?: number;
  collapsible?: boolean;
  collapsed?: boolean;
  onToggle?: () => void;
  trailing?: ReactNode;
  className?: string;
}

export function GroupHeader({ label, icon, count, collapsible = false, collapsed = false, onToggle, trailing, className }: GroupHeaderProps) {
  const content = (
    <>
      {collapsible && (
        <span className="inline-flex w-4 shrink-0 items-center justify-center">
          <ChevronRight
            className={cn("size-3.5 shrink-0 text-subtle transition-transform", !collapsed && "rotate-90")}
            aria-hidden="true"
          />
        </span>
      )}
      {icon}
      <span className="truncate text-sm font-extrabold text-fg">{label}</span>
      {typeof count === "number" && <span className="font-mono text-xs text-subtle">{count}</span>}
    </>
  );
  return (
    <div className={cn("flex h-8 items-center gap-2 pr-3 pl-1", className)}>
      {collapsible ? (
        <button type="button" className="flex min-w-0 items-center gap-2 text-left" aria-expanded={!collapsed} onClick={onToggle}>
          {content}
        </button>
      ) : (
        <div className="flex min-w-0 items-center gap-2">{content}</div>
      )}
      {trailing ? <div className="ml-auto flex items-center gap-1">{trailing}</div> : null}
    </div>
  );
}
