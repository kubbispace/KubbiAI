import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Archive, ArrowUpRight, Check, Copy, Eye, MoreHorizontal, Pencil, Plus, Search, ShieldCheck, WandSparkles } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { type CatalogSkill, type KnowledgeScope, knowledge, type UserSkill } from "../../api/knowledge";
import type { Id } from "../../api/types";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { Markdown } from "../../components/Markdown";
import { PageHeader } from "../../components/PageHeader";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "../../components/ui/dropdown-menu";
import { Kbd } from "../../components/ui/field";
import { Tabs, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing, messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";
import { useTitle } from "../../lib/useTitle";
import { PromoteDialog } from "../library/dialogs";
import { LibraryUnavailable, ScopeBadge } from "../library/shared";
import { SkillEditorDialog } from "./SkillEditorDialog";

type Tab = "minhas" | "catalogo";

const CATEGORY_TONE: Record<string, "blue" | "green" | "yellow" | "gray"> = {
  guardrails: "blue",
  quality: "green",
  architecture: "gray",
  operations: "yellow",
};

const refresh = () => void queryClient.invalidateQueries({ queryKey: ["knowledge"] });

/* ---------- Preview dialog for catalog items ---------- */

function CatalogPreviewDialog({
  slug,
  onInstall,
  installing,
  onEdit,
  onClose,
}: {
  slug: string;
  onInstall: (slug: string) => Promise<void>;
  installing: boolean;
  onEdit: (id: Id) => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const detail = useQuery({
    queryKey: ["knowledge", "skills", "catalog", slug],
    queryFn: ({ signal }) => knowledge.skillCatalogDetail(slug, signal),
    retry: false,
  });
  const skill = detail.data;
  return (
    <Dialog
      open
      size="lg"
      title={skill?.title ?? t("skills.catalog.template_title")}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{t("common.close")}</Button>
          {skill &&
            (skill.installed_resource_id != null ? (
              <Button
                variant="solid"
                icon={<Pencil className="size-3.5" aria-hidden="true" />}
                onClick={() => {
                  const target = skill.installed_resource_id as Id;
                  onClose();
                  onEdit(target);
                }}
              >
                {t("skills.catalog.edit_copy")}
              </Button>
            ) : (
              <Button
                variant="solid"
                busy={installing}
                icon={<Plus className="size-3.5" aria-hidden="true" />}
                onClick={() => void onInstall(skill.slug)}
              >
                {t("skills.catalog.add_to_mine")}
              </Button>
            ))}
        </>
      }
    >
      {detail.data === undefined ? (
        detail.error ? (
          <ErrorBox error={detail.error} onRetry={() => void detail.refetch()} />
        ) : (
          <LoadingRows rows={5} />
        )
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
            <Badge tone={CATEGORY_TONE[detail.data.category] ?? "gray"}>{detail.data.category_label}</Badge>
            {detail.data.tags.map((tag) => (
              <Badge key={tag} tone="outline">
                {tag}
              </Badge>
            ))}
            <span className="ml-auto font-mono">
              {detail.data.origin} · {detail.data.license}
            </span>
          </div>
          <div className="max-h-[55vh] overflow-y-auto rounded-lg border border-border-soft bg-surface-2 p-4">
            <Markdown source={detail.data.content_md ?? ""} />
          </div>
        </div>
      )}
    </Dialog>
  );
}

/* ---------- My skills tab ---------- */

function SwitchButton({ checked, busy, label, onToggle }: { checked: boolean; busy: boolean; label: string; onToggle: () => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={busy}
      onClick={onToggle}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition-colors focus-visible:outline-2 focus-visible:outline-primary disabled:opacity-50",
        checked ? "border-primary bg-primary-fill" : "border-border bg-surface-2",
      )}
    >
      <span
        className={cn(
          "inline-block size-3.5 rounded-full bg-white shadow transition-transform",
          checked ? "translate-x-4" : "translate-x-0.5",
        )}
      />
    </button>
  );
}

