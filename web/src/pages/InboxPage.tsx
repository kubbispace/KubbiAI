import { Archive, ArchiveRestore, CheckCheck, Inbox, MailOpen } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/platform";
import type { Notification } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { Avatar } from "../components/Person";
import { ErrorBox, LoadingRows } from "../components/QueryState";
import { RelativeTime } from "../components/RelativeTime";
import { Button, IconButton } from "../components/ui/button";
import { Kbd } from "../components/ui/field";
import { Tabs, TabsList, TabsTrigger } from "../components/ui/tabs";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { messageOf } from "../lib/errors";
import { shouldHandlePageShortcut } from "../lib/keyboardShortcuts";
import { keys, queryClient, useNotifications } from "../lib/queries";
import { readStored, writeStored } from "../lib/storage";
import { useTitle } from "../lib/useTitle";

type Tab = "unread" | "all" | "archived";
const ARCHIVE_KEY = "kubbiai.inbox.archived";

/** The API has no archive yet: archiving is a per-viewer convenience kept in this browser. */
function useArchive() {
  const [ids, setIds] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(readStored(ARCHIVE_KEY) ?? "[]") as string[]);
    } catch {
      return new Set();
    }
  });
  const toggle = useCallback((id: string) => {
    setIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      writeStored(ARCHIVE_KEY, JSON.stringify([...next].slice(-500)));
      return next;
    });
  }, []);
  return { ids, toggle };
}

