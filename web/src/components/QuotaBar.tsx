// Adapted from Paperclip — ui/src/components/QuotaBar.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: KubbiAI tokens (green/yellow/critical at 70/90%), rounded corners, no deficit notch.
import { cn } from "../lib/cn";

interface QuotaBarProps {
  label: string;
  /** Value between 0 and 100. */
  percentUsed: number;
  leftLabel: string;
  rightLabel?: string;
  className?: string;
}

function fillColor(pct: number): string {
  if (pct > 90) return "bg-critical";
  if (pct > 70) return "bg-yellow";
  return "bg-green";
}

export function QuotaBar({ label, percentUsed, leftLabel, rightLabel, className }: QuotaBarProps) {
  const clamped = Math.min(100, Math.max(0, percentUsed));
  return (
    <div className={cn("space-y-1", className)}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted">{label}</span>
        <div className="flex shrink-0 items-center gap-1.5">
          <span className="font-mono text-xs font-medium tabular-nums">{leftLabel}</span>
          {rightLabel && <span className="font-mono text-xs text-subtle tabular-nums">{rightLabel}</span>}
        </div>
      </div>
      <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-gray-soft">
        {/* Width through the CSSOM (React style prop), which the CSP allows. */}
        <div
          role="progressbar"
          aria-valuenow={Math.round(clamped)}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={`${label}: ${Math.round(clamped)}%`}
          className={cn("absolute inset-y-0 left-0 rounded-full transition-[width] duration-150", fillColor(clamped))}
          style={{ width: `${clamped}%` }}
        />
      </div>
    </div>
  );
}
