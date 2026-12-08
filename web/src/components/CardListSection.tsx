// Modificado a partir de Vibe Kanban — packages/ui/src/components/IssueListSection.tsx (commit 3918b33).
// Licença Apache-2.0 (veja web/THIRD_PARTY_NOTICES.md). Alterações: sem Droppable, cabeçalho
// do Paperclip (GroupHeader), glifo de etapa, estado recolhido salvo com try/catch.
import { type MouseEvent, useCallback, useState } from "react";
import type { CardSummary, Stage } from "../api/types";
import { readStored, writeStored } from "../lib/storage";
import { CardListRow } from "./CardListRow";
import { GroupHeader } from "./GroupHeader";
import { StageGlyph } from "./StatusGlyph";

interface CardListSectionProps {
  stage: Stage;
  cards: CardSummary[];
  selectedKey: string | null;
  linkFor: (card: CardSummary) => string;
  onOpen: (card: CardSummary, event: MouseEvent<HTMLAnchorElement>) => void;
  defaultCollapsed?: boolean;
}

export function CardListSection({ stage, cards, selectedKey, linkFor, onOpen, defaultCollapsed = false }: CardListSectionProps) {
  const storageKey = `kubbiai.lista.${stage.id}`;
  const [collapsed, setCollapsed] = useState(() => {
    const stored = readStored(storageKey);
    return stored === null ? defaultCollapsed : stored === "1";
  });
  const toggle = useCallback(() => {
    setCollapsed((value) => {
      writeStored(storageKey, value ? "0" : "1");
      return !value;
    });
  }, [storageKey]);

  return (
    <section aria-label={stage.name}>
      <GroupHeader
        label={stage.name}
        icon={<StageGlyph stage={stage.id} size="sm" />}
        count={cards.length}
        collapsible
        collapsed={collapsed}
        onToggle={toggle}
        className="sticky top-14 z-10 border-b border-border-soft bg-surface-2"
      />
      {!collapsed &&
        cards.map((card) => (
          <CardListRow key={card.key} card={card} to={linkFor(card)} selected={card.key === selectedKey} onOpen={(event) => onOpen(card, event)} />
        ))}
    </section>
  );
}
