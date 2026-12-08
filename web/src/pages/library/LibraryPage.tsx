import { RelativeTime } from "../../components/RelativeTime";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ChevronDown, FileUp, Library, Plus, Search, Users, WandSparkles } from "lucide-react";
import { type DragEvent, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { type KnowledgeReview, type KnowledgeScope, knowledge, type ResourceKind, type ResourceStatus } from "../../api/knowledge";
import { ChipSelect } from "../../components/ChipSelect";
import { EmptyState } from "../../components/EmptyState";
import { PageHeader } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button, buttonClass, LinkButton } from "../../components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "../../components/ui/dropdown-menu";
import { Kbd } from "../../components/ui/field";
import { Tabs, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing } from "../../lib/errors";
import { useTitle } from "../../lib/useTitle";
import { ResourceDialog, ReviewDrawer } from "./dialogs";
import { Highlight, KindIcon, kindLabel, knowledgeKeys, LibraryUnavailable, plainSnippet, ScopeBadge, STATUS, SourceLabel, StatusBadge, scopeLabel, statusLabel, usePendingReviews } from "./shared";

type Tab = "documentos" | "skills" | "instrucoes" | "revisoes";
const TAB_KIND: Record<Exclude<Tab, "revisoes">, ResourceKind> = { documentos: "document", skills: "skill", instrucoes: "instruction" };

/* ---------- Lists ---------- */

