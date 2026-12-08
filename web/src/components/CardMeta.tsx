import type { CardSummary, ChecksSummary, PullRequest } from "../api/types";
import { t, tr, useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { plural } from "../lib/messages";
import { CheckGlyph, PrGlyph } from "./StatusGlyph";
import { Tooltip } from "./ui/tooltip";

/** Compact relative time: "just now", "5m", "3h", "2d", "4w". */
export function shortAge(value: string | null | undefined, now = Date.now()): string {
  if (!value) return "—";
  const ms = now - new Date(value).getTime();
  if (Number.isNaN(ms)) return "—";
  const minutes = Math.floor(ms / 60000);
  if (minutes < 1) return t("time.now");
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  const days = Math.floor(hours / 24);
  return days < 14 ? `${days}d` : `${Math.floor(days / 7)}${tr("w", "sem")}`;
}

export function ChecksMark({ summary, className }: { summary?: ChecksSummary; className?: string }) {
  const { tr: localize } = useI18n();
  if (!summary) return null;
  const total = summary.pass + summary.fail + summary.pending;
  if (!total) return null;
  const status = summary.fail ? "fail" : summary.pass === total ? "pass" : "pending";
  const text = summary.fail
    ? plural(summary.fail, localize("failed check", "check com falha"), localize("failed checks", "checks com falha"))
    : localize(`${summary.pass} of ${total} checks passed`, `${summary.pass} de ${total} checks aprovados`);
  return (
    <Tooltip content={text}>
      <span className={cn("inline-flex items-center gap-1 font-mono text-xs text-muted", className)}>
        <CheckGlyph status={status} size="sm" />
        {summary.pass}/{total}
      </span>
    </Tooltip>
  );
}

/** First PR of a card: number + state glyph (v2 `prs`, else the v1 `pr_url`). */
export function PrMark({ card, prs }: { card: CardSummary; prs?: PullRequest[] }) {
  const { tr: localize } = useI18n();
  const pr = prs?.[0];
  if (pr) {
    return (
      <Tooltip content={`PR #${pr.number}${pr.draft ? localize(" (draft)", " (rascunho)") : ""} · ${pr.state}`}>
        <span className="inline-flex items-center gap-1 font-mono text-xs text-muted">
          <PrGlyph state={pr.state} draft={pr.draft} size="sm" />#{pr.number}
        </span>
      </Tooltip>
    );
  }
  if (!card.pr_url) return null;
  const number = card.pr_url.match(/\/pull\/(\d+)/)?.[1];
  return (
    <Tooltip content={localize("PR linked", "PR registrado")}>
      <span className="inline-flex items-center gap-1 font-mono text-xs text-muted">
        <PrGlyph state="open" size="sm" />
        {number ? `#${number}` : "PR"}
      </span>
    </Tooltip>
  );
}

export function repoShort(repo: string | null | undefined): string | null {
  if (!repo) return null;
  return repo.includes("/") ? (repo.split("/").pop() ?? repo) : repo;
}
