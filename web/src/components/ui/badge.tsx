import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export type BadgeTone = "blue" | "yellow" | "green" | "gray" | "critical" | "outline" | "violet";

const TONES: Record<BadgeTone, string> = {
  blue: "bg-primary-soft text-primary-fg",
  yellow: "bg-yellow-soft text-yellow-fg",
  green: "bg-green-soft text-green-fg",
  gray: "bg-gray-soft text-muted",
  // Critical seal is solid with a 4 px radius.
  critical: "bg-critical text-white",
  outline: "border border-border-soft text-muted",
  violet: "bg-violet/12 text-violet",
};

export function Badge({
  tone = "gray",
  icon,
  title,
  mono,
  className,
  children,
}: {
  tone?: BadgeTone;
  icon?: ReactNode;
  title?: string;
  mono?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-5 shrink-0 items-center gap-1 rounded px-1.5 text-xs font-bold leading-none whitespace-nowrap",
        mono && "font-mono font-medium",
        TONES[tone],
        className,
      )}
    >
      {icon}
      {children}
    </span>
  );
}
