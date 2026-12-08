// Modified from Vibe Kanban — packages/ui/src/components/IssueListRow.tsx (commit 3918b33).
// Apache-2.0 License (see web/THIRD_PARTY_NOTICES.md).
import type { MouseEvent } from "react";
import { Link } from "react-router-dom";
import type { CardSummary } from "../api/types";
import { useSession } from "../context/session";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { stageName } from "../lib/labels";
import { ChecksMark, PrMark, repoShort, shortAge } from "./CardMeta";
import { Avatar } from "./Person";
import { StageGlyph } from "./StatusGlyph";

interface CardListRowProps {
  card: CardSummary;
  /** Where the row link goes (peek URL or the full card). */
  to: string;
  selected?: boolean;
  onOpen?: (event: MouseEvent<HTMLAnchorElement>) => void;
  showStage?: boolean;
}

export function CardListRow({ card, to, selected, onOpen, showStage }: CardListRowProps) {
  useI18n();
  const { nameOf, avatarOf, stages } = useSession();
  const requester = card.requester_person?.display_name ?? nameOf(card.requester);
  const repo = repoShort(card.repo);
  return (
    <div
      data-card-row={card.key}
      aria-current={selected ? "true" : undefined}
      className={cn(
        "group/row relative flex h-9 items-center gap-3 border-b border-border-soft/70 px-3 transition-colors hover:bg-hover",
        selected && "bg-selected hover:bg-selected",
      )}
    >
      <StageGlyph stage={card.stage} title={stageName(card.stage, stages)} />
      <span className="w-[72px] shrink-0 font-mono text-xs text-muted">{card.key}</span>
      <Link
        to={to}
        onClick={onOpen}
        className="min-w-0 flex-1 truncate text-[13px] font-semibold text-fg after:absolute after:inset-0 after:content-[''] focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-primary"
      >
        {card.title}
      </Link>
      {showStage && <span className="hidden shrink-0 text-xs text-muted lg:inline">{stageName(card.stage, stages)}</span>}
      {repo && <span className="hidden max-w-32 shrink-0 truncate font-mono text-xs text-subtle md:inline" title={card.repo ?? undefined}>{repo}</span>}
      <span className="relative z-10 flex shrink-0 items-center gap-2.5">
        <PrMark card={card} />
        <ChecksMark summary={card.checks_summary} />
      </span>
      <Avatar name={requester} subject={card.requester} src={card.requester_person?.avatar_url ?? avatarOf(card.requester)} size={20} />
      <span className="w-10 shrink-0 text-right font-mono text-xs text-subtle" title={card.updated_at}>
        {shortAge(card.updated_at)}
      </span>
    </div>
  );
}
