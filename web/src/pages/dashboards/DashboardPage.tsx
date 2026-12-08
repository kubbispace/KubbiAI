// ADR 0012: one dashboard. The definition comes from the platform; the numbers come from running its
// queries now, with the access of whoever is looking, and are drawn with the platform's own charts.
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, ChartColumnBig, Copy, Download, Ellipsis, History, Images, MessagesSquare, Pencil, RefreshCw, Send, Share2, ShieldCheck, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { type Dashboard, type DashboardData, dashboardKeys, dashboardsApi } from "../../api/dashboards";
import { EmptyState } from "../../components/EmptyState";
import { PageHeader } from "../../components/PageHeader";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Button, IconButton, LinkButton } from "../../components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "../../components/ui/dropdown-menu";
import { Input, Select, Textarea } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { useTitle } from "../../lib/useTitle";
import { Blocks, EdgeStatus } from "./blocks";
import { DeleteDialog, SaveDialog, ShareDialog, SnapshotDialog, SnapshotsDrawer, SourcesDrawer, VersionsDrawer } from "./dialogs";
import { daysLeft, edgeLabel, LifeBadge, REFRESH_LABEL, REFRESH_MS, RunAsLabel, SharingLabel, TeamBadge } from "./shared";

function periodLabel(key: string, tr: (en: string, ptBr: string) => string): string {
  switch (key) {
    case "15m":
      return tr("Last 15 min", "Últimos 15 min");
    case "1h":
      return tr("Last hour", "Última hora");
    case "6h":
      return tr("Last 6 h", "Últimas 6 h");
    case "24h":
      return tr("Last 24 h", "Últimas 24 h");
    case "7d":
      return tr("Last 7 days", "Últimos 7 dias");
    case "30d":
      return tr("Last 30 days", "Últimos 30 dias");
    default:
      return key;
  }
}

function Title({ dashboard }: { dashboard: Dashboard }) {
  const { tr } = useI18n();
  const toast = useToast();
  const client = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(dashboard.title);
  const rename = useMutation({
    mutationFn: (title: string) => dashboardsApi.patch(dashboard.id, { title }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: dashboardKeys.all });
      toast.success(tr("Renamed.", "Nome trocado."));
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  if (!editing)
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5">
        <span className="truncate">{dashboard.title}</span>
        {dashboard.can_edit && (
          <IconButton
            label={tr("Rename", "Renomear")}
            onClick={() => {
              setDraft(dashboard.title);
              setEditing(true);
            }}
          >
            <Pencil className="size-3.5" aria-hidden="true" />
          </IconButton>
        )}
      </span>
    );
  const done = (event?: FormEvent) => {
    event?.preventDefault();
    setEditing(false);
    if (draft.trim() && draft.trim() !== dashboard.title) rename.mutate(draft.trim());
  };
  return (
    <form onSubmit={done} className="w-full max-w-md">
      <Input
        aria-label={tr("Dashboard name", "Nome do dashboard")}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => done()}
        onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
        maxLength={120}
        autoFocus
        className="h-8 text-base font-black"
      />
    </form>
  );
}

