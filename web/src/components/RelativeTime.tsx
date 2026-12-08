import { cn } from "../lib/cn";
import { formatDateTime, formatRelative } from "../lib/format";
import { shortAge } from "./CardMeta";

/**
 * Relative time in sans, never wrapping: short ("12m", "2h", "3d"), the full date in the title.
 * Mono stays for keys, code and machine values (T6).
 */
export function RelativeTime({ value, long, className }: { value: string | number | null | undefined; long?: boolean; className?: string }) {
  if (value === null || value === undefined || value === "") return <span className={cn("text-xs text-muted", className)}>—</span>;
  const iso = typeof value === "number" ? new Date(value * (value < 1e12 ? 1000 : 1)).toISOString() : value;
  return (
    <time dateTime={iso} title={formatDateTime(iso)} className={cn("shrink-0 text-xs whitespace-nowrap text-muted tabular-nums", className)}>
      {long ? formatRelative(iso) : shortAge(iso)}
    </time>
  );
}
