// Modified from Vibe Kanban — packages/ui/src/components/RunningDots.tsx (commit 3918b33).
// Apache-2.0 License (see web/THIRD_PARTY_NOTICES.md). Changes: brand primary color,
// accessible label, and keyframes in @theme of src/index.css.
import { useI18n } from "../i18n";

export function RunningDots({ label }: { label?: string }) {
  const { tr } = useI18n();
  return (
    <span className="flex shrink-0 items-center gap-[2px]" role="img" aria-label={label ?? tr("Running", "Em execução")}>
      <span className="size-1 rounded-full bg-primary animate-running-dot-1" />
      <span className="size-1 rounded-full bg-primary animate-running-dot-2" />
      <span className="size-1 rounded-full bg-primary animate-running-dot-3" />
    </span>
  );
}
