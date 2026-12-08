import { useQuery } from "@tanstack/react-query";
import { ChevronDown, FileInput, FilePlus2, Layers, Search, Settings2, SquareKanban } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import type { Id } from "../../api/types";
import { type SlaClock, work } from "../../api/work";
import { ChipSelect } from "../../components/ChipSelect";
import { EmptyState } from "../../components/EmptyState";
import { PageHeader } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { Button, LinkButton } from "../../components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "../../components/ui/dropdown-menu";
import { Kbd } from "../../components/ui/field";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { sameId, useSession } from "../../context/session";
import { useShell } from "../../context/shell";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing } from "../../lib/errors";
import { shouldHandlePageShortcut } from "../../lib/keyboardShortcuts";
import { useTitle } from "../../lib/useTitle";
import { Automations } from "./Automations";
import { Backlog } from "./Backlog";
import { Board } from "./Board";
import { BoardConfigDialog } from "./BoardConfig";
import { rememberSpace } from "./create";
import { TypeIcon, usePeople } from "./fields";
import { Intake } from "./Intake";
import { ItemList } from "./ItemList";
import { type ClientFilter, defaultColumns, filterTree, type GroupBy, groupLabel, indexSchema, type QuickFilter, quickFiltersList, teamsField, useWorkSchema, workKeys } from "./model";
import { PipelineBoard } from "./PipelineBoard";
import { Reports } from "./Reports";
import { SpaceSettings } from "./SpaceSettings";
import { CompleteSprintDialog, SprintBanner } from "./sprints";
import { Templates } from "./Templates";

type Tab = "lista" | "quadro" | "backlog" | "esteira" | "relatorios" | "entrada" | "automacoes" | "modelos" | "configuracoes";
/** Tabs that list items (and show the filter row). */
const ITEM_TABS = new Set<Tab>(["lista", "quadro", "backlog"]);
/** Views on the left; what configures the space on the right. */
const TAB_IDS: { id: Tab; config?: boolean }[] = [
  { id: "lista" },
  { id: "quadro" },
  { id: "backlog" },
  { id: "esteira" },
  { id: "relatorios" },
  { id: "entrada", config: true },
  { id: "automacoes", config: true },
  { id: "modelos", config: true },
  { id: "configuracoes", config: true },
];
const BUILTIN_QUICK_NAMES = new Set(["Assigned to me", "Recent", "No team", "Atribuído para mim", "Recentes", "Sem time"]);
const list = (value: string | null) => (value ? value.split(",").filter(Boolean) : []);

function tabLabel(id: Tab, tr: (en: string, ptBr: string) => string): string {
  switch (id) {
    case "lista":
      return tr("List", "Lista");
    case "quadro":
      return tr("Board", "Quadro");
    case "backlog":
      return "Backlog";
    case "esteira":
      return tr("AI Pipeline", "Esteira IA");
    case "relatorios":
      return tr("Reports", "Relatórios");
    case "entrada":
      return tr("Intake", "Entrada");
    case "automacoes":
      return tr("Automations", "Automações");
    case "modelos":
      return tr("Templates", "Modelos");
    case "configuracoes":
      return tr("Settings", "Configurações");
  }
}

function WorkUnavailable() {
  const { tr } = useI18n();
  return (
    <EmptyState
      icon={<SquareKanban className="size-5" />}
      title={tr("Work unavailable", "Trabalho indisponível")}
      message={tr("This feature is not available in this environment yet.", "Este recurso ainda não está disponível neste ambiente.")}
    />
  );
}

/** /trabalho → the first team space I belong to. */
export function WorkHome() {
  const { t, tr } = useI18n();
  const { myTeams, teams } = useSession();
  const first = myTeams[0] ?? teams[0];
  if (!first) {
    return (
      <>
        <PageHeader title={t("nav.work")} />
        <EmptyState
          title={tr("You are not in a team yet", "Você ainda não está em um time")}
          message={tr("Ask to join a team in People & teams.", "Peça para entrar em um time em Pessoas e times.")}
          action={
            <LinkButton to="/produtos" variant="primary">
              {t("nav.people_teams")}
            </LinkButton>
          }
        />
      </>
    );
  }
  return <Navigate to={`/trabalho/${encodeURIComponent(String(first.id))}/quadro`} replace />;
}

