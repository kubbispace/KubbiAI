import { RotateCw, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { messageOf } from "../lib/errors";
import { Button } from "./ui/button";

/** Shimmer rows while a list loads for the first time. */
export function LoadingRows({ rows = 6, label }: { rows?: number; label?: string }) {
  const { t } = useI18n();
  return (
    <div role="status" aria-label={label ?? t("common.loading")} className="space-y-2 py-2">
      {Array.from({ length: rows }, (_, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: static placeholders.
        <div key={i} className="h-7 rounded-md bg-[linear-gradient(90deg,var(--gray-soft),var(--surface-2),var(--gray-soft))] bg-[length:200%_100%] motion-safe:animate-shimmer" />
      ))}
    </div>
  );
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { t, tr } = useI18n();
  return (
    <div role="alert" className="flex flex-col items-center gap-2 py-8 text-center">
      <TriangleAlert className="size-6 text-critical" aria-hidden="true" />
      <p className="font-extrabold">{tr("Could not load", "Não foi possível carregar")}</p>
      <p className="text-sm text-muted">{messageOf(error)}</p>
      {onRetry && (
        <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden="true" />} onClick={onRetry}>
          {t("common.retry")}
        </Button>
      )}
    </div>
  );
}

export function InlineError({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div role="alert" className="flex items-start gap-2 rounded-md border-l-4 border-critical bg-critical-soft px-3 py-2 text-[13px]">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-critical-fg" aria-hidden="true" />
      <span>{messageOf(error)}</span>
    </div>
  );
}

/** First load → error → content; stale data stays on screen during refetches. */
export function QueryView<T>({
  query,
  children,
  rows,
}: {
  query: { data: T | undefined; error: unknown; isPending: boolean; refetch: () => unknown };
  children: (data: T) => ReactNode;
  rows?: number;
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (query.error) return <ErrorBox error={query.error} onRetry={() => void query.refetch()} />;
  return <LoadingRows rows={rows} />;
}
