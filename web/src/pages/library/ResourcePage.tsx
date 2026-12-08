import { RelativeTime } from "../../components/RelativeTime";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Archive, ArrowUpRight, ChevronRight, ExternalLink, FilePlus2, GitFork, ListTree, Lock } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { currentVersion, type Ingestion, type KnowledgeReview, knowledge, type OutlineItem, parseSourceRef, type ResourceDetail, type ResourceVersion } from "../../api/knowledge";
import { EmptyState } from "../../components/EmptyState";
import { Markdown } from "../../components/Markdown";
import { PageHeader } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { PropertyRow, PropertySection } from "../../components/PropertyRow";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RunningDots } from "../../components/RunningDots";
import { Badge } from "../../components/ui/badge";
import { Button, buttonClass } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Select } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { tr, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { ApiError, describeCode } from "../../lib/errors";
import { queryClient } from "../../lib/queries";
import { useTitle } from "../../lib/useTitle";
import { NewVersionDialog, PromoteDialog, ReviewDrawer } from "./dialogs";
import { KindIcon, kindLabel, knowledgeKeys, ScopeBadge, SourceLabel, StatusBadge, scopeLabel } from "./shared";

const LIVE: Ingestion["status"][] = ["queued", "processing"];
const reviewStatusMeta = (status: KnowledgeReview["status"]) => {
  switch (status) {
    case "approved":
      return { label: tr("approved", "aprovada"), tone: "green" as const };
    case "rejected":
      return { label: tr("rejected", "recusada"), tone: "critical" as const };
    default:
      return { label: tr("pending", "pendente"), tone: "yellow" as const };
  }
};

/** Same rule as the backend (knowledge/domain/sections.py): accents dropped, non-alphanumerics → "-". */
function slug(text: string): string {
  const plain = Array.from(text.toLowerCase().normalize("NFKD"))
    .filter((c) => c.charCodeAt(0) < 128)
    .join("");
  return plain.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "secao";
}

/** Gives each rendered heading the id `k-<anchor>`, numbering repeats like the backend does. */
function anchorHeadings(root: HTMLElement, title: string): OutlineItem[] {
  const seen = new Map<string, number>();
  const found: OutlineItem[] = [];
  root.removeAttribute("id");
  for (const heading of root.querySelectorAll<HTMLElement>("h1, h2, h3, h4, h5, h6")) {
    const text = heading.textContent?.trim() ?? "";
    const level = Number(heading.tagName.slice(1));
    // A leading "# <title>" is the document root, not a section: the page already shows the title.
    if (level === 1 && heading === root.firstElementChild && text === title.trim()) {
      root.id = `k-${slug(title)}`;
      heading.hidden = true;
      continue;
    }
    const base = slug(text);
    const n = (seen.get(base) ?? 0) + 1;
    seen.set(base, n);
    const anchor = n === 1 ? base : `${base}-${n}`;
    heading.id = `k-${anchor}`;
    found.push({ title: text, anchor, level });
  }
  return found;
}

const itemTitle = (item: OutlineItem) => item.title ?? item.path?.split(" › ").pop() ?? item.anchor;

/* ---------- Outline (TOC) ---------- */

function Outline({ items, active, search }: { items: OutlineItem[]; active: string | null; search: string }) {
  const { tr } = useI18n();
  const shown = items.filter((item) => (item.level ?? 1) >= 1 && (item.level ?? 1) <= 4);
  if (!shown.length) return null;
  const min = Math.min(...shown.map((item) => item.level ?? 1));
  return (
    <nav aria-label={tr("Table of contents", "Sumário")}>
      <p className="mb-1.5 flex items-center gap-1.5 text-sm font-extrabold text-fg">
        <ListTree className="size-3.5" aria-hidden="true" /> {tr("Table of contents", "Sumário")}
      </p>
      <ul className="space-y-px border-l border-border-soft">
        {shown.map((item) => {
          const depth = (item.level ?? 1) - min;
          const current = active === item.anchor;
          return (
            <li key={item.anchor}>
              <Link
                to={{ search, hash: `k-${item.anchor}` }}
                replace
                aria-current={current ? "location" : undefined}
                title={item.path ?? itemTitle(item)}
                className={cn(
                  "-ml-px block truncate border-l-2 py-1 pr-2 text-[13px] leading-snug",
                  current ? "border-primary font-bold text-primary-fg" : "border-transparent text-muted hover:border-border hover:text-fg",
                )}
                style={{ paddingLeft: 10 + depth * 12 }}
              >
                {itemTitle(item)}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/* ---------- Banners ---------- */

const reasonText = (code: string | null | undefined) => (code ? (describeCode(code) ?? code) : tr("No reason provided.", "Sem motivo informado."));
const deciderName = (subject: string | null | undefined, nameOf: (s: string) => string) => (subject === "system" ? tr("automated check", "verificação automática") : nameOf(subject ?? ""));

function IngestionBanner({ ingestion, kind, canVersion }: { ingestion: Ingestion | undefined; kind: string; canVersion: boolean }) {
  const { tr } = useI18n();
  if (!ingestion || ingestion.status === "ready") return null;
  const which = ingestion.version ? <span className="font-mono">v{ingestion.version}</span> : tr("version", "versão");
  if (ingestion.status === "failed") {
    return (
      <div role="alert" className="mb-4 flex gap-2.5 rounded-lg border border-critical/40 bg-critical-soft px-3 py-2.5 text-[13px]">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-critical" aria-hidden="true" />
        <div>
          <p className="font-bold">
            {tr("Ingestion of ", "A ingestão da ")}
            {which}
            {tr(" failed: agents do not read this version.", " falhou: os agentes não leem esta versão.")}
          </p>
          <p className="text-muted">
            {reasonText(ingestion.reason)}
            {ingestion.line ? <span className="font-mono"> ({tr("line", "linha")} {ingestion.line})</span> : null}
          </p>
          <p className="mt-1 text-xs text-muted">
            {canVersion ? tr("Fix the file and publish a new version.", "Corrija o arquivo e publique uma nova versão.") : tr("Fix the file and upload it again in the Library.", "Corrija o arquivo e envie de novo pela Biblioteca.")}
          </p>
        </div>
      </div>
    );
  }
  return (
    <div role="status" className="mb-4 flex items-center gap-2.5 rounded-lg border border-primary/30 bg-primary-soft px-3 py-2 text-[13px] text-primary-fg">
      <RunningDots label={tr("Processing", "Processando")} />
      <span className="font-bold">
        {ingestion.status === "queued" ? (
          <>
            {which} {tr("is queued for ingestion", "está na fila de ingestão")}
          </>
        ) : (
          <>
            {tr("Converting and indexing", "Convertendo e indexando")} {kind} ({which})…
          </>
        )}
      </span>
    </div>
  );
}

/* ---------- Page ---------- */

export function ResourcePage() {
  const { t, tr } = useI18n();
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const toast = useToast();
  const { nameOf, avatarOf } = useSession();
  const [dialog, setDialog] = useState<"version" | "promote" | "archive" | null>(null);
  const [review, setReview] = useState<KnowledgeReview | null>(null);
  const [domOutline, setDomOutline] = useState<OutlineItem[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [archiving, setArchiving] = useState(false);
  const [archiveError, setArchiveError] = useState<unknown>(null);
  const contentRef = useRef<HTMLElement | null>(null);

  const detail = useQuery({ queryKey: knowledgeKeys.resource(id), queryFn: ({ signal }) => knowledge.get(id, signal), retry: false });
  const resource: ResourceDetail | undefined = detail.data;
  useTitle(resource ? resource.title : t("nav.library"));

  const ingestion = useQuery({
    queryKey: knowledgeKeys.ingestion(id),
    queryFn: ({ signal }) => knowledge.ingestion(id, signal),
    enabled: Boolean(resource),
    retry: false,
    refetchInterval: (query) => (query.state.data && LIVE.includes(query.state.data.status) ? 2000 : false),
  });
  // The detail already carries the ingestion state; the dedicated route polls it while it runs.
  const ingestionNow = ingestion.data ?? resource?.ingestion ?? undefined;
  const ingestionStatus = ingestionNow?.status;
  const wasLive = useRef(false);
  useEffect(() => {
    // Content and outline of the current version change when the worker finishes.
    if (ingestionStatus && LIVE.includes(ingestionStatus)) wasLive.current = true;
    else if (wasLive.current && ingestionStatus) {
      wasLive.current = false;
      void queryClient.invalidateQueries({ queryKey: ["knowledge"] });
    }
  }, [ingestionStatus]);

  const current = resource ? currentVersion(resource) : undefined;
  const requested = Number(params.get("versao")) || null;
  const other = resource && requested && requested !== resource.current_version ? requested : null;
  const otherVersion = useQuery({
    queryKey: knowledgeKeys.version(id, other ?? 0),
    queryFn: ({ signal }) => knowledge.version(id, other ?? 0, signal),
    enabled: other !== null,
    retry: false,
  });
  const shown: ResourceVersion | undefined = other ? otherVersion.data : current;
  const content = shown?.content_md ?? "";
  const outline = shown?.outline?.length ? shown.outline : domOutline;

  const onRender = useCallback(
    (root: HTMLElement) => {
      contentRef.current = root;
      setDomOutline(anchorHeadings(root, resource?.title ?? ""));
    },
    [resource?.title],
  );

  // Scroll to the anchor in the URL once the content is in the DOM (search hits, outline links).
  useEffect(() => {
    const root = contentRef.current;
    if (!root || !content) return;
    for (const el of root.querySelectorAll(".k-target")) el.classList.remove("k-target");
    const target = location.hash ? document.getElementById(decodeURIComponent(location.hash.slice(1))) : null;
    if (target && (target === root || root.contains(target))) {
      if (target !== root) target.classList.add("k-target");
      target.scrollIntoView({ block: "start" });
      setActive(target.id.slice(2));
    }
  }, [location.hash, content]);

  // Highlights the outline entry of the section at the top of the viewport.
  useEffect(() => {
    const root = contentRef.current;
    if (!root || !content || typeof IntersectionObserver === "undefined") return;
    const headings = [...root.querySelectorAll<HTMLElement>('[id^="k-"]')];
    if (!headings.length) return;
    let first = true;
    const observer = new IntersectionObserver(
      (entries) => {
        // The first callback reports the initial layout; the anchor in the URL wins until the reader scrolls.
        if (first) {
          first = false;
          return;
        }
        const top = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (top) setActive(top.target.id.slice(2));
      },
      { rootMargin: "-64px 0px -70% 0px" },
    );
    for (const heading of headings) observer.observe(heading);
    return () => observer.disconnect();
  }, [content]);

  const crumbs = (
    <span className="flex min-w-0 shrink-0 items-center gap-1.5 overflow-hidden text-[13px] text-muted">
      <Link to={resource ? `/biblioteca${resource.kind === "document" ? "" : resource.kind === "skill" ? "?aba=skills" : "?aba=instrucoes"}` : "/biblioteca"} className="font-semibold hover:text-fg">
        {t("nav.library")}
      </Link>
      <ChevronRight className="size-3.5 shrink-0" aria-hidden="true" />
    </span>
  );

  if (!resource) {
    return (
      <>
        <PageHeader title="" titleTag="p" crumbs={crumbs} />
        <div className="px-6 py-6">
          {detail.error instanceof ApiError && detail.error.status === 404 ? (
            <EmptyState
              title={tr("Resource not found", "Recurso não encontrado")}
              message={tr("It does not exist, was archived, or is awaiting review.", "Ele não existe, foi arquivado ou aguarda revisão.")}
              action={
                <Link to="/biblioteca" className="font-bold text-primary-fg">
                  {tr("Back to Library", "Voltar para a Biblioteca")}
                </Link>
              }
            />
          ) : detail.error ? (
            <ErrorBox error={detail.error} onRetry={() => void detail.refetch()} />
          ) : (
            <LoadingRows rows={10} />
          )}
        </div>
      </>
    );
  }

  const github = resource.source === "github";
  const ref = parseSourceRef(resource.source_ref);
  const actions = resource.allowed_actions ?? [];
  const versions = [...(resource.versions ?? [])].sort((a, b) => b.number - a.number);
  const reviews = [...(resource.reviews ?? [])].sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")));
  const pending = reviews.find((r) => r.status === "pending");
  const lastRejected = !pending && resource.status === "rejected" ? reviews.find((r) => r.status === "rejected") : undefined;
  const ownerName = resource.owner_person?.display_name ?? (github && resource.owner === "github" ? tr("GitHub sync", "Sincronização do GitHub") : nameOf(resource.owner));
  const versionState = new Map(versions.map((v) => [v.number, v.status]));
  const versionLabel = (n: number) =>
    n === resource.current_version
      ? tr(" · current", " · atual")
      : versionState.get(n) === "rejected"
        ? tr(" · rejected", " · recusada")
        : versionState.get(n) === "processing"
          ? tr(" · processing", " · processando")
          : versionState.get(n) === "pending" || n > resource.current_version
            ? tr(" · in review", " · em revisão")
            : "";
  const versionNumbers = [...new Set([resource.current_version, ...versions.map((v) => v.number), ...(pending ? [pending.version] : [])])].sort((a, b) => b - a);
  const shownNumber = other ?? resource.current_version;
  const setVersion = (n: number) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (n === resource.current_version) next.delete("versao");
        else next.set("versao", String(n));
        return next;
      },
      { replace: true },
    );

  const archive = async () => {
    setArchiving(true);
    setArchiveError(null);
    try {
      await knowledge.archive(resource.id);
      void queryClient.invalidateQueries({ queryKey: ["knowledge"] });
      toast.success(tr("Resource archived. Agents no longer use it.", "Recurso arquivado. Os agentes deixam de usá-lo."));
      setDialog(null);
    } catch (error) {
      setArchiveError(error);
    } finally {
      setArchiving(false);
    }
  };

  const headerActions = github ? (
    <>
      <Badge tone="outline" className="hidden sm:inline-flex" icon={<Lock className="size-3" aria-hidden="true" />}>
        {tr("read-only", "somente leitura")}
      </Badge>
      {ref && (
        <a href={ref.url} target="_blank" rel="noopener noreferrer" aria-label={tr("Edit in repository", "Editar no repositório")} className={buttonClass("outline", "md")}>
          <GitFork className="size-4" aria-hidden="true" /> <span className="hidden sm:inline">{tr("Edit in repository", "Editar no repositório")}</span> <ExternalLink className="size-3.5" aria-hidden="true" />
        </a>
      )}
    </>
  ) : (
    <>
      {actions.includes("archive") && (
        <Button variant="ghost" aria-label={t("common.archive")} onClick={() => setDialog("archive")}>
          <Archive className="size-4" aria-hidden="true" /> <span className="hidden sm:inline">{t("common.archive")}</span>
        </Button>
      )}
      {actions.includes("promote") && (
        <Button aria-label={tr("Promote", "Promover")} onClick={() => setDialog("promote")}>
          <ArrowUpRight className="size-4" aria-hidden="true" /> <span className="hidden sm:inline">{tr("Promote", "Promover")}</span>
        </Button>
      )}
      {actions.includes("new_version") && (
        <Button variant="solid" onClick={() => setDialog("version")}>
          <FilePlus2 className="size-4" aria-hidden="true" /> {tr("New version", "Nova versão")}
        </Button>
      )}
    </>
  );

  return (
    <>
      <PageHeader title={<span className="font-semibold text-muted">{resource.title}</span>} titleTag="p" crumbs={crumbs} actions={headerActions} />
      <div className="grid grid-cols-1 min-h-0 flex-1 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 px-4 md:px-8">
          <div className="mx-auto w-full max-w-[1040px] pt-6 pb-10">
            <div className="pb-4">
              <p className="flex items-center gap-2 text-xs font-bold text-muted">
                <KindIcon kind={resource.kind} /> {kindLabel(resource.kind) ?? resource.kind}
                <ScopeBadge scope={resource.scope} teamId={resource.team_id} />
                {resource.status !== "active" && <StatusBadge status={resource.status} />}
              </p>
              <h1 className="mt-1.5 text-2xl leading-tight font-black">{resource.title}</h1>
              {resource.description && <p className="mt-1.5 max-w-[72ch] text-sm text-muted">{resource.description}</p>}
            </div>

            {github && (
              <p className="mb-4 flex flex-wrap items-center gap-1.5 rounded-lg border border-border-soft bg-surface px-3 py-2 text-[13px] text-muted">
                <Lock className="size-3.5" aria-hidden="true" />
                {tr("Synced from GitHub: edit in the repository.", "Sincronizado do GitHub: edite no repositório.")}
                {ref && <span className="font-mono text-xs text-fg">{ref.path}</span>}
              </p>
            )}
            {pending && (
              <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-yellow/40 bg-yellow-soft px-3 py-2 text-[13px]">
                <span className="font-bold">
                  <span className="font-mono">v{pending.version}</span>{" "}
                  {pending.to_scope === "organization"
                    ? tr("awaits curation review for the organization.", "aguarda revisão da curadoria para valer na organização.")
                    : tr("awaits tech lead review for the team.", "aguarda revisão do tech lead para valer no time.")}
                </span>
                <Button size="sm" className="ml-auto" onClick={() => setReview(pending)}>
                  {tr("View diff & review", "Ver diff e revisão")}
                </Button>
              </div>
            )}
            {lastRejected && (
              <div className="mb-4 rounded-lg border border-critical/30 bg-critical-soft px-3 py-2 text-[13px]">
                <span className="font-bold">{tr(`Rejected by ${deciderName(lastRejected.decided_by, nameOf)}`, `Recusado por ${deciderName(lastRejected.decided_by, nameOf)}`)}</span>
                {lastRejected.comment && <span className="text-muted">: {lastRejected.decided_by === "system" ? reasonText(lastRejected.comment) : `“${lastRejected.comment}”`}</span>}
              </div>
            )}
            {!other && <IngestionBanner ingestion={ingestionNow} canVersion={actions.includes("new_version")} kind={kindLabel(resource.kind).toLowerCase()} />}
            {other && (
              <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-border-soft bg-surface px-3 py-2 text-[13px]">
                <span>
                  {tr("Viewing ", "Você está vendo a ")}
                  <span className="font-mono font-bold">v{other}</span>
                  {versionState.get(other) === "rejected"
                    ? tr(", which was rejected.", ", que foi recusada.")
                    : other > resource.current_version
                      ? tr(", proposed and not yet approved.", ", proposta e ainda não aprovada.")
                      : tr(", a previous version.", ", uma versão anterior.")}
                </span>
                <button type="button" className="ml-auto font-bold text-primary-fg hover:underline" onClick={() => setVersion(resource.current_version)}>
                  {tr(`View current (v${resource.current_version})`, `Ver a atual (v${resource.current_version})`)}
                </button>
              </div>
            )}

            <div className="xl:grid xl:grid-cols-[200px_minmax(0,1fr)] xl:gap-8">
              <aside className="hidden xl:block">
                <div className="sticky top-20 max-h-[calc(100dvh-104px)] overflow-y-auto">
                  <Outline items={outline} active={active} search={location.search} />
                </div>
              </aside>
              <div className="min-w-0">
                {outline.some((item) => (item.level ?? 1) >= 1) && (
                  <details className="mb-4 rounded-lg border border-border-soft bg-surface px-3 py-2 xl:hidden">
                    <summary className="cursor-pointer text-[13px] font-bold">{tr("Table of contents", "Sumário")}</summary>
                    <div className="mt-2">
                      <Outline items={outline} active={active} search={location.search} />
                    </div>
                  </details>
                )}
                <article className="rounded-card border border-border-soft bg-surface px-5 py-5 md:px-7">
                  {other && otherVersion.data === undefined ? (
                    otherVersion.error ? (
                      <ErrorBox error={otherVersion.error} />
                    ) : (
                      <LoadingRows rows={8} />
                    )
                  ) : content.trim() ? (
                    <Markdown source={content} onRender={onRender} />
                  ) : (
                    <p className="text-[13px] text-muted">
                      {ingestionStatus && LIVE.includes(ingestionStatus)
                        ? tr("Content will appear once conversion finishes.", "O conteúdo aparece quando a conversão terminar.")
                        : ingestionStatus === "failed"
                          ? tr("No content: ingestion rejected the file before conversion.", "Sem conteúdo: a ingestão recusou o arquivo antes da conversão.")
                          : tr("This version has no Markdown content.", "Esta versão não tem conteúdo em Markdown.")}
                    </p>
                  )}
                </article>
              </div>
            </div>
          </div>
        </div>

        <aside aria-label={tr("Resource properties", "Propriedades do recurso")} className="border-l border-border-soft bg-surface px-4 py-4 lg:sticky lg:top-14 lg:h-[calc(100dvh-56px)] lg:overflow-y-auto">
          <PropertySection first title={tr("Properties", "Propriedades")}>
            <PropertyRow label={tr("Type", "Tipo")}>
              <KindIcon kind={resource.kind} /> {kindLabel(resource.kind) ?? resource.kind}
            </PropertyRow>
            <PropertyRow label={tr("Scope", "Escopo")}>
              <ScopeBadge scope={resource.scope} teamId={resource.team_id} />
            </PropertyRow>
            <PropertyRow label="Status">
              <StatusBadge status={resource.status} />
            </PropertyRow>
            <PropertyRow label={tr("Version", "Versão")}>
              {versionNumbers.length > 1 ? (
                <Select aria-label={tr("Displayed version", "Versão exibida")} className="h-7 w-auto font-mono text-xs" value={String(shownNumber)} onChange={(e) => setVersion(Number(e.target.value))}>
                  {versionNumbers.map((n) => (
                    <option key={n} value={n}>
                      v{n}
                      {versionLabel(n)}
                    </option>
                  ))}
                </Select>
              ) : (
                <span className="font-mono text-xs">v{resource.current_version}</span>
              )}
            </PropertyRow>
            <PropertyRow label={tr("Source", "Origem")}>
              <SourceLabel resource={resource} link />
            </PropertyRow>
            {github && ref && (
              <PropertyRow label={tr("File", "Arquivo")}>
                <span className="truncate font-mono text-xs" title={ref.path}>
                  {ref.path}
                </span>
              </PropertyRow>
            )}
            {shown?.sha256 && (
              <PropertyRow label="SHA-256">
                <span className="truncate font-mono text-xs text-muted" title={shown.sha256}>
                  {shown.sha256.slice(0, 12)}
                </span>
              </PropertyRow>
            )}
            <PropertyRow label={tr("Owner", "Dono")}>
              <Avatar name={ownerName} subject={resource.owner} src={resource.owner_person?.avatar_url ?? avatarOf(resource.owner)} size={20} />
              <span className="truncate">{ownerName}</span>
            </PropertyRow>
            {ingestionNow && (
              <PropertyRow label={tr("Ingestion", "Ingestão")}>
                <span className={cn("text-xs font-bold", ingestionNow.status === "failed" ? "text-critical" : ingestionNow.status === "ready" ? "text-green-fg" : "text-primary-fg")}>
                  {{
                    queued: tr("queued", "na fila"),
                    processing: tr("processing", "processando"),
                    ready: tr("indexed", "indexado"),
                    failed: tr("failed", "falhou"),
                  }[ingestionNow.status]}
                </span>
                {ingestionNow.version ? <span className="font-mono text-xs text-subtle">v{ingestionNow.version}</span> : null}
              </PropertyRow>
            )}
            <PropertyRow label={tr("Updated", "Atualizado")}>
              <RelativeTime value={resource.updated_at} />
            </PropertyRow>
          </PropertySection>

          {versions.length > 0 && (
            <PropertySection title={tr("Versions", "Versões")}>
              <ul className="space-y-0.5">
                {versions.map((version) => (
                  <li key={version.number}>
                    <button
                      type="button"
                      onClick={() => setVersion(version.number)}
                      aria-current={version.number === shownNumber ? "true" : undefined}
                      className={cn("flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-xs hover:bg-hover", version.number === shownNumber && "bg-hover")}
                    >
                      <span className="w-7 font-mono font-bold">v{version.number}</span>
                      {version.status && version.status !== "approved" && (
                        <Badge tone={version.status === "rejected" ? "critical" : version.status === "pending" ? "yellow" : "blue"}>
                          {{
                            processing: tr("processing", "processando"),
                            pending: tr("in review", "em revisão"),
                            rejected: tr("rejected", "recusada"),
                          }[version.status]}
                        </Badge>
                      )}
                      <span className="min-w-0 flex-1 truncate text-muted">{version.author_person?.display_name ?? (version.author ? nameOf(version.author) : "")}</span>
                      <RelativeTime value={version.created_at} />
                    </button>
                  </li>
                ))}
              </ul>
            </PropertySection>
          )}

          <PropertySection title={tr("Reviews", "Revisões")}>
            {reviews.length ? (
              <ul className="space-y-1.5">
                {reviews.map((item) => {
                  const meta = reviewStatusMeta(item.status);
                  const requester = item.requested_by_person?.display_name ?? nameOf(item.requested_by);
                  return (
                    <li key={String(item.id)}>
                      <button type="button" onClick={() => setReview(item)} className="w-full rounded-md border border-border-soft px-2 py-1.5 text-left text-xs hover:bg-hover">
                        <span className="flex items-center gap-1.5">
                          <Badge tone={meta.tone}>{meta.label}</Badge>
                          <span className="font-mono">v{item.version}</span>
                          <span className="truncate text-muted">
                            {item.from_scope && item.from_scope !== item.to_scope ? `${scopeLabel(item.from_scope)} → ` : "→ "}
                            {scopeLabel(item.to_scope)}
                          </span>
                        </span>
                        <span className="mt-1 flex items-center gap-1.5 text-muted">
                          <Avatar name={requester} subject={item.requested_by} src={item.requested_by_person?.avatar_url ?? avatarOf(item.requested_by)} size={20} decorative />
                          <span className="truncate">{requester}</span>
                          {item.decided_by && <span className="truncate">· {tr("by", "por")} {deciderName(item.decided_by, nameOf)}</span>}
                        </span>
                        {item.comment && <span className="mt-1 block text-muted">{item.decided_by === "system" ? reasonText(item.comment) : `“${item.comment}”`}</span>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="py-1 text-xs text-muted">
                {resource.scope === "personal"
                  ? tr("Personal resources do not require review.", "Recursos pessoais não passam por revisão.")
                  : tr("No reviews recorded.", "Sem revisões registradas.")}
              </p>
            )}
          </PropertySection>
        </aside>
      </div>

      {dialog === "version" && <NewVersionDialog resource={resource} currentContent={current?.content_md ?? ""} onClose={() => setDialog(null)} />}
      {dialog === "promote" && <PromoteDialog resource={resource} onClose={() => setDialog(null)} />}
      {dialog === "archive" && (
        <Dialog
          open
          size="sm"
          title={tr(`Archive ${resource.title}?`, `Arquivar ${resource.title}?`)}
          onClose={() => setDialog(null)}
          footer={
            <>
              <Button onClick={() => setDialog(null)} disabled={archiving}>
                {t("common.cancel")}
              </Button>
              <Button variant="danger" busy={archiving} onClick={() => void archive()}>
                {t("common.archive")}
              </Button>
            </>
          }
        >
          <p className="text-[13px]">{tr("Removed from search and agent context; versions remain in history.", "Sai da busca e do contexto dos agentes; as versões ficam no histórico.")}</p>
          <InlineError error={archiveError} />
        </Dialog>
      )}
      {review && (
        <ReviewDrawer
          review={{ ...review, resource: review.resource ?? resource }}
          onClose={() => {
            setReview(null);
            if (!detail.isFetching) void detail.refetch();
          }}
        />
      )}
    </>
  );
}