export function WorkPage() {
  const { t, tr } = useI18n();
  const { team: teamParam = "", tab: tabParam } = useParams();
  const navigate = useNavigate();
  const { open } = useShell();
  const { teams, myTeams, teamById, avatarOf } = useSession();
  const team = teamById(teamParam);
  const teamId: Id = team?.id ?? teamParam;
  const tab: Tab = TAB_IDS.some((entry) => entry.id === tabParam) ? (tabParam as Tab) : "quadro";
  const [params, setParams] = useSearchParams();
  const [configuring, setConfiguring] = useState(false);
  const [configBoardId, setConfigBoardId] = useState<string | null>(null);
  const create = () => open("create", { teamId: team?.id ?? teamParam });
  const [completing, setCompleting] = useState(false);
  useTitle(`${team?.name ?? t("nav.work")} · ${tabLabel(tab, tr)}`);

  const filter: ClientFilter = {
    quick: list(params.get("rapido")) as QuickFilter[],
    people: list(params.get("pessoas")),
    types: list(params.get("tipo")),
    epicKey: params.get("epico"),
    q: params.get("q") ?? "",
  };
  const groupBy = (params.get("agrupar") as GroupBy | null) ?? "none";
  const set = (name: string, value: string | null) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (!value) next.delete(name);
        else next.set(name, value);
        return next;
      },
      { replace: name === "q" },
    );
  const toggleIn = (name: string, values: string[], value: string) => set(name, (values.includes(value) ? values.filter((v) => v !== value) : [...values, value]).join(","));

  const schema = useWorkSchema(teamId);
  const index = useMemo(() => (schema.data ? indexSchema(schema.data) : null), [schema.data]);
  const views = useQuery({ queryKey: workKeys.views(teamId), queryFn: ({ signal }) => work.views(teamId, signal), enabled: Boolean(index), retry: false });
  const boards = (views.data ?? []).filter((v) => v.layout === "board" && v.board);
  const board = boards.find((b) => String(b.id) === params.get("quadro")) ?? boards[0];
  const configBoard = configBoardId ? (boards.find((b) => String(b.id) === configBoardId) ?? board) : board;
  const boardQuick = (board?.board?.quick_filters ?? []).filter((q) => !BUILTIN_QUICK_NAMES.has(q.name));
  const activeBoardQuick = list(params.get("qf")).filter((id) => boardQuick.some((q) => q.id === id));
  const teamsDef = index ? teamsField(index.schema.fields ?? []) : undefined;
  const tree = filterTree(
    teamId,
    filter,
    teamsDef,
    boardQuick.filter((q) => activeBoardQuick.includes(q.id)).map((q) => q.filter),
  );
  const body = { filter: tree, sort: [{ field: "rank", dir: "asc" as const }], limit: 200 };
  const items = useQuery({
    queryKey: workKeys.items(body),
    queryFn: ({ signal }) => work.search(body, signal),
    enabled: Boolean(index),
    retry: false,
    refetchInterval: 30_000,
  });
  const epicBody = { filter: { op: "and" as const, rules: [{ field: "team_id", operator: "eq", value: Number(teamId) || teamId }, { field: "type", operator: "eq", value: "epic" }] }, limit: 200 };
  const epicItems = useQuery({ queryKey: workKeys.items(epicBody), queryFn: ({ signal }) => work.search(epicBody, signal), enabled: Boolean(index), retry: false, staleTime: 60_000 });
  const people = usePeople(teamId);
  const sprints = useQuery({ queryKey: ["work", "sprints", String(teamId)], queryFn: ({ signal }) => work.sprints(teamId, signal), enabled: Boolean(index), retry: false });
  const intakeCount = useQuery({ queryKey: ["work", "intake", String(teamId)], queryFn: ({ signal }) => work.intake(teamId, "pending", signal), enabled: Boolean(index), retry: false, refetchInterval: 60_000 });
  const backlog = useQuery({ queryKey: ["work", "backlog", String(teamId)], queryFn: ({ signal }) => work.backlog(teamId, signal), enabled: Boolean(index) && (tab === "backlog" || tab === "quadro"), retry: false });
  const activeSprint = (sprints.data ?? []).find((sp) => sp.state === "active") ?? backlog.data?.sprints.find((sp) => sp.state === "active");
  const sprintKeys = new Set((backlog.data?.sprints.find((sp) => sp.state === "active")?.items ?? []).map((i) => i.key));
  const inActive = (key: string) => sprintKeys.has(key);
  const allItems = params.get("sprint") === "todos";
  // SLA clocks come per team (the search summary has none): attach them to cards and rows.
  const slaRows = useQuery({ queryKey: ["work", "sla", String(teamId)], queryFn: ({ signal }) => work.sla(teamId, signal), enabled: Boolean(index), retry: false, refetchInterval: 60_000 });
  const visible = useMemo(() => {
    const list = items.data?.data ?? [];
    if (!slaRows.data?.length) return list;
    const clocks = new Map<string, SlaClock[]>();
    for (const r of slaRows.data) clocks.set(r.key, [...(clocks.get(r.key) ?? []), { metric: r.metric, state: r.state, due_at: r.due_at, remaining_minutes: r.remaining_minutes, goal_minutes: r.goal_minutes }]);
    return list.map((i) => (clocks.has(i.key) ? { ...i, sla: i.sla ?? clocks.get(i.key) } : i));
  }, [items.data, slaRows.data]);
  const filtersActive = Boolean(filter.q || filter.quick.length || filter.people.length || filter.types.length || filter.epicKey || activeBoardQuick.length);
  const epics = (epicItems.data?.data ?? []).map((e) => ({ value: e.key, label: e.title, hint: e.key }));

  // Remember the space: /esteira, "Criar item" and /trabalho start here next time.
  useEffect(() => {
    if (team) rememberSpace(team.id);
  }, [team]);

  // v toggles Lista ↔ Quadro.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "v" || !shouldHandlePageShortcut(event) || (tab !== "lista" && tab !== "quadro")) return;
      event.preventDefault();
      navigate({ pathname: `/trabalho/${encodeURIComponent(teamParam)}/${tab === "lista" ? "quadro" : "lista"}`, search: params.toString() });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [tab, teamParam, params, navigate]);

  if (!teamParam) return <Navigate to="/trabalho" replace />;

  const spaces = myTeams.length ? myTeams : teams;
  const countItems = (n: number) => (n === 1 ? tr("1 item", "1 item") : tr(`${n} items`, `${n} itens`));
  const header = (
    <PageHeader
      title={
        <DropdownMenu>
          <DropdownMenuTrigger className="inline-flex items-center gap-1.5 rounded px-1 hover:bg-hover" aria-label={tr("Switch space", "Trocar de espaço")}>
            <span className="text-muted">{t("nav.work")} ·</span> {team?.name ?? tr(`Team ${teamParam}`, `Time ${teamParam}`)}
            <ChevronDown className="size-4 text-subtle" aria-hidden="true" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-60">
            <DropdownMenuLabel>{tr("Team spaces", "Espaços dos times")}</DropdownMenuLabel>
            {spaces.map((space) => (
              <DropdownMenuItem key={String(space.id)} onSelect={() => navigate(`/trabalho/${encodeURIComponent(String(space.id))}/${tab}`)}>
                <span className={cn("flex-1", sameId(space.id, teamId) && "font-extrabold")}>{space.name}</span>
                {space.product?.key && <span className="font-mono text-xs text-subtle">{space.product.key}</span>}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      }
      actions={
        <>
          <LinkButton to="/pedidos" className="hidden sm:inline-flex">
            <FileInput className="size-4" aria-hidden="true" /> {t("palette.action.request_team")}
          </LinkButton>
          <Button variant="primary" onClick={create} icon={<FilePlus2 className="size-4" aria-hidden="true" />}>
            {t("nav.create_item")}
          </Button>
        </>
      }
    />
  );

  if (!index) {
    return (
      <>
        {header}
        {isMissing(schema.error) ? <WorkUnavailable /> : <div className="px-6 py-4">{schema.error ? <ErrorBox error={schema.error} onRetry={() => void schema.refetch()} /> : <LoadingRows />}</div>}
      </>
    );
  }

  const types = index.schema.types ?? [];
  const quickFilters = quickFiltersList();
  const shownPeople = people.slice(0, 7);
  const morePeople = people.slice(7);
  const avatarToggle = (p: { subject: string; name: string; avatar: string | null }) => {
    const on = filter.people.includes(p.subject);
    return (
      <button
        key={p.subject}
        type="button"
        aria-pressed={on}
        title={p.name}
        onClick={() => toggleIn("pessoas", filter.people, p.subject)}
        className={cn("-ml-1.5 rounded-full ring-2 first:ml-0 hover:z-10 hover:-translate-y-0.5", on ? "z-10 ring-primary" : "ring-bg")}
      >
        <Avatar name={p.name} subject={p.subject} src={p.avatar ?? avatarOf(p.subject)} size={32} decorative />
        <span className="sr-only">{on ? tr(`Remove filter for ${p.name}`, `Remover filtro de ${p.name}`) : tr(`Filter by ${p.name}`, `Filtrar por ${p.name}`)}</span>
      </button>
    );
  };

  return (
    <>
      {header}
      <nav aria-label={tr("Space views", "Visões do espaço")} className="flex items-end gap-1 overflow-x-auto overflow-y-hidden border-b border-border-soft bg-surface px-4 md:px-6">
        {TAB_IDS.map((entry, i) => (
          <Link
            key={entry.id}
            to={{ pathname: `/trabalho/${encodeURIComponent(String(teamId))}/${entry.id}`, search: ITEM_TABS.has(entry.id) ? params.toString() : "" }}
            aria-current={entry.id === tab ? "page" : undefined}
            className={cn(
              "shrink-0 border-b-2 px-3 py-2.5 text-[13px] font-semibold whitespace-nowrap",
              entry.id === tab ? "border-primary text-fg" : "border-transparent text-muted hover:text-fg",
              entry.config && !TAB_IDS[i - 1]?.config && "ml-auto",
            )}
          >
            {entry.id === "configuracoes" && <Settings2 className="mr-1 inline size-3.5 align-[-2px]" aria-hidden="true" />}
            {tabLabel(entry.id, tr)}
            {entry.id === "entrada" && (intakeCount.data?.length ?? 0) > 0 && <span className="ml-1.5 rounded-full bg-yellow-soft px-1.5 text-xs font-bold text-yellow-fg tabular-nums">{intakeCount.data?.length}</span>}
          </Link>
        ))}
      </nav>
      {tab === "quadro" && activeSprint && (
        <SprintBanner sprint={activeSprint} items={visible.filter((i) => inActive(i.key))} showAll={allItems} onToggleAll={() => set("sprint", allItems ? null : "todos")} onComplete={() => setCompleting(true)} />
      )}
      {ITEM_TABS.has(tab) && (
      <div className="flex flex-wrap items-center gap-2 border-b border-border-soft bg-surface px-4 py-2 md:px-6">
        <label className="relative flex items-center">
          <Search className="pointer-events-none absolute left-2 size-3.5 text-subtle" aria-hidden="true" />
          <span className="sr-only">{tr("Search items", "Buscar itens")}</span>
          <input
            data-page-search-target="true"
            value={filter.q}
            onChange={(e) => set("q", e.target.value)}
            placeholder={tab === "quadro" ? tr("Search board…", "Buscar no quadro…") : tr("Search items…", "Buscar itens…")}
            className="h-8 w-52 rounded-md border border-border-soft bg-surface-2 pr-7 pl-7 text-[13px] outline-none focus:border-primary"
          />
          <span className="pointer-events-none absolute right-1.5">
            <Kbd>/</Kbd>
          </span>
        </label>
        <fieldset className="flex items-center pl-1.5">
          <legend className="sr-only">{tr("Filter by assignee", "Filtrar por responsável")}</legend>
          {shownPeople.map(avatarToggle)}
          {morePeople.length > 0 && (
            <Popover>
              <PopoverTrigger className="-ml-1.5 flex size-8 items-center justify-center rounded-full bg-gray-soft text-xs font-bold text-muted ring-2 ring-bg">+{morePeople.length}</PopoverTrigger>
              <PopoverContent className="flex w-auto max-w-72 flex-wrap gap-2 p-2 pl-3.5">{morePeople.map(avatarToggle)}</PopoverContent>
            </Popover>
          )}
        </fieldset>
        <span className="mx-1 h-5 w-px bg-border-soft" aria-hidden="true" />
        {quickFilters.map((q) => {
          const on = filter.quick.includes(q.id);
          return (
            <button
              key={q.id}
              type="button"
              aria-pressed={on}
              onClick={() => toggleIn("rapido", filter.quick, q.id)}
              className={cn("inline-flex h-7 items-center rounded-md border px-2 text-[13px] font-semibold", on ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted hover:bg-hover")}
            >
              {q.label}
            </button>
          );
        })}
        <span className="mx-1 h-5 w-px bg-border-soft" aria-hidden="true" />
        <ChipSelect
          label={tr("Type", "Tipo")}
          removable
          value={filter.types[0] ?? null}
          options={types.filter((itemType) => !itemType.archived).map((itemType) => ({ value: itemType.key, label: itemType.name, icon: <TypeIcon type={itemType} /> }))}
          onChange={(v) => set("tipo", v)}
        />
        <ChipSelect label={tr("Epic", "Épico")} removable value={filter.epicKey} options={epics} onChange={(v) => set("epico", v)} />
        {tab !== "backlog" && (
          <ChipSelect
            label={tab === "quadro" ? tr("Swimlanes", "Raias") : tr("Group", "Agrupar")}
            icon={<Layers className="size-3.5" aria-hidden="true" />}
            value={groupBy === "none" ? null : groupBy}
            placeholder={t("common.none")}
            options={(["epic", "assignee", "priority", ...(tab === "lista" ? (["status"] as const) : [])] as GroupBy[]).map((g) => ({ value: g, label: groupLabel(g) }))}
            onChange={(v) => set("agrupar", v)}
          />
        )}
        {boardQuick.map((q) => {
          const on = activeBoardQuick.includes(q.id);
          return (
            <button
              key={q.id}
              type="button"
              aria-pressed={on}
              onClick={() => toggleIn("qf", activeBoardQuick, q.id)}
              className={cn("inline-flex h-7 items-center rounded-md border px-2 text-[13px] font-semibold", on ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted hover:bg-hover")}
            >
              {q.name}
            </button>
          );
        })}
        {tab === "quadro" && boards.length > 1 && (
          <ChipSelect label={tr("Board", "Quadro")} value={board ? String(board.id) : null} options={boards.map((b) => ({ value: String(b.id), label: b.name }))} onChange={(v) => set("quadro", v)} />
        )}
        {tab === "quadro" && (
          <Button size="sm" variant="ghost" onClick={() => { setConfigBoardId(null); setConfiguring(true); }} icon={<Settings2 className="size-3.5" aria-hidden="true" />}>
            {board ? tr("Configure board", "Configurar quadro") : tr("Save team board", "Salvar quadro do time")}
          </Button>
        )}
        <span className="ml-auto text-xs text-muted tabular-nums">
          {items.data === undefined
            ? "—"
            : items.data.data && visible.length !== items.data.data.length
              ? tr(`${visible.length} of ${countItems(items.data.data.length)}`, `${visible.length} de ${countItems(items.data.data.length)}`)
              : countItems(visible.length)}
        </span>
      </div>
      )}

      {tab === "esteira" ? (
        <PipelineBoard teamId={teamId} index={index} />
      ) : tab === "configuracoes" ? (
        <SpaceSettings
          teamId={teamId}
          index={index}
          boards={boards}
          onConfigureBoard={(b) => {
            setConfigBoardId(b ? String(b.id) : null);
            setConfiguring(true);
          }}
        />
      ) : tab === "relatorios" ? (
        <Reports teamId={teamId} sprints={sprints.data ?? []} index={index} />
      ) : tab === "entrada" ? (
        <Intake teamId={teamId} index={index} />
      ) : tab === "automacoes" ? (
        <Automations teamId={teamId} index={index} />
      ) : tab === "modelos" ? (
        <Templates teamId={teamId} index={index} />
      ) : items.data === undefined ? (
        <div className="px-6 py-4">{isMissing(items.error) ? <WorkUnavailable /> : items.error ? <ErrorBox error={items.error} onRetry={() => void items.refetch()} /> : <LoadingRows />}</div>
      ) : !items.data.data.length && !filter.q && !filter.quick.length && !filter.people.length && !filter.types.length && !filter.epicKey ? (
        <EmptyState
          icon={<SquareKanban className="size-5" />}
          title={tr(`Nothing in ${team?.name ?? "this team"}'s space yet`, `Nada no espaço de ${team?.name ?? "time"} ainda`)}
          message={tr("Create the team's first item.", "Crie o primeiro item do time.")}
          action={
            <Button variant="primary" onClick={create}>
              {t("nav.create_item")}
            </Button>
          }
        />
      ) : tab === "quadro" ? (
        <Board items={visible.filter((i) => (index.type(i.type)?.level ?? 0) <= 0 && (!activeSprint || allItems || !backlog.data || inActive(i.key)))} columns={board?.board?.columns?.length ? board.board.columns : defaultColumns(index)} index={index} lanesBy={groupBy} boardId={board?.id} />
      ) : tab === "lista" ? (
        <ItemList items={visible} index={index} teamId={teamId} groupBy={groupBy} />
      ) : (
        backlog.data ? (
          <Backlog data={backlog.data} keep={filtersActive ? new Set(visible.map((i) => i.key)) : null} index={index} teamId={teamId} sprintsAvailable />
        ) : isMissing(backlog.error) ? (
          <Backlog data={{ sprints: [], backlog: { items: visible, points: 0 } }} keep={null} index={index} teamId={teamId} sprintsAvailable={false} />
        ) : (
          <div className="px-6 py-4">{backlog.error ? <ErrorBox error={backlog.error} onRetry={() => void backlog.refetch()} /> : <LoadingRows />}</div>
        )
      )}
      {completing && activeSprint && (
        <CompleteSprintDialog
          sprint={activeSprint}
          items={backlog.data?.sprints.find((sp) => String(sp.id) === String(activeSprint.id))?.items ?? visible.filter((i) => inActive(i.key))}
          next={(sprints.data ?? []).filter((sp) => sp.state === "planning")}
          index={index}
          onClose={() => setCompleting(false)}
        />
      )}
      {configuring && (
        <BoardConfigDialog
          teamId={teamId}
          index={index}
          view={configBoard}
          initial={configBoard?.board ?? { columns: defaultColumns(index), swimlane: { by: "none" }, quick_filters: [] }}
          onClose={() => setConfiguring(false)}
          onSaved={(saved) => set("quadro", String(saved.id))}
        />
      )}
    </>
  );
}