function MySkillsTab({
  scope,
  enabledFilter,
  q,
  onEdit,
  onNew,
  onBrowseCatalog,
}: {
  scope: KnowledgeScope | null;
  enabledFilter: boolean | null;
  q: string;
  onEdit: (id: Id) => void;
  onNew: () => void;
  onBrowseCatalog: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [toggling, setToggling] = useState<string | null>(null);
  const [copying, setCopying] = useState<string | null>(null);
  const [promoting, setPromoting] = useState<UserSkill | null>(null);
  const [archiving, setArchiving] = useState<UserSkill | null>(null);
  const [archiveBusy, setArchiveBusy] = useState(false);

  const filters = {
    scope: scope ?? undefined,
    enabled: enabledFilter === null ? undefined : enabledFilter,
    q: q || undefined,
  };
  const query = useInfiniteQuery({
    queryKey: ["knowledge", "skills", "mine", filters],
    queryFn: ({ signal, pageParam }) => knowledge.mySkills({ ...filters, offset: pageParam }, signal),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
    retry: false,
  });

  const list = query.data?.pages.flatMap((page) => page.data);
  const total = query.data?.pages[0]?.total ?? 0;

  const toggle = async (skill: UserSkill) => {
    const key = String(skill.id);
    setToggling(key);
    try {
      await knowledge.setSkillState(skill.id, !skill.enabled);
      refresh();
      toast.success(skill.enabled ? t("skills.toast.paused") : t("skills.toast.enabled"));
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setToggling(null);
    }
  };

  const copy = async (skill: UserSkill) => {
    const key = String(skill.id);
    setCopying(key);
    try {
      const created = await knowledge.copySkill(skill.id);
      refresh();
      toast.success(t("skills.toast.copied"));
      onEdit(created.id);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setCopying(null);
    }
  };

  const confirmArchive = async () => {
    if (!archiving) return;
    setArchiveBusy(true);
    try {
      await knowledge.archive(archiving.id);
      refresh();
      toast.success(t("skills.toast.archived"));
      setArchiving(null);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setArchiveBusy(false);
    }
  };

  if (list === undefined) {
    if (isMissing(query.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{query.error ? <ErrorBox error={query.error} onRetry={() => void query.refetch()} /> : <LoadingRows />}</div>;
  }

  const filtered = Boolean(scope || enabledFilter !== null || q);

  return (
    <>
      <div className="mx-4 my-4 min-h-64 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
        {list.length === 0 ? (
          <EmptyState
            icon={<WandSparkles className="size-5 text-primary-fg" />}
            title={filtered ? t("skills.empty.filtered_title") : t("skills.empty.title")}
            message={filtered ? t("skills.empty.filtered_msg") : t("skills.empty.msg")}
            action={
              !filtered ? (
                <div className="flex flex-wrap justify-center gap-2">
                  <Button variant="solid" size="sm" onClick={onBrowseCatalog}>
                    {t("skills.empty.browse_catalog")}
                  </Button>
                  <Button size="sm" onClick={onNew}>
                    {t("skills.new")}
                  </Button>
                </div>
              ) : undefined
            }
          />
        ) : (
          list.map((skill) => {
            const key = String(skill.id);
            return (
              <div
                key={key}
                className={cn(
                  "flex items-center gap-3 border-b border-border-soft/70 px-4 py-2.5 hover:bg-hover md:px-6",
                  !skill.enabled && "opacity-65",
                )}
              >
                <SwitchButton
                  checked={skill.enabled}
                  busy={toggling === key}
                  label={skill.enabled ? t("skills.action.pause", { title: skill.title }) : t("skills.action.enable", { title: skill.title })}
                  onToggle={() => void toggle(skill)}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <Link to={`/biblioteca/${encodeURIComponent(key)}`} className="truncate text-[13px] font-bold hover:text-primary-fg hover:underline">
                      {skill.title}
                    </Link>
                    {!skill.enabled && <Badge tone="gray">{t("status.paused")}</Badge>}
                  </div>
                  {skill.description && <p className="truncate text-xs text-muted">{skill.description}</p>}
                </div>
                <div className="hidden items-center gap-1.5 lg:flex">
                  {(skill.tags ?? []).slice(0, 3).map((tag) => (
                    <Badge key={tag} tone="outline">
                      {tag}
                    </Badge>
                  ))}
                </div>
                <ScopeBadge scope={skill.scope} teamId={skill.team_id} />
                <span className="hidden w-8 text-right font-mono text-xs text-muted sm:inline">v{skill.current_version}</span>
                {skill.editable ? (
                  <Button size="sm" onClick={() => onEdit(skill.id)} icon={<Pencil className="size-3.5" aria-hidden="true" />}>
                    {t("common.edit")}
                  </Button>
                ) : (
                  <Button size="sm" busy={copying === key} onClick={() => void copy(skill)} icon={<Copy className="size-3.5" aria-hidden="true" />}>
                    {t("common.copy")}
                  </Button>
                )}
                <DropdownMenu>
                  <DropdownMenuTrigger
                    type="button"
                    aria-label={t("skills.action.menu", { title: skill.title })}
                    className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted transition-colors hover:bg-hover hover:text-fg"
                  >
                    <MoreHorizontal className="size-4" aria-hidden="true" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-48">
                    <DropdownMenuItem asChild>
                      <Link to={`/biblioteca/${encodeURIComponent(key)}`}>
                        <Eye className="size-4" aria-hidden="true" /> {t("skills.action.open_history")}
                      </Link>
                    </DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => void copy(skill)}>
                      <Copy className="size-4" aria-hidden="true" /> {t("skills.action.copy_for_me")}
                    </DropdownMenuItem>
                    {skill.promotable && (
                      <DropdownMenuItem onSelect={() => setPromoting(skill)}>
                        <ArrowUpRight className="size-4" aria-hidden="true" /> {t("skills.action.promote_team")}
                      </DropdownMenuItem>
                    )}
                    {skill.archivable && (
                      <>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem onSelect={() => setArchiving(skill)} className="text-critical-fg">
                          <Archive className="size-4" aria-hidden="true" /> {t("common.archive")}
                        </DropdownMenuItem>
                      </>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            );
          })
        )}
        {query.hasNextPage && (
          <div className="px-4 py-2 md:px-6">
            <Button size="sm" busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
              {t("common.show_more", { count: total - list.length })}
            </Button>
          </div>
        )}
      </div>
      {promoting && <PromoteDialog resource={promoting} onClose={() => setPromoting(null)} />}
      {archiving && (
        <Dialog
          open
          size="sm"
          title={t("skills.archive.title")}
          onClose={() => setArchiving(null)}
          footer={
            <>
              <Button onClick={() => setArchiving(null)} disabled={archiveBusy}>
                {t("common.cancel")}
              </Button>
              <Button variant="danger" busy={archiveBusy} onClick={() => void confirmArchive()}>
                {t("common.archive")}
              </Button>
            </>
          }
        >
          <p className="text-[13px]">{t("skills.archive.confirm", { title: archiving.title })}</p>
        </Dialog>
      )}
    </>
  );
}

/* ---------- Curated catalog tab ---------- */

function CatalogTab({ category, q, onEdit }: { category: string | null; q: string; onEdit: (id: Id) => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [installing, setInstalling] = useState<string | null>(null);
  const [previewSlug, setPreviewSlug] = useState<string | null>(null);
  const catalog = useQuery({
    queryKey: ["knowledge", "skills", "catalog", { category, q }],
    queryFn: ({ signal }) => knowledge.skillCatalog({ category: category ?? undefined, q: q || undefined }, signal),
    retry: false,
  });

  const install = async (slug: string) => {
    setInstalling(slug);
    try {
      await knowledge.installCatalogSkill(slug);
      refresh();
      toast.success(t("skills.toast.installed"));
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setInstalling(null);
    }
  };

  if (catalog.data === undefined) {
    if (isMissing(catalog.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{catalog.error ? <ErrorBox error={catalog.error} onRetry={() => void catalog.refetch()} /> : <LoadingRows rows={6} />}</div>;
  }

  const items: CatalogSkill[] = catalog.data.data;

  return (
    <>
      <div className="px-4 py-4 md:px-6">
        {items.length === 0 ? (
          <div className="rounded-card bg-surface shadow-card">
            <EmptyState icon={<ShieldCheck className="size-5 text-primary-fg" />} title={t("skills.catalog.empty_title")} message={t("skills.catalog.empty_msg")} />
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {items.map((skill) => {
              const installed = skill.installed_resource_id != null;
              return (
                <article key={skill.slug} className="flex flex-col rounded-card border border-border-soft bg-surface p-4 shadow-card">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="truncate text-[14px] font-extrabold">{skill.title}</h2>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5">
                        <Badge tone={CATEGORY_TONE[skill.category] ?? "gray"}>{skill.category_label}</Badge>
                        {skill.tags.slice(0, 3).map((tag) => (
                          <Badge key={tag} tone="outline">
                            {tag}
                          </Badge>
                        ))}
                      </div>
                    </div>
                    {installed && (
                      <Badge tone="green" icon={<Check className="size-3" aria-hidden="true" />}>
                        {t("skills.catalog.added")}
                      </Badge>
                    )}
                  </div>
                  <p className="mt-2.5 line-clamp-2 flex-1 text-[13px] text-muted">{skill.description}</p>
                  <div className="mt-3 flex items-center gap-2 border-t border-border-soft pt-3">
                    <span className="truncate font-mono text-xs text-subtle">{skill.license}</span>
                    <div className="ml-auto flex items-center gap-1.5">
                      <Button size="sm" onClick={() => setPreviewSlug(skill.slug)} icon={<Eye className="size-3.5" aria-hidden="true" />}>
                        {t("common.view")}
                      </Button>
                      {installed ? (
                        <Button
                          size="sm"
                          variant="solid"
                          onClick={() => onEdit(skill.installed_resource_id as Id)}
                          icon={<Pencil className="size-3.5" aria-hidden="true" />}
                        >
                          {t("common.edit")}
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="solid"
                          busy={installing === skill.slug}
                          onClick={() => void install(skill.slug)}
                          icon={<Plus className="size-3.5" aria-hidden="true" />}
                        >
                          {t("common.add")}
                        </Button>
                      )}
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
      {previewSlug && (
        <CatalogPreviewDialog
          slug={previewSlug}
          installing={installing === previewSlug}
          onInstall={install}
          onEdit={onEdit}
          onClose={() => setPreviewSlug(null)}
        />
      )}
    </>
  );
}

/* ---------- Page ---------- */

export function SkillsPage() {
  const { t, tr } = useI18n();
  useTitle(t("skills.title"));
  const [params, setParams] = useSearchParams();
  const tab: Tab = params.get("aba") === "catalogo" ? "catalogo" : "minhas";
  const scope = (params.get("escopo") as KnowledgeScope | null) || null;
  const rawState = params.get("estado");
  const enabledFilter = rawState === "ativas" ? true : rawState === "pausadas" ? false : null;
  const category = params.get("categoria") || null;
  const q = params.get("q") ?? "";
  const [editor, setEditor] = useState<{ mode: "create" } | { mode: "edit"; id: Id } | null>(null);

  const summary = useQuery({
    queryKey: ["knowledge", "skills", "summary"],
    queryFn: ({ signal }) => knowledge.mySkills({ limit: 1 }, signal),
    retry: false,
    staleTime: 15_000,
  });
  const catalogMeta = useQuery({
    queryKey: ["knowledge", "skills", "catalog", { meta: true }],
    queryFn: ({ signal }) => knowledge.skillCatalog({}, signal),
    retry: false,
    staleTime: 60_000,
  });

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

  const chip = (active: boolean, label: string, onClick: () => void) => (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "inline-flex h-7 items-center rounded-md border px-2 text-[13px] font-semibold",
        active ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted hover:bg-hover",
      )}
    >
      {label}
    </button>
  );

  return (
    <>
      <PageHeader
        title={
          <span className="inline-flex items-center gap-1.5">
            {t("skills.title")}
            <InfoTip label={t("skills.info_label")}>
              {t("skills.info_body")}
            </InfoTip>
          </span>
        }
        actions={
          <Button variant="solid" icon={<Plus className="size-4" aria-hidden="true" />} onClick={() => setEditor({ mode: "create" })}>
            {t("skills.new")}
          </Button>
        }
      />
      <div className="border-b border-border-soft px-4 md:px-6">
        <Tabs value={tab} onValueChange={(value) => set("aba", value === "minhas" ? null : value)}>
          <TabsList className="overflow-y-hidden border-b-0">
            <TabsTrigger value="minhas">
              {t("skills.tab.mine")} {summary.data ? <Badge tone="blue">{summary.data.active_count}</Badge> : null}
            </TabsTrigger>
            <TabsTrigger value="catalogo">
              {t("skills.tab.catalog")} {catalogMeta.data ? <Badge tone="gray">{catalogMeta.data.total}</Badge> : null}
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 border-b border-border-soft px-4 py-2 md:px-6">
        <label className="relative flex items-center">
          <Search className="pointer-events-none absolute left-2 size-3.5 text-subtle" aria-hidden="true" />
          <span className="sr-only">{tr("Search skills", "Buscar skills")}</span>
          <input
            data-page-search-target="true"
            value={q}
            onChange={(e) => set("q", e.target.value)}
            placeholder={tab === "catalogo" ? t("skills.search_catalog") : t("skills.search_mine")}
            className="h-7 w-60 rounded-md border border-border-soft bg-surface-2 pr-7 pl-7 text-[13px] outline-none focus:border-primary"
          />
          <span className="pointer-events-none absolute right-1.5">
            <Kbd>/</Kbd>
          </span>
        </label>
        <span className="mx-1 h-5 w-px bg-border-soft" aria-hidden="true" />
        {tab === "minhas" ? (
          <>
            {chip(scope === "personal", t("skills.filter.personal"), () => set("escopo", scope === "personal" ? null : "personal"))}
            {chip(scope === "team", t("skills.filter.teams"), () => set("escopo", scope === "team" ? null : "team"))}
            {chip(scope === "organization", t("skills.filter.organization"), () => set("escopo", scope === "organization" ? null : "organization"))}
            <span className="mx-1 h-5 w-px bg-border-soft" aria-hidden="true" />
            {chip(enabledFilter === true, t("skills.filter.active"), () => set("estado", enabledFilter === true ? null : "ativas"))}
            {chip(enabledFilter === false, t("skills.filter.paused"), () => set("estado", enabledFilter === false ? null : "pausadas"))}
          </>
        ) : (
          <>
            {chip(category === null, t("common.all"), () => set("categoria", null))}
            {(catalogMeta.data?.categories ?? []).map((cat) => (
              <span key={cat.id}>{chip(category === cat.id, cat.label, () => set("categoria", category === cat.id ? null : cat.id))}</span>
            ))}
          </>
        )}
      </div>
      {tab === "minhas" ? (
        <MySkillsTab
          scope={scope}
          enabledFilter={enabledFilter}
          q={q}
          onEdit={(id) => setEditor({ mode: "edit", id })}
          onNew={() => setEditor({ mode: "create" })}
          onBrowseCatalog={() => set("aba", "catalogo")}
        />
      ) : (
        <CatalogTab category={category} q={q} onEdit={(id) => setEditor({ mode: "edit", id })} />
      )}
      {editor && <SkillEditorDialog resourceId={editor.mode === "edit" ? editor.id : null} onClose={() => setEditor(null)} />}
    </>
  );
}
