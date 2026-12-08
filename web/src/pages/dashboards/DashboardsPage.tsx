// ADR 0012: the dashboards the person may see: their own, their teams', shared with them.
import { useQuery } from "@tanstack/react-query";
import { ChartColumnBig, MessageSquarePlus, Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { dashboardKeys, dashboardsApi, type DashboardSummary } from "../../api/dashboards";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { ListSurface, PageHeader } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Button, LinkButton } from "../../components/ui/button";
import { Input } from "../../components/ui/field";
import { Tabs, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { useTitle } from "../../lib/useTitle";
import { LifeBadge, REFRESH_LABEL, SharingLabel, SourceChip, TeamBadge } from "./shared";

type Tab = "todos" | "meus" | "time" | "comigo" | "temporarios";

function Row({ dashboard }: { dashboard: DashboardSummary }) {
  const { tr } = useI18n();
  const { avatarOf } = useSession();
  return (
    <Link to={`/dashboards/${dashboard.id}`} className="flex items-center gap-3 border-b border-border-soft/70 px-4 py-2.5 hover:bg-hover md:px-6">
      <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary-soft text-primary-fg" aria-hidden="true">
        <ChartColumnBig className="size-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex min-w-0 items-center gap-2">
          <span className="truncate text-[13px] font-bold">{dashboard.title}</span>
          <LifeBadge dashboard={dashboard} />
        </span>
        <span className="block truncate text-xs text-muted">
          {dashboard.description || (dashboard.origin ? tr(`From "${dashboard.origin.title}"`, `Veio de “${dashboard.origin.title}”`) : tr("No description", "Sem descrição"))}
        </span>
        <span className="mt-1 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 md:hidden">
          <TeamBadge team={dashboard.team_name} />
          <SharingLabel dashboard={dashboard} compact />
        </span>
      </span>
      <span className="hidden w-60 shrink-0 xl:block">{dashboard.sources[0] && <SourceChip source={dashboard.sources[0]} />}</span>
      <span className="hidden w-20 shrink-0 md:block">
        <TeamBadge team={dashboard.team_name} />
      </span>
      <span className="hidden w-40 shrink-0 md:block">
        <SharingLabel dashboard={dashboard} compact />
      </span>
      <span className="hidden w-28 shrink-0 text-xs text-muted lg:block">{REFRESH_LABEL[dashboard.refresh]}</span>
      <RelativeTime value={dashboard.updated_at} className="hidden w-20 shrink-0 text-right sm:inline" />
      <Avatar name={dashboard.created_by_name} subject={dashboard.created_by} src={avatarOf(dashboard.created_by)} size={24} />
    </Link>
  );
}

const PAGE = 30;

export function DashboardsPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.dashboards"));
  const { me, myTeams } = useSession();
  const [tab, setTab] = useState<Tab>("todos");
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const list = useQuery({ queryKey: dashboardKeys.all, queryFn: ({ signal }) => dashboardsApi.list(signal), retry: false });
  const teams = new Set(myTeams.map((tItem) => String(tItem.id)));
  const all = list.data?.data ?? [];
  const shown = all.filter((d) => {
    const mine = d.created_by === me.subject;
    if (tab === "meus" && !mine) return false;
    if (tab === "time" && !(d.saved && d.team_id !== null && teams.has(String(d.team_id)))) return false;
    if (tab === "comigo" && (mine || !d.shares.some((s) => (s.kind === "pessoa" ? s.ref === me.subject : teams.has(s.ref))))) return false;
    if (tab === "temporarios" && d.saved) return false;
    const text = `${d.title} ${d.description ?? ""} ${d.team_name ?? ""}`.toLowerCase();
    return !q.trim() || text.includes(q.trim().toLowerCase());
  });
  const temporary = all.filter((d) => !d.saved).length;

  return (
    <>
      <PageHeader
        title={
          <>
            {t("nav.dashboards")}{" "}
            <InfoTip label={tr("About dashboards", "Sobre os dashboards")}>
              {tr("Request one in Chat and save it. We store the queries and layout, not the data: each view runs fresh with the viewer's access.", "Peça um no chat e salve. Guardamos as consultas e o layout, não os dados: cada abertura consulta de novo com o acesso de quem abre.")}
            </InfoTip>
          </>
        }
        actions={
          <LinkButton to="/chat" variant="primary" size="md" icon={<MessageSquarePlus className="size-4" aria-hidden="true" />}>
            {tr("Create in chat", "Criar no chat")}
          </LinkButton>
        }
      />
      <div className="mx-4 mt-4 flex flex-wrap items-center gap-3 md:mx-6">
        <div className="min-w-0 max-w-full">
          <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)}>
            <TabsList>
              <TabsTrigger value="todos">{t("common.all")}</TabsTrigger>
              <TabsTrigger value="meus">{tr("Mine", "Meus")}</TabsTrigger>
              <TabsTrigger value="time">{tr("My teams", "Dos meus times")}</TabsTrigger>
              <TabsTrigger value="comigo">{tr("Shared with me", "Compartilhados comigo")}</TabsTrigger>
              <TabsTrigger value="temporarios">
                {tr("Temporary", "Temporários")} {temporary ? <span className="font-mono text-xs text-subtle">{temporary}</span> : null}
              </TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
        <div className="relative ml-auto w-full sm:w-64">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" aria-hidden="true" />
          <Input aria-label={tr("Search dashboards", "Buscar dashboards")} value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Search dashboards…", "Buscar dashboards…")} className="pl-8" />
        </div>
      </div>
      <ListSurface>
        <div className="hidden h-9 items-center gap-3 border-b border-border-soft px-4 text-xs font-bold text-muted md:flex md:px-6">
          <span className="w-8 shrink-0" />
          <span className="flex-1">Dashboard</span>
          <span className="hidden w-60 shrink-0 xl:block">{tr("Sources", "Fontes")}</span>
          <span className="w-20 shrink-0">{tr("Team", "Time")}</span>
          <span className="w-40 shrink-0">{tr("Visible to", "Quem vê")}</span>
          <span className="hidden w-28 shrink-0 lg:block">{tr("Refresh", "Atualização")}</span>
          <span className="hidden w-20 shrink-0 text-right sm:block">{tr("Updated", "Mudou")}</span>
          <span className="w-6 shrink-0" />
        </div>
        {list.data === undefined ? (
          <div className="px-6 py-4">{list.error ? <ErrorBox error={list.error} onRetry={() => void list.refetch()} /> : <LoadingRows rows={4} />}</div>
        ) : shown.length ? (
          <>
            {shown.slice(0, limit).map((d) => (
              <Row key={d.id} dashboard={d} />
            ))}
            {shown.length > limit && (
              <div className="px-4 py-2 md:px-6">
                <Button size="sm" onClick={() => setLimit(limit + PAGE)}>
                  {t("common.show_more", { count: shown.length - limit })}
                </Button>
              </div>
            )}
          </>
        ) : (
          <EmptyState
            icon={<ChartColumnBig className="size-5" />}
            title={q ? tr("Nothing matches that search", "Nada com essa busca") : tr("No dashboards here", "Nenhum dashboard aqui")}
            message={
              tab === "temporarios"
                ? tr("Dashboards created in chat stay here for 7 days until you save them.", "Dashboards feitos no chat ficam aqui por 7 dias até você salvar.")
                : tr('Ask for one in chat: "failed logins by edge in the last 24 h".', "Peça um no chat: “logins falhos por edge nas últimas 24 h”.")
            }
          />
        )}
      </ListSurface>
    </>
  );
}