function ConversationPanel({ dashboard, onClose }: { dashboard: Dashboard; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [text, setText] = useState("");
  const versions = useQuery({ queryKey: dashboardKeys.versions(dashboard.id), queryFn: () => dashboardsApi.versions(dashboard.id) });
  const ask = useMutation({
    mutationFn: () => dashboardsApi.ask(dashboard.id, text.trim()),
    onSuccess: () => {
      setText("");
      toast.success(tr("Request sent. The change becomes a new version.", "Pedido enviado. A mudança vira uma versão nova."));
    },
  });
  const origin = dashboard.origin;
  const link =
    origin?.kind === "item"
      ? `/itens/${encodeURIComponent(origin.ref)}`
      : origin?.kind === "chat"
        ? `/chat/${encodeURIComponent(origin.ref)}`
        : origin?.kind === "investigacao"
          ? "/chat"
          : origin?.kind === "dashboard"
            ? `/dashboards/${origin.ref}`
            : null;
  return (
    <aside aria-label={tr("Dashboard conversation", "Conversa do dashboard")} className="flex min-h-0 flex-col rounded-card border border-border-soft bg-surface lg:sticky lg:top-[72px] lg:max-h-[calc(100dvh-88px)]">
      <header className="flex items-center gap-2 border-b border-border-soft px-4 py-2.5">
        <MessagesSquare className="size-4 text-muted" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-extrabold">{tr("Conversation", "Conversa")}</p>
          <p className="truncate text-xs text-muted">
            {origin ? (
              <>
                {tr("From", "Veio de")}{" "}
                {origin.kind === "item"
                  ? `item ${origin.ref}`
                  : origin.kind === "chat"
                    ? tr("a Chat conversation", "uma conversa do Chat")
                    : origin.kind === "investigacao"
                      ? tr("an investigation", "uma investigação")
                      : tr("another dashboard", "outro dashboard")}
                {link && (
                  <>
                    {" · "}
                    <Link to={link} className="font-bold text-primary-fg hover:underline">
                      {tr("open", "abrir")}
                    </Link>
                  </>
                )}
              </>
            ) : (
              tr("Created without a conversation", "Feito sem conversa")
            )}
          </p>
        </div>
        <Button size="sm" variant="ghost" onClick={onClose}>
          {t("common.close")}
        </Button>
      </header>
      <ol className="min-h-0 flex-1 space-y-2 overflow-y-auto px-4 py-3 text-[13px]">
        {(versions.data?.data ?? []).map((v) => (
          <li key={v.version} className={cn("rounded-2xl px-3 py-2", v.via_agent ? "bg-surface-2" : "ml-6 bg-primary-soft")}>
            <p className="pb-0.5 text-xs font-bold text-muted">
              {v.via_agent ? tr("AI", "IA") : v.author_name} · v{v.version} · <RelativeTime value={v.created_at} />
            </p>
            {v.note}
          </li>
        ))}
      </ol>
      {origin?.kind === "item" && dashboard.can_edit ? (
        <form
          className="space-y-2 border-t border-border-soft px-4 py-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (text.trim()) ask.mutate();
          }}
        >
          <Textarea
            aria-label={tr("Ask the AI for a change", "Peça uma mudança à IA")}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={tr('Ask for a change: "split the chart by rule"…', "Peça uma mudança: “separa o gráfico por regra”…")}
            className="min-h-16"
          />
          <div className="flex items-center gap-2">
            <p className="flex-1 text-xs text-muted">{tr(`Goes to item ${origin.ref} conversation.`, `Vai para a conversa do item ${origin.ref}.`)}</p>
            <Button type="submit" variant="primary" size="sm" busy={ask.isPending} icon={<Send className="size-3.5" aria-hidden="true" />} disabled={!text.trim()}>
              {t("common.send")}
            </Button>
          </div>
          {ask.error && <InlineError error={ask.error} />}
        </form>
      ) : (
        <p className="border-t border-border-soft px-4 py-3 text-xs text-muted">{tr("To make changes, ask the AI in the original conversation.", "Para mudar, peça à IA na conversa de origem.")}</p>
      )}
    </aside>
  );
}