function ResourceList({ kind, scope, teamId, status, q, onDropFile }: { kind: ResourceKind; scope: KnowledgeScope | null; teamId: string | null; status: ResourceStatus | null; q: string; onDropFile: (file: File) => void }) {
  const { t, tr } = useI18n();
  const { nameOf, avatarOf } = useSession();
  const filters = { kind, scope: scope ?? undefined, team_id: scope === "team" && teamId ? teamId : undefined, status: status ?? undefined, q: q || undefined };
  // A page at a time (50 by default): a library with thousands of documents never loads whole.
  const resources = useInfiniteQuery({
    queryKey: [...knowledgeKeys.resources(filters), "pages"],
    queryFn: ({ signal, pageParam }) => knowledge.resourcesPage({ ...filters, offset: pageParam }, signal),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
    retry: false,
  });
  const list = resources.data?.pages.flatMap((page) => page.data);
  const total = resources.data?.pages[0]?.total ?? 0;
  const [over, setOver] = useState(false);
  const droppable = kind === "document";
  const dropProps = droppable
    ? {
        onDragOver: (event: DragEvent) => {
          event.preventDefault();
          setOver(true);
        },
        onDragLeave: () => setOver(false),
        onDrop: (event: DragEvent) => {
          event.preventDefault();
          setOver(false);
          const file = event.dataTransfer.files[0];
          if (file) onDropFile(file);
        },
      }
    : {};

  if (list === undefined) {
    if (isMissing(resources.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{resources.error ? <ErrorBox error={resources.error} onRetry={() => void resources.refetch()} /> : <LoadingRows />}</div>;
  }
  const filtered = Boolean(scope || status || q);
  return (
    <div className={cn("relative mx-4 my-4 min-h-64 overflow-hidden rounded-card bg-surface shadow-card md:mx-6", over && "ring-2 ring-primary ring-inset")} {...dropProps}>
      {over && (
        <div className="pointer-events-none absolute inset-0 z-10 grid place-items-center bg-primary-soft/80 text-base font-extrabold text-primary-fg">
          {tr("Drop to upload document", "Solte para enviar o documento")}
        </div>
      )}
      {list.length === 0 ? (
        <EmptyState
          icon={<KindIcon kind={kind} className="size-5 text-primary-fg" />}
          title={filtered ? tr("Nothing matches these filters", "Nada com esses filtros") : tr(`No ${kindLabel(kind).toLowerCase()} yet`, `Nenhum ${kindLabel(kind).toLowerCase()} ainda`)}
          message={
            filtered
              ? tr("Clear a filter to see more.", "Remova algum filtro para ver mais.")
              : kind === "document"
                ? tr('Drop a runbook, policy, or OpenAPI file here, or use "Add".', 'Arraste um runbook, política ou OpenAPI para cá, ou use “Adicionar”.')
                : kind === "skill"
                  ? tr('Create one in "Add" or keep it in .agents/skills/ in your repository.', 'Crie uma em “Adicionar” ou mantenha em .agents/skills/ no repositório.')
                  : tr('Create one in "Add" or keep it in .github/instructions/ in your repository.', 'Crie uma em “Adicionar” ou mantenha em .github/instructions/ no repositório.')
          }
        />
      ) : (
        list.map((resource) => {
          const owner = resource.owner_person?.display_name ?? (resource.source === "github" && resource.owner === "github" ? tr("GitHub sync", "Sincronização do GitHub") : nameOf(resource.owner));
          return (
            <Link key={String(resource.id)} to={`/biblioteca/${encodeURIComponent(String(resource.id))}`} className="flex h-11 items-center gap-3 border-b border-border-soft/70 px-4 hover:bg-hover md:px-6">
              <KindIcon kind={resource.kind} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] font-bold">{resource.title}</span>
                {resource.description && <span className="block truncate text-xs text-muted">{resource.description}</span>}
              </span>
              {resource.status !== "active" && <StatusBadge status={resource.status} />}
              <ScopeBadge scope={resource.scope} teamId={resource.team_id} />
              <span className="hidden w-56 lg:flex">
                <SourceLabel resource={resource} compact />
              </span>
              <span className="w-10 text-right font-mono text-xs text-muted">v{resource.current_version}</span>
              <RelativeTime value={resource.updated_at} className="hidden text-right sm:inline" />
              <Avatar name={owner} subject={resource.owner} src={resource.owner_person?.avatar_url ?? avatarOf(resource.owner)} size={24} />
            </Link>
          );
        })
      )}
      {resources.hasNextPage && (
        <div className="px-4 py-2 md:px-6">
          <Button size="sm" busy={resources.isFetchingNextPage} onClick={() => void resources.fetchNextPage()}>
            {t("common.show_more", { count: total - list.length })}
          </Button>
        </div>
      )}
    </div>
  );
}

function SearchResults({ q, kind, scope }: { q: string; kind: ResourceKind | undefined; scope: KnowledgeScope | null }) {
  const { tr } = useI18n();
  const params = { q, kind, scope: scope ?? undefined, limit: 20 };
  const hits = useQuery({ queryKey: knowledgeKeys.search(params), queryFn: ({ signal }) => knowledge.search(params, signal), enabled: q.trim().length > 1, retry: false });
  if (q.trim().length < 2) return <EmptyState icon={<Search className="size-5" />} message={tr("Type at least two characters to search content.", "Digite ao menos duas letras para buscar no conteúdo.")} />;
  if (hits.data === undefined) {
    if (isMissing(hits.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{hits.error ? <ErrorBox error={hits.error} /> : <LoadingRows rows={4} />}</div>;
  }
  if (!hits.data.length) return <EmptyState icon={<Search className="size-5" />} title={tr("No matching sections", "Nenhuma seção encontrada")} message={tr("Try different words or broaden the scope.", "Tente outras palavras ou amplie o escopo.")} />;
  return (
    <ul className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6" aria-label={tr("Search results", "Resultados da busca")}>
      {hits.data.map((hit) => (
        <li key={`${String(hit.resource_id)}-${hit.version}-${hit.anchor}`} className="border-b border-border-soft/70 px-4 py-3 md:px-6">
          <div className="flex items-center gap-2.5">
            <KindIcon kind={hit.kind} />
            <span className="min-w-0 truncate text-[13px] font-bold">{hit.title}</span>
            <ScopeBadge scope={hit.scope} />
            <span className="font-mono text-xs text-muted">v{hit.version}</span>
            <Link to={`/biblioteca/${encodeURIComponent(String(hit.resource_id))}?versao=${hit.version}#k-${hit.anchor}`} className="ml-auto shrink-0 text-xs font-bold text-primary-fg hover:underline">
              {tr("Open section", "Abrir seção")}
            </Link>
          </div>
          <p className="mt-1 truncate text-xs text-muted">{hit.section_path}</p>
          <p className="mt-1 line-clamp-3 text-[13px]">
            <Highlight text={plainSnippet(hit.snippet)} query={q} />
          </p>
        </li>
      ))}
    </ul>
  );
}

function ReviewList({ onOpen }: { onOpen: (review: KnowledgeReview) => void }) {
  const { tr } = useI18n();
  const { me, nameOf, avatarOf, teamById } = useSession();
  const pending = usePendingReviews();
  // Memory proposals are decided on the Memory screen.
  const reviews = { ...pending, data: pending.data?.filter((r) => r.kind !== "memory") };
  // Reviews carry the title only; the kind comes from the library list.
  const all = useQuery({ queryKey: knowledgeKeys.resources({}), queryFn: ({ signal }) => knowledge.resources({ limit: 200 }, signal), retry: false, staleTime: 30_000 });
  const kinds = new Map((all.data ?? []).map((r) => [String(r.id), r.kind]));
  if (reviews.data === undefined) {
    if (isMissing(reviews.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{reviews.error ? <ErrorBox error={reviews.error} /> : <LoadingRows rows={4} />}</div>;
  }
  if (!reviews.data.length)
    return <EmptyState icon={<Library className="size-5" />} title={tr("Nothing to review", "Nada para revisar")} message={tr("Team and organization review requests appear here.", "Pedidos de revisão do time e da organização aparecem aqui.")} />;
  return (
    <div className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
      {reviews.data.map((review) => {
        const requester = review.requested_by_person?.display_name ?? nameOf(review.requested_by);
        const kind = review.resource?.kind ?? review.resource_kind ?? kinds.get(String(review.resource_id)) ?? "document";
        return (
          <button key={String(review.id)} type="button" onClick={() => onOpen(review)} className="flex h-11 w-full items-center gap-3 border-b border-border-soft/70 px-4 text-left hover:bg-hover md:px-6">
            <KindIcon kind={kind} />
            <span className="min-w-0 flex-1 truncate text-[13px] font-bold">{review.resource?.title ?? review.title ?? review.resource_title ?? tr(`Resource ${review.resource_id}`, `Recurso ${review.resource_id}`)}</span>
            <span className="text-xs text-muted">
              {review.from_scope && review.from_scope !== review.to_scope ? `${scopeLabel(review.from_scope)} → ` : ""}
              {review.to_scope === "team" ? (teamById(review.team_id)?.name ?? scopeLabel("team")) : scopeLabel(review.to_scope)}
            </span>
            <span className="font-mono text-xs text-muted">v{review.version}</span>
            {review.requested_by === me.subject ? <Badge tone="outline">{tr("your request", "seu pedido")}</Badge> : <Badge tone="yellow">{tr("awaiting you", "aguarda você")}</Badge>}
            <Avatar name={requester} subject={review.requested_by} src={review.requested_by_person?.avatar_url ?? avatarOf(review.requested_by)} size={24} />
            <RelativeTime value={review.created_at} className="hidden text-right sm:inline" />
          </button>
        );
      })}
    </div>
  );
}

/* ---------- Page ---------- */

export function LibraryPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.library"));
  const { myTeams, me } = useSession();
  const [params, setParams] = useSearchParams();
  const tab = (params.get("aba") as Tab) || "documentos";
  const scope = params.get("escopo") as KnowledgeScope | null;
  const teamId = params.get("time");
  const status = params.get("status") as ResourceStatus | null;
  const q = params.get("q") ?? "";
  const content = params.get("em") === "conteudo";
  const [dialog, setDialog] = useState<{ kind: ResourceKind; file?: File } | null>(null);
  const [review, setReview] = useState<KnowledgeReview | null>(null);
  const reviews = usePendingReviews();
  const waiting = reviews.data?.filter((r) => r.status === "pending" && r.kind !== "memory" && r.requested_by !== me.subject && r.can_decide !== false).length ?? 0;

  // Ctrl+K actions open the creation dialog through ?novo=documento|skill|instrucao.
  const novo = params.get("novo");
  useEffect(() => {
    if (!novo) return;
    const kind = ({ documento: "document", skill: "skill", instrucao: "instruction" } as const)[novo];
    if (kind) setDialog({ kind });
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete("novo");
        return next;
      },
      { replace: true },
    );
  }, [novo, setParams]);

  const set = (name: string, value: string | null) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value === null || value === "") next.delete(name);
        else next.set(name, value);
        return next;
      },
      { replace: name === "q" },
    );
  const scopeChip = (value: KnowledgeScope, label: string) => (
    <button
      type="button"
      aria-pressed={scope === value}
      onClick={() => {
        set("escopo", scope === value ? null : value);
        if (value !== "team") set("time", null);
      }}
      className={cn("inline-flex h-7 items-center rounded-md border px-2 text-[13px] font-semibold", scope === value ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted hover:bg-hover")}
    >
      {label}
    </button>
  );

  return (
    <>
      <PageHeader
        title={t("nav.library")}
        actions={
          <DropdownMenu>
            <DropdownMenuTrigger className={buttonClass("primary")}>
              <Plus className="size-4" aria-hidden="true" /> {t("common.add")} <ChevronDown className="size-3.5" aria-hidden="true" />
            </DropdownMenuTrigger>
            <DropdownMenuContent className="w-56">
              <DropdownMenuItem onSelect={() => setDialog({ kind: "document" })}>
                <FileUp className="size-4" aria-hidden="true" /> {tr("Upload document", "Enviar documento")}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setDialog({ kind: "skill" })}>
                <KindIcon kind="skill" /> {t("skills.new")}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setDialog({ kind: "instruction" })}>
                <KindIcon kind="instruction" /> {t("palette.action.new_instruction")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        }
      />
      <div className="border-b border-border-soft px-4 md:px-6">
        <Tabs value={tab} onValueChange={(value) => set("aba", value === "documentos" ? null : value)}>
          <TabsList className="border-b-0">
            <TabsTrigger value="documentos">{tr("Documents", "Documentos")}</TabsTrigger>
            <TabsTrigger value="skills">Skills</TabsTrigger>
            <TabsTrigger value="instrucoes">{tr("Instructions", "Instruções")}</TabsTrigger>
            <TabsTrigger value="revisoes">{tr("Reviews", "Revisões")} {waiting > 0 && <Badge tone="yellow">{waiting}</Badge>}</TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      {tab !== "revisoes" && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-border-soft px-4 py-2 md:px-6">
          <label className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2 size-3.5 text-subtle" aria-hidden="true" />
            <span className="sr-only">{content ? tr("Search content", "Buscar no conteúdo") : tr("Search by title or description", "Buscar por título ou descrição")}</span>
            <input
              data-page-search-target="true"
              value={q}
              onChange={(e) => set("q", e.target.value)}
              placeholder={content ? tr("Search content…", "Buscar no conteúdo…") : tr("Search by title…", "Buscar por título…")}
              className="h-7 w-60 rounded-md border border-border-soft bg-surface-2 pr-7 pl-7 text-[13px] outline-none focus:border-primary"
            />
            <span className="pointer-events-none absolute right-1.5">
              <Kbd>/</Kbd>
            </span>
          </label>
          <fieldset className="flex rounded-md border border-border-soft bg-surface p-0.5 text-xs font-semibold">
            <legend className="sr-only">{tr("Search in", "Buscar em")}</legend>
            <button type="button" aria-pressed={!content} onClick={() => set("em", null)} className={cn("h-6 rounded px-2 text-muted", !content && "bg-hover text-fg")}>
              {tr("Titles", "Títulos")}
            </button>
            <button type="button" aria-pressed={content} onClick={() => set("em", "conteudo")} className={cn("h-6 rounded px-2 text-muted", content && "bg-hover text-fg")}>
              {tr("Content", "Conteúdo")}
            </button>
          </fieldset>
          <span className="mx-1 h-5 w-px bg-border-soft" aria-hidden="true" />
          {scopeChip("personal", t("scope.personal"))}
          {scopeChip("team", t("scope.team"))}
          {scope === "team" && myTeams.length > 1 && (
            <ChipSelect label={t("scope.team_single")} icon={<Users className="size-3.5" aria-hidden="true" />} removable value={teamId} placeholder={tr("All mine", "Todos os meus")} options={myTeams.map((team) => ({ value: String(team.id), label: team.name }))} onChange={(v) => set("time", v)} />
          )}
          {scopeChip("organization", t("scope.organization"))}
          {!content && (
            <ChipSelect
              label="Status"
              removable
              value={status}
              options={(Object.keys(STATUS) as ResourceStatus[]).map((s) => ({ value: s, label: statusLabel(s) }))}
              onChange={(v) => set("status", v)}
            />
          )}
          {tab === "skills" && (
            <LinkButton
              to="/skills?aba=catalogo"
              size="sm"
              className="ml-auto"
              icon={<WandSparkles className="size-3.5" aria-hidden="true" />}
            >
              {t("library.skills_shortcut")}
            </LinkButton>
          )}
        </div>
      )}
      {tab === "revisoes" ? (
        <ReviewList onOpen={setReview} />
      ) : content ? (
        <SearchResults q={q} kind={TAB_KIND[tab]} scope={scope} />
      ) : (
        <ResourceList kind={TAB_KIND[tab]} scope={scope} teamId={teamId} status={status} q={q} onDropFile={(file) => setDialog({ kind: "document", file })} />
      )}
      {dialog && <ResourceDialog kind={dialog.kind} initialFile={dialog.file} onClose={() => setDialog(null)} />}
      {review && <ReviewDrawer review={review} onClose={() => setReview(null)} />}
    </>
  );
}
