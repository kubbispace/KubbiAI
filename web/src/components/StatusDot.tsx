// Modificado a partir de Vibe Kanban — packages/ui/src/components/StatusDot.tsx (commit 3918b33).
// Licença Apache-2.0 (veja web/THIRD_PARTY_NOTICES.md). Alterações: cor por classe de token
// (sem estilo inline) e variante "ao vivo" pulsante.
import { cn } from "../lib/cn";

export type DotTone = "green" | "yellow" | "critical" | "gray" | "blue";

const TONES: Record<DotTone, string> = {
  green: "bg-green",
  // 3:1 against the surfaces (the brand yellow is 1.6:1).
  yellow: "bg-yellow-dot",
  critical: "bg-critical",
  gray: "bg-subtle",
  blue: "bg-primary",
};

/** Status is never colour only: with `showLabel` the text sits next to the dot (T13). */
export function StatusDot({ tone, live, className, label, showLabel }: { tone: DotTone; live?: boolean; className?: string; label?: string; showLabel?: boolean }) {
  const classes = cn("inline-block size-2 shrink-0 rounded-full", TONES[tone], live && "motion-safe:animate-live", !showLabel && className);
  if (label && showLabel)
    return (
      <span className={cn("inline-flex shrink-0 items-center gap-1.5 text-xs font-semibold text-muted", className)}>
        <span aria-hidden="true" className={classes} />
        {label}
      </span>
    );
  return label ? <span role="img" aria-label={label} title={label} className={classes} /> : <span aria-hidden="true" className={classes} />;
}