function Filters({ data, filters, onChange }: { data: DashboardData; filters: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void }) {
  const { t, tr } = useI18n();
  if (!data.filtros.length) return null;
  return (
    <section aria-label={tr("Filters", "Filtros")} className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-card border border-border-soft bg-surface px-4 py-3">
      {data.filtros.map((f) => {
        const value = filters[f.id] ?? data.filters[f.id];
        if (f.tipo === "edges") {
          const options = f.opcoes ?? [];
          const chosen = (Array.isArray(value) ? value : options) as string[];
          return (
            <fieldset key={f.id} className="flex min-w-0 flex-wrap items-center gap-1.5">
              <legend className="sr-only">{f.rotulo}</legend>
              <span className="mr-1 text-xs font-bold text-muted">{f.rotulo}</span>
              {options.map((edge) => {
                const on = chosen.includes(edge);
                return (
                  <button
                    key={edge}
                    type="button"
                    aria-pressed={on}
                    onClick={() => {
                      const next = on ? chosen.filter((e) => e !== edge) : [...chosen, edge];
                      if (next.length) onChange({ ...filters, [f.id]: next });
                    }}
                    className={cn("h-7 rounded-md border px-2 font-mono text-xs font-semibold", on ? "border-primary bg-primary-soft text-primary-fg" : "border-border-soft text-muted hover:bg-hover")}
                  >
                    {edgeLabel(edge)}
                  </button>
                );
              })}
              {chosen.length < options.length && (
                <button type="button" onClick={() => onChange({ ...filters, [f.id]: options })} className="h-7 px-1.5 text-xs font-bold text-primary-fg hover:underline">
                  {t("common.all")}
                </button>
              )}
            </fieldset>
          );
        }
        return (
          <div key={f.id} className="flex items-center gap-2 text-xs font-bold text-muted">
            <span aria-hidden="true">{f.rotulo}</span>
            <Select aria-label={f.rotulo} value={String(value ?? "")} onChange={(e) => onChange({ ...filters, [f.id]: e.target.value })} className="w-40 text-[13px] font-normal text-fg">
              {(f.opcoes ?? []).map((o) => (
                <option key={o} value={o}>
                  {f.tipo === "periodo" ? periodLabel(o, tr) : o}
                </option>
              ))}
            </Select>
          </div>
        );
      })}
      <p className="ml-auto text-xs text-muted">{tr("Filters only affect your view.", "Os filtros mudam só a sua visão.")}</p>
    </section>
  );
}

export function DashboardPage() {
  const { tr } = useI18n();
  const { id = "" } = useParams();
  const dashboard = useQuery({ queryKey: dashboardKeys.one(id), queryFn: ({ signal }) => dashboardsApi.get(id, signal), retry: false });
  useTitle(dashboard.data?.title ?? "Dashboard");
  if (dashboard.data === undefined)
    return (
      <>
        <PageHeader title="Dashboard" crumbs={<Crumb />} />
        <div className="px-4 py-4 md:px-6">
          {dashboard.error ? (
            <EmptyState
              icon={<ChartColumnBig className="size-5" />}
              title={tr("Dashboard unavailable", "Dashboard indisponível")}
              message={messageOf(dashboard.error)}
              action={<LinkButton to="/dashboards">{tr("View dashboards", "Ver dashboards")}</LinkButton>}
            />
          ) : (
            <LoadingRows rows={6} />
          )}
        </div>
      </>
    );
  return <View key={dashboard.data.id} dashboard={dashboard.data} />;
}

function Crumb() {
  const { t } = useI18n();
  return (
    <Link to="/dashboards" className="hidden shrink-0 text-sm font-semibold text-muted hover:text-fg sm:inline">
      {t("nav.dashboards")} ›
    </Link>
  );
}

type Open = "save" | "share" | "versions" | "sources" | "snapshot" | "snapshots" | "delete" | null;

