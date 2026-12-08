// The chat outside the item (ADR 0008): a floating panel that stays while the person moves around the
// platform, with the history of the items' conversations. It lives in the app shell, so changing
// pages never closes it; its state is a per-viewer convenience kept in this browser.
// - "Desanexar" on an item opens its conversation here; "Abrir em outra janela" pops it into a window
//   of its own (a second monitor) at /conversa/:key.
// - The history lists the items' conversations the person sees, latest first (or only theirs).
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, History, Maximize2, MessagesSquare, Minimize2, Minus, X } from "lucide-react";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { conversationApi, type DocumentKind } from "../api/conversation";
import { work } from "../api/work";
import { RelativeTime } from "../components/RelativeTime";
import { ErrorBox, LoadingRows } from "../components/QueryState";
import { IconButton } from "../components/ui/button";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { stageName } from "../lib/labels";
import { readStored, writeStored } from "../lib/storage";
import { ConversationPanel } from "../pages/work/conversation/ConversationPanel";
import { useConversation } from "../pages/work/conversation/useConversation";
import { workKeys } from "../pages/work/model";

export interface DockState {
  key: string | null;
  view: "chat" | "history";
  size: "normal" | "tall";
  minimized: boolean;
}

const CLOSED: DockState = { key: null, view: "chat", size: "normal", minimized: false };
const STORE = "chat.dock";

function stored(): DockState {
  try {
    const value = JSON.parse(readStored(STORE) ?? "null");
    return value && typeof value === "object" ? { ...CLOSED, ...value } : CLOSED;
  } catch {
    return CLOSED;
  }
}

interface DockApi {
  dock: DockState;
  open: (key: string) => void;
  history: () => void;
  close: () => void;
  set: (patch: Partial<DockState>) => void;
}

const Ctx = createContext<DockApi | null>(null);

export function ChatDockProvider({ children }: { children: ReactNode }) {
  const [dock, setDock] = useState<DockState>(stored);
  useEffect(() => writeStored(STORE, dock.key || dock.view === "history" ? JSON.stringify(dock) : null), [dock]);
  const set = useCallback((patch: Partial<DockState>) => setDock((d) => ({ ...d, ...patch })), []);
  const api = useMemo<DockApi>(
    () => ({
      dock,
      open: (key) => setDock((d) => ({ ...d, key, view: "chat", minimized: false })),
      history: () => setDock((d) => ({ ...d, view: "history", minimized: false })),
      close: () => setDock(CLOSED),
      set,
    }),
    [dock, set],
  );
  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}

const NONE: DockApi = { dock: CLOSED, open: () => {}, history: () => {}, close: () => {}, set: () => {} };

export function useChatDock(): DockApi {
  return useContext(Ctx) ?? NONE;
}

/** The pop-out window of one conversation: a browser window of its own, sized for a chat. */
export function popOut(key: string) {
  // The router's basename (main.tsx): the window opens the platform's own pop-out page.
  window.open(`/kubbi/app/conversa/${encodeURIComponent(key)}`, `conversa-${key}`, "popup,width=520,height=820");
}

/** One item's conversation, live: used by the dock and by the pop-out window. */
export function ItemConversation({ itemKey, onOpenDocument }: { itemKey: string; onOpenDocument: (kind: DocumentKind, version: number) => void }) {
  const detail = useQuery({ queryKey: workKeys.item(itemKey), queryFn: ({ signal }) => work.get(itemKey, signal), retry: false });
  const conversation = useConversation(itemKey);
  if (detail.error) return <ErrorBox error={detail.error} />;
  return <ConversationPanel itemKey={itemKey} teamId={detail.data?.team_id} snapshot={conversation.snapshot} connection={conversation.connection} error={conversation.error} onOpenDocument={onOpenDocument} />;
}

