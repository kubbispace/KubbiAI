// The pop-out window of an item's conversation (/conversa/:key): just the chat, for a second monitor.
// Opening the item or a document goes to the main window when it is still open.
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, MessagesSquare } from "lucide-react";
import { useParams } from "react-router-dom";
import { work } from "../../../api/work";
import { useI18n } from "../../../i18n";
import { ItemConversation } from "../../../layout/ChatDock";
import { useTitle } from "../../../lib/useTitle";
import { workKeys } from "../model";

function openInMain(key: string) {
  const url = `/kubbi/app/itens/${encodeURIComponent(key)}`;
  const main = window.opener && !window.opener.closed ? (window.opener as Window) : null;
  if (main) {
    main.location.assign(url);
    main.focus();
  } else {
    window.open(url, "_blank", "noopener");
  }
}

export function ConversationWindow() {
  const { tr } = useI18n();
  const { key = "" } = useParams();
  const detail = useQuery({ queryKey: workKeys.item(key), queryFn: ({ signal }) => work.get(key, signal), retry: false });
  useTitle(`${tr("Conversation", "Conversa")} · ${key}`);
  return (
    <div className="flex h-dvh flex-col bg-surface text-fg">
      <header className="flex shrink-0 items-center gap-2 border-b border-border-soft px-3 py-2.5">
        <MessagesSquare className="size-4 shrink-0 text-primary-fg" aria-hidden="true" />
        <span className="font-mono text-xs text-muted">{key}</span>
        <span className="min-w-0 flex-1 truncate text-[13px] font-bold">{detail.data?.title ?? ""}</span>
        <button type="button" onClick={() => openInMain(key)} className="inline-flex items-center gap-1 rounded-pill px-2.5 py-1 text-xs font-semibold text-primary-fg hover:bg-hover">
          <ExternalLink className="size-3.5" aria-hidden="true" /> {tr("Open item", "Abrir o item")}
        </button>
      </header>
      <div className="flex min-h-0 flex-1 flex-col">
        <ItemConversation itemKey={key} onOpenDocument={() => openInMain(key)} />
      </div>
    </div>
  );
}
