// Adapted from Paperclip — ui/src/components/issue-properties/primitives.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: custom Badge, 96 px label width, KubbiAI design tokens.
import type { ReactNode } from "react";
import { cn } from "../lib/cn";

export function PropertySection({ children, className, title, first }: { children: ReactNode; className?: string; title?: string; first?: boolean }) {
  return (
    <section className={className}>
      {title ? (
        <h3 className={cn("pb-1 text-sm font-extrabold text-fg", first ? "pt-0" : "pt-4")}>{title}</h3>
      ) : null}
      <div className="space-y-0.5">{children}</div>
    </section>
  );
}

export function PropertyRow({ label, children, wrap }: { label: ReactNode; children: ReactNode; wrap?: boolean }) {
  return (
    <div className={cn("flex w-full min-w-0 gap-3 py-1", wrap ? "items-start" : "items-center")}>
      <span className={cn("w-24 shrink-0 truncate text-xs text-muted", wrap && "mt-0.5")} title={typeof label === "string" ? label : undefined}>
        {label}
      </span>
      <div className={cn("flex min-w-0 flex-1 items-center gap-1.5 text-[13px]", wrap && "flex-col items-start")}>{children}</div>
    </div>
  );
}

export function PropertyChip({ children, className, title }: { children: ReactNode; className?: string; title?: string }) {
  return (
    <span
      className={cn("inline-flex max-w-full min-w-0 items-center gap-1 truncate rounded border border-border-soft px-1.5 py-0.5 text-xs", className)}
      title={title ?? (typeof children === "string" ? children : undefined)}
    >
      {children}
    </span>
  );
}