function View({ dashboard }: { dashboard: Dashboard }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [filters, setFilters] = useState<Record<string, unknown>>({});
  const [dialog, setDialog] = useState<Open>(null);
  const [chat, setChat] = useState(!dashboard.saved && dashboard.origin !== null);
  const [forcing, setForcing] = useState(false);
  const data = useQuery({
    queryKey: dashboardKeys.data(dashboard.id, dashboard.version, filters),
    queryFn: () => dashboardsApi.data(dashboard.id, filters, forcing),
    placeholderData: keepPreviousData,
    refetchInterval: REFRESH_MS[dashboard.refresh],
    retry: false,
  });
  const refresh = async () => {
    setForcing(true);
    try {
      const fresh = await dashboardsApi.data(dashboard.id, filters, true);
      client.setQueryData(dashboardKeys.data(dashboard.id, dashboard.version, filters), fresh);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setForcing(false);
    }
  };
  const duplicate = useMutation({
    mutationFn: () => dashboardsApi.duplicate(dashboard.id),
    onSuccess: (copy) => {
      void client.invalidateQueries({ queryKey: dashboardKeys.all, exact: true });
      toast.success(tr("Copy created (temporary, only yours).", "Cópia criada (temporária, só sua)."));
      navigate(`/dashboards/${copy.id}`);
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  const exportCsv = async () => {
    try {
      const { name, blob } = await dashboardsApi.exportCsv(dashboard.id, filters);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(messageOf(error));
    }
  };
  const stale = forcing || (data.isFetching && data.isPlaceholderData);
  const days = daysLeft(dashboard.expires_at);

  return (
    <>
      <PageHeader
        crumbs={<Crumb />}
        title={<Title dashboard={dashboard} />}
        titleTag="p"
        actions={
          <>
            <Button size="md" variant="ghost" className="hidden sm:inline-flex" icon={<RefreshCw className={cn("size-3.5", stale && "animate-spin")} aria-hidden="true" />} onClick={() => void refresh()} disabled={forcing}>
              {stale ? (
                tr("Refreshing…", "Atualizando…")
              ) : data.data ? (
                <>
                  {tr("Updated", "Atualizado")} <RelativeTime value={data.data.computed_at} />
                </>
              ) : (
                tr("Refresh", "Atualizar")
              )}
            </Button>
            <Button size="md" variant="ghost" aria-pressed={chat} icon={<MessagesSquare className="size-3.5" aria-hidden="true" />} onClick={() => setChat(!chat)}>
              <span className="hidden md:inline">{tr("Conversation", "Conversa")}</span>
            </Button>
            {dashboard.saved ? (
              dashboard.can_edit && (
                <Button size="md" icon={<Share2 className="size-3.5" aria-hidden="true" />} onClick={() => setDialog("share")}>
                  <span className="hidden sm:inline">{tr("Share", "Compartilhar")}</span>
                </Button>
              )
            ) : (
              dashboard.can_edit && (
                <Button size="md" variant="primary" onClick={() => setDialog("save")}>
                  {t("common.save")}
                </Button>
              )
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton label={tr("More actions", "Mais ações")}>
                  <Ellipsis className="size-4" aria-hidden="true" />
                </IconButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuItem className="sm:hidden" onSelect={() => void refresh()}>
                  <RefreshCw className="size-4" aria-hidden="true" /> {tr("Refresh now", "Atualizar agora")}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setDialog("sources")}>
                  <ShieldCheck className="size-4" aria-hidden="true" /> {tr("Sources & security", "Fontes e segurança")}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setDialog("versions")}>
                  <History className="size-4" aria-hidden="true" /> {tr("Version history", "Histórico de versões")}
                </DropdownMenuItem>
                {dashboard.saved && dashboard.can_edit && (
                  <DropdownMenuItem onSelect={() => setDialog("save")}>
                    <Pencil className="size-4" aria-hidden="true" /> {tr("Team, description & refresh", "Time, descrição e atualização")}
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onSelect={() => duplicate.mutate()}>
                  <Copy className="size-4" aria-hidden="true" /> {tr("Duplicate", "Duplicar")}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void exportCsv()}>
                  <Download className="size-4" aria-hidden="true" /> {tr("Export CSV", "Exportar CSV")}
                </DropdownMenuItem>
                {dashboard.snapshots_enabled && (
                  <DropdownMenuItem onSelect={() => setDialog("snapshot")}>
                    <Camera className="size-4" aria-hidden="true" /> {tr("Save evidence snapshot", "Guardar foto para evidência")}
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onSelect={() => setDialog("snapshots")}>
                  <Images className="size-4" aria-hidden="true" /> {tr("Saved snapshots", "Fotos guardadas")}
                </DropdownMenuItem>
                {dashboard.can_delete && (
                  <>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem className="text-critical-fg" onSelect={() => setDialog("delete")}>
                      <Trash2 className="size-4" aria-hidden="true" /> {t("common.delete")}
                    </DropdownMenuItem>
                  </>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />

      <div className={cn("mx-auto grid w-full max-w-[1600px] gap-4 px-4 py-4 md:px-6", chat && "lg:grid-cols-[minmax(0,1fr)_360px]")}>
        <div className="min-w-0 space-y-4">
          {!dashboard.saved && (
            <div className="flex flex-wrap items-center gap-3 rounded-card border border-yellow/40 bg-yellow-soft px-4 py-3 text-[13px] text-yellow-fg">
              <p className="min-w-0 flex-1">
                <strong>{tr("Temporary:", "Temporário:")}</strong>{" "}
                {tr(`expires in ${days} ${days === 1 ? "day" : "days"}. Save to keep and share.`, `some em ${days} ${days === 1 ? "dia" : "dias"}. Salve para manter e compartilhar.`)}
              </p>
              {dashboard.can_edit && (
                <Button size="sm" variant="primary" onClick={() => setDialog("save")}>
                  {tr("Save dashboard", "Salvar dashboard")}
                </Button>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <LifeBadge dashboard={dashboard} />
            <TeamBadge team={dashboard.team_name} />
            <SharingLabel dashboard={dashboard} />
            <RunAsLabel />
            <span className="text-xs text-muted">
              {tr("Refresh", "Atualização")}: {REFRESH_LABEL[dashboard.refresh]}
            </span>
            <button type="button" onClick={() => setDialog("versions")} className="font-mono text-xs text-muted hover:text-fg hover:underline">
              v{dashboard.version}
            </button>
          </div>
          {dashboard.description && <p className="text-[13px] text-muted">{dashboard.description}</p>}

          {data.data === undefined ? (
            data.error ? (
              <ErrorBox error={data.error} onRetry={() => void data.refetch()} />
            ) : (
              <LoadingRows rows={6} label={tr("Running queries with your access…", "Rodando as consultas com o seu acesso…")} />
            )
          ) : (
            <>
              <Filters data={data.data} filters={filters} onChange={setFilters} />
              <EdgeStatus data={data.data} stale={stale} />
              {data.error && <InlineError error={data.error} />}
              <Blocks data={data.data} stale={stale} wide={!chat} />
            </>
          )}
        </div>
        {chat && <ConversationPanel dashboard={dashboard} onClose={() => setChat(false)} />}
      </div>

      {dialog === "save" && <SaveDialog dashboard={dashboard} onClose={() => setDialog(null)} />}
      {dialog === "share" && <ShareDialog dashboard={dashboard} onClose={() => setDialog(null)} />}
      {dialog === "versions" && <VersionsDrawer dashboard={dashboard} onClose={() => setDialog(null)} />}
      {dialog === "sources" && <SourcesDrawer dashboard={dashboard} onClose={() => setDialog(null)} />}
      {dialog === "snapshot" && <SnapshotDialog dashboard={dashboard} filters={filters} onClose={() => setDialog(null)} />}
      {dialog === "snapshots" && <SnapshotsDrawer dashboard={dashboard} onClose={() => setDialog(null)} />}
      {dialog === "delete" && (
        <DeleteDialog
          dashboard={dashboard}
          onClose={() => setDialog(null)}
          onDeleted={() => {
            void client.invalidateQueries({ queryKey: dashboardKeys.all, exact: true });
            toast.success(tr("Dashboard deleted.", "Dashboard excluído."));
            navigate("/dashboards");
          }}
        />
      )}
    </>
  );
}