export function ConversationHistory({ onPick, current }: { onPick: (key: string) => void; current?: string | null }) {
  const { tr } = useI18n();
  const [mine, setMine] = useState(readStored("chat.history.mine") === "1");
  const recent = useQuery({ queryKey: ["conversations", mine], queryFn: ({ signal }) => conversationApi.recent(mine, signal), refetchInterval: 20_000 });
  const choose = (value: boolean) => {
    setMine(value);
    writeStored("chat.history.mine", value ? "1" : null);
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <fieldset className="flex gap-1 border-0 border-b border-border-soft px-3 py-2">
        <legend className="sr-only">{tr("Which conversations", "Quais conversas")}</legend>
        {[
          { value: false, label: tr("My teams", "Dos meus times") },
          { value: true, label: tr("Only mine", "Só as minhas") },
        ].map((o) => (
          <button key={String(o.value)} type="button" aria-pressed={mine === o.value} onClick={() => choose(o.value)} className={cn("rounded-pill px-2.5 py-1 text-xs font-semibold", mine === o.value ? "bg-primary-soft text-primary-fg" : "text-muted hover:bg-hover")}>
            {o.label}
          </button>
        ))}
      </fieldset>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {recent.isLoading ? (
          <div className="p-3">
            <LoadingRows rows={4} />
          </div>
        ) : recent.error ? (
          <div className="p-3">
            <ErrorBox error={recent.error} />
          </div>
        ) : recent.data?.data.length ? (
          <ul aria-label={tr("Recent conversations", "Conversas recentes")}>
            {recent.data.data.map((c) => (
              <li key={c.key}>
                <button type="button" onClick={() => onPick(c.key)} className={cn("block w-full border-b border-border-soft/70 px-3 py-2.5 text-left hover:bg-hover", current === c.key && "bg-primary-soft/40")}>
                  <span className="flex items-baseline gap-2">
                    <span className="shrink-0 whitespace-nowrap font-mono text-xs text-muted">{c.key}</span>
                    <span className="min-w-0 flex-1 truncate text-[13px] font-semibold">{c.title}</span>
                    <span className="shrink-0 text-[11px] text-subtle">{c.at && <RelativeTime value={c.at} />}</span>
                  </span>
                  <span className="mt-0.5 block truncate text-xs text-muted">
                    <span className="text-subtle">{stageName(c.stage)} · </span>
                    {c.last ? `${c.last.author_person?.display_name ?? c.last.author}: ${c.last.body}` : c.status_detail || tr("No messages yet.", "Sem mensagens ainda.")}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="px-3 py-6 text-center text-[13px] text-muted">{tr("No conversations yet. Send an item to the AI pipeline.", "Nenhuma conversa. Envie um item para a esteira de IA.")}</p>
        )}
      </div>
    </div>
  );
}

export function ChatDock() {
  const { t, tr } = useI18n();
  const { dock, open, close, set } = useChatDock();
  const navigate = useNavigate();
  const detail = useQuery({ queryKey: workKeys.item(dock.key ?? ""), queryFn: ({ signal }) => work.get(dock.key ?? "", signal), enabled: Boolean(dock.key), retry: false });
  const visible = Boolean(dock.key) || dock.view === "history";
  if (!visible) return null;
  const title = dock.view === "history" ? t("nav.ai_conversations") : (detail.data?.title ?? dock.key ?? "");
  if (dock.minimized) {
    return (
      <button type="button" onClick={() => set({ minimized: false })} className="fixed right-4 bottom-4 z-40 inline-flex max-w-[min(360px,calc(100vw-32px))] items-center gap-2 rounded-pill border border-border bg-surface px-4 py-2.5 text-[13px] font-bold shadow-lg hover:bg-hover">
        <MessagesSquare className="size-4 text-primary-fg" aria-hidden="true" />
        {dock.key && <span className="shrink-0 whitespace-nowrap font-mono text-xs text-muted">{dock.key}</span>}
        <span className="truncate">{dock.view === "history" ? t("nav.ai_conversations") : tr("AI conversation", "Conversa com a IA")}</span>
      </button>
    );
  }
  return (
    <section
      aria-label={tr("AI conversation window", "Janela da conversa com a IA")}
      className={cn(
        "fixed z-40 flex flex-col overflow-hidden border border-border bg-surface shadow-2xl",
        // Phones: the whole screen; larger screens: a corner window, normal or tall.
        "inset-0 sm:inset-auto sm:right-4 sm:bottom-4 sm:rounded-xl",
        dock.size === "tall" ? "sm:h-[calc(100dvh-32px)] sm:w-[min(560px,calc(100vw-32px))]" : "sm:h-[min(640px,calc(100dvh-32px))] sm:w-[min(440px,calc(100vw-32px))]",
      )}
    >
      <header className="flex shrink-0 items-center gap-1.5 border-b border-border-soft px-3 py-2">
        <MessagesSquare className="size-4 shrink-0 text-primary-fg" aria-hidden="true" />
        <span className="min-w-0 flex-1">
          {dock.view === "chat" && dock.key ? (
            <Link to={`/itens/${encodeURIComponent(dock.key)}`} className="flex min-w-0 items-baseline gap-1.5 hover:text-primary-fg" title={tr("Open item", "Abrir o item")}>
              <span className="shrink-0 whitespace-nowrap font-mono text-xs text-muted">{dock.key}</span>
              <span className="truncate text-[13px] font-bold">{title}</span>
            </Link>
          ) : (
            <span className="text-[13px] font-bold">{title}</span>
          )}
        </span>
        <IconButton label={dock.view === "history" ? tr("Back to conversation", "Voltar para a conversa") : tr("Conversation history", "Histórico de conversas")} onClick={() => set({ view: dock.view === "history" && dock.key ? "chat" : "history" })} disabled={dock.view === "history" && !dock.key}>
          <History className="size-4" aria-hidden="true" />
        </IconButton>
        <span className="hidden sm:contents">
          <IconButton label={dock.size === "tall" ? tr("Shrink", "Reduzir") : tr("Expand", "Aumentar")} onClick={() => set({ size: dock.size === "tall" ? "normal" : "tall" })}>
            {dock.size === "tall" ? <Minimize2 className="size-4" aria-hidden="true" /> : <Maximize2 className="size-4" aria-hidden="true" />}
          </IconButton>
        </span>
        {dock.key && dock.view === "chat" && (
          <IconButton
            label={tr("Open in new window", "Abrir em outra janela")}
            onClick={() => {
              popOut(dock.key as string);
              close();
            }}
          >
            <ExternalLink className="size-4" aria-hidden="true" />
          </IconButton>
        )}
        <IconButton label={tr("Minimize", "Minimizar")} onClick={() => set({ minimized: true })}>
          <Minus className="size-4" aria-hidden="true" />
        </IconButton>
        <IconButton label={t("common.close")} onClick={close}>
          <X className="size-4" aria-hidden="true" />
        </IconButton>
      </header>
      {dock.view === "history" || !dock.key ? (
        <ConversationHistory current={dock.key} onPick={(key) => open(key)} />
      ) : (
        <ItemConversation key={dock.key} itemKey={dock.key} onOpenDocument={() => navigate(`/itens/${encodeURIComponent(dock.key as string)}`)} />
      )}
    </section>
  );
}