export function InboxPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.inbox"));
  const { nameOf, avatarOf } = useSession();
  const toast = useToast();
  const navigate = useNavigate();
  const query = useNotifications();
  const archive = useArchive();
  const [tab, setTab] = useState<Tab>("unread");
  const [selected, setSelected] = useState<string | null>(null);
  const items = query.data?.items ?? [];

  const visible = useMemo(
    () =>
      items.filter((item) => {
        const archived = archive.ids.has(String(item.id));
        if (tab === "archived") return archived;
        if (archived) return false;
        return tab === "all" || !item.read;
      }),
    [items, archive.ids, tab],
  );
  const unreadCount = items.filter((item) => !item.read && !archive.ids.has(String(item.id))).length;

  // Keep a row selected so j/k/Enter/r/a act at once, and never point at a row that left the list.
  useEffect(() => {
    if (!visible.some((item) => String(item.id) === selected)) setSelected(visible.length ? String(visible[0].id) : null);
  }, [visible, selected]);

  const setRead = useCallback(
    async (item: Notification) => {
      if (item.read) return;
      queryClient.setQueryData(keys.notifications, (data: typeof query.data) =>
        data ? { items: data.items.map((n) => (n.id === item.id ? { ...n, read: true } : n)), unread: Math.max(0, data.unread - 1) } : data,
      );
      try {
        await api.markRead(item.id);
      } catch (err) {
        toast.error(messageOf(err));
      }
      void queryClient.invalidateQueries({ queryKey: keys.notifications });
      void queryClient.invalidateQueries({ queryKey: keys.stats });
    },
    [toast],
  );

  const openItem = useCallback(
    (item: Notification) => {
      void setRead(item);
      if (item.card_key) navigate(`/itens/${encodeURIComponent(item.card_key)}`);
    },
    [navigate, setRead],
  );

  const markAll = async () => {
    try {
      await api.markAllRead();
      void queryClient.invalidateQueries({ queryKey: keys.notifications });
      void queryClient.invalidateQueries({ queryKey: keys.stats });
    } catch (err) {
      toast.error(messageOf(err));
    }
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!shouldHandlePageShortcut(event) || !visible.length) return;
      const index = visible.findIndex((item) => String(item.id) === selected);
      const current = index >= 0 ? visible[index] : undefined;
      if (event.key === "j" || event.key === "ArrowDown" || event.key === "k" || event.key === "ArrowUp") {
        event.preventDefault();
        const down = event.key === "j" || event.key === "ArrowDown";
        const next = visible[down ? Math.min(visible.length - 1, index + 1) : Math.max(0, index - 1)];
        if (next) {
          setSelected(String(next.id));
          document.querySelector(`[data-inbox-row="${next.id}"]`)?.scrollIntoView({ block: "nearest" });
        }
      } else if (current && event.key === "Enter") {
        event.preventDefault();
        openItem(current);
      } else if (current && event.key === "r") {
        event.preventDefault();
        void setRead(current);
      } else if (current && (event.key === "a" || event.key === "y")) {
        event.preventDefault();
        archive.toggle(String(current.id));
        const next = visible[index + 1] ?? visible[index - 1];
        setSelected(next ? String(next.id) : null);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [visible, selected, openItem, setRead, archive]);

  return (
    <>
      <PageHeader
        title={t("nav.inbox")}
        actions={
          unreadCount > 0 ? (
            <Button size="sm" icon={<CheckCheck className="size-3.5" aria-hidden="true" />} onClick={() => void markAll()}>
              {tr("Mark all as read", "Marcar todas como lidas")}
            </Button>
          ) : null
        }
      />
      <div className="border-b border-border-soft px-4 md:px-6">
        <Tabs value={tab} onValueChange={(value) => setTab(value as Tab)}>
          <TabsList className="border-b-0">
            <TabsTrigger value="unread">
              {tr("Unread", "Não lidas")} <span className="font-mono text-xs text-subtle">{unreadCount}</span>
            </TabsTrigger>
            <TabsTrigger value="all">{t("common.all")}</TabsTrigger>
            <TabsTrigger value="archived">{tr("Archived", "Arquivadas")}</TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      <div className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
        {query.data === undefined ? (
          <div className="px-6 py-4">{query.error ? <ErrorBox error={query.error} onRetry={() => void query.refetch()} /> : <LoadingRows />}</div>
        ) : visible.length === 0 ? (
          <EmptyState
            icon={<Inbox className="size-5" />}
            title={
              tab === "unread"
                ? tr("All caught up", "Tudo lido")
                : tab === "archived"
                  ? tr("Nothing archived", "Nada arquivado")
                  : tr("No notifications", "Sem notificações")
            }
            message={
              tab === "archived"
                ? tr("Press A on a notification to archive it here.", "Use a tecla A numa notificação para arquivá-la aqui.")
                : tr("Alerts for specs, checks, and heartbeats appear here.", "Avisos de specs, checks e heartbeats aparecem aqui.")
            }
          />
        ) : (
          <ul aria-label={tr("Notifications", "Notificações")}>
            {visible.map((item) => {
              const id = String(item.id);
              const archived = archive.ids.has(id);
              return (
                <li
                  key={id}
                  data-inbox-row={id}
                  aria-current={selected === id ? "true" : undefined}
                  className={cn("group relative flex h-10 items-center gap-3 border-b border-border-soft/70 px-4 md:px-6 hover:bg-hover", selected === id && "bg-selected hover:bg-selected")}
                >
                  <span className={cn("size-2 shrink-0 rounded-full", item.read ? "bg-transparent" : "bg-primary")} aria-hidden="true" />
                  {!item.read && <span className="sr-only">{tr("Unread:", "Não lida:")}</span>}
                  {item.actor ? (
                    <Avatar name={item.actor_person?.display_name ?? nameOf(item.actor)} subject={item.actor} src={item.actor_person?.avatar_url ?? avatarOf(item.actor)} size={24} />
                  ) : (
                    <span className="size-6 shrink-0" aria-hidden="true" />
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setSelected(id);
                      openItem(item);
                    }}
                    className="flex min-w-0 flex-1 items-center gap-3 text-left after:absolute after:inset-0 after:content-['']"
                  >
                    <span className={cn("shrink-0 truncate text-[13px] md:max-w-[45%]", item.read ? "font-semibold" : "font-extrabold")}>{item.title}</span>
                    <span className="hidden min-w-0 flex-1 truncate text-[13px] text-muted md:inline">{item.body}</span>
                  </button>
                  {item.card_key && <span className="hidden shrink-0 font-mono text-xs text-muted sm:inline">{item.card_key}</span>}
                  <RelativeTime value={item.created_at} className="shrink-0 text-right" />
                  <span className="relative z-10 flex shrink-0 gap-0.5 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100">
                    {!item.read && (
                      <IconButton label={tr("Mark as read", "Marcar como lida")} shortcut="R" onClick={() => void setRead(item)}>
                        <MailOpen className="size-4" aria-hidden="true" />
                      </IconButton>
                    )}
                    <IconButton label={archived ? tr("Unarchive", "Desarquivar") : t("common.archive")} shortcut="A" onClick={() => archive.toggle(id)}>
                      {archived ? <ArchiveRestore className="size-4" aria-hidden="true" /> : <Archive className="size-4" aria-hidden="true" />}
                    </IconButton>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {visible.length > 0 && (
          <p className="flex flex-wrap items-center gap-3 px-4 py-3 text-xs text-subtle md:px-6">
            <span className="flex items-center gap-1"><Kbd>j</Kbd><Kbd>k</Kbd> {tr("navigate", "navegar")}</span>
            <span className="flex items-center gap-1"><Kbd>Enter</Kbd> {tr("open", "abrir")}</span>
            <span className="flex items-center gap-1"><Kbd>r</Kbd> {tr("mark as read", "marcar como lida")}</span>
            <span className="flex items-center gap-1"><Kbd>a</Kbd> {tr("archive", "arquivar")}</span>
          </p>
        )}
      </div>
    </>
  );
}
