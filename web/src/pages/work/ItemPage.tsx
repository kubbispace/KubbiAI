import { RelativeTime } from "../../components/RelativeTime";
import { useQuery } from "@tanstack/react-query";
import type { ModelChoice } from "../../api/models";
import { ChevronRight, ExternalLink, Eye, EyeOff, FileText, Link2, Maximize2, MessagesSquare, Minimize2, Paperclip, PictureInPicture2, Plus, SlidersHorizontal, X } from "lucide-react";
import { type CSSProperties, type DragEvent, type MouseEvent as ReactMouseEvent, useEffect, useMemo, useState } from "react";
import type { DocumentKind } from "../../api/conversation";
import { Link, useParams } from "react-router-dom";
import { type ItemPatch, type WorkItemDetail, work } from "../../api/work";
import { ContactButtons, PersonHoverCard } from "../../components/ContactButtons";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { Markdown } from "../../components/Markdown";
import { MentionTextarea } from "../../components/MentionTextarea";
import { ModelPicker } from "../../components/ModelPicker";
import { PageHeader } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { PropertyRow, PropertySection } from "../../components/PropertyRow";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { CheckGlyph, PrGlyph, StageGlyph } from "../../components/StatusGlyph";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Switch } from "../../components/ui/field";
import { TermsEditor } from "../../components/TermsEditor";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { popOut, useChatDock } from "../../layout/ChatDock";
import { cn } from "../../lib/cn";
import { ApiError } from "../../lib/errors";
import { formatRelative, safeHref } from "../../lib/format";
import { CHECK_LABELS, CHECK_NAMES, COLD_STAGES, stageName } from "../../lib/labels";
import { useCard, useContactConfig } from "../../lib/queries";
import { readStored, writeStored } from "../../lib/storage";
import { useTitle } from "../../lib/useTitle";
import { useCardModel } from "../card/model";
import { ActionBar } from "../card/actions";
import { ArtifactBody, DocSection } from "../card/parts";
import { SourceMark } from "../integrations/AlertSources";
import { Activity } from "./activity";
import { ConversationPanel } from "./conversation/ConversationPanel";
import { useConversation } from "./conversation/useConversation";
import { QuickCreate } from "./create";
import { FieldEditor, PersonPicker, PriorityPicker, StatusPill, TypeIcon, usePeople } from "./fields";
import { ItemPicker, ItemSearch } from "./ItemPicker";
import { fieldText, indexSchema, isClosed, type SchemaIndex, useWorkSchema, workKeys } from "./model";
import { type ConflictState, invalidateWork, refusalText, saveItem } from "./save";
import { SlaBadge } from "./sla";
import { StatusMenu } from "./StatusMenu";

/* ---------- AI pipeline block (types that follow the pipeline) ---------- */

type DocFocus = { kind: DocumentKind; version: number; nonce: number };

function PipelineBlock({ itemKey, live, focus }: { itemKey: string; live: { kind: DocumentKind; text: string } | null; focus: DocFocus | null }) {
  const { tr } = useI18n();
  const { stages } = useSession();
  const card = useCard(itemKey);
  const { artifacts, criteria, working } = useCardModel(card.data);
  if (card.error && card.error instanceof ApiError && card.error.status === 404) return null;
  if (!card.data) return <LoadingRows rows={3} label={tr("Loading pipeline…", "Carregando a esteira…")} />;
  const c = card.data;
  const flow = stages.filter((s) => !COLD_STAGES.has(s.id) || s.id === c.stage);
  const at = flow.findIndex((s) => s.id === c.stage);
  return (
    <section aria-label={tr("AI pipeline", "Esteira de IA")} className="mt-6 rounded-card border border-primary/25 bg-surface">
      <header className="flex flex-wrap items-center gap-2 border-b border-border-soft px-4 py-2.5">
        <h2 className="text-[13px] font-extrabold">{tr("AI pipeline", "Esteira de IA")}</h2>
        <StageGlyph stage={c.stage} />
        <span className="text-[13px] font-bold">{stageName(c.stage, stages)}</span>
        {c.status_detail && <span className="truncate text-[13px] text-muted">· {c.status_detail}</span>}
        {working && <Badge tone="blue">{tr("AI working", "IA trabalhando")}</Badge>}
      </header>
      <ol className="flex flex-wrap gap-1 px-4 pt-3" aria-label={tr("Stages", "Etapas")}>
        {flow.map((stage, i) => (
          <li
            key={stage.id}
            aria-current={i === at ? "step" : undefined}
            className={cn(
              "flex h-6 items-center gap-1 rounded-full px-2 text-xs font-semibold",
              i < at ? "bg-green-soft text-green-fg" : i === at ? "bg-primary-soft text-primary-fg ring-1 ring-primary/40" : "bg-gray-soft text-subtle",
            )}
          >
            <StageGlyph stage={stage.id} size="sm" />
            {stage.name}
          </li>
        ))}
      </ol>
      <div className="space-y-3 px-4 py-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <p className="pb-1 text-sm font-extrabold text-fg">Pull requests</p>
            {(c.prs ?? []).length ? (
              (c.prs ?? []).map((pr) => (
                <a key={pr.number} href={safeHref(pr.url) ?? undefined} target="_blank" rel="noopener noreferrer" className="flex h-7 items-center gap-2 rounded px-1 text-[13px] hover:bg-hover">
                  <PrGlyph state={pr.state} draft={pr.draft} size="sm" />
                  <span className="font-mono text-xs">#{pr.number}</span>
                  <span className="truncate font-mono text-xs text-subtle">{pr.head_ref}</span>
                  <ExternalLink className="ml-auto size-3 text-subtle" aria-hidden="true" />
                </a>
              ))
            ) : (
              <p className="px-1 text-[13px] text-subtle">{tr("No PRs yet.", "Nenhum PR ainda.")}</p>
            )}
          </div>
          <div>
            <p className="pb-1 text-sm font-extrabold text-fg">{tr("Checks & gates", "Checks e gates")}</p>
            {(c.checks ?? []).length ? (
              (c.checks ?? []).map((check) => (
                <div key={check.name} className="flex h-7 items-center gap-2 px-1 text-[13px]" title={check.summary ?? undefined}>
                  <CheckGlyph status={check.status} size="sm" title={CHECK_LABELS[check.status] ?? check.status} />
                  {CHECK_NAMES[check.name] ?? check.name}
                </div>
              ))
            ) : (
              <p className="px-1 text-[13px] text-subtle">{tr("Checks appear once a PR is opened.", "Os checks aparecem quando houver PR.")}</p>
            )}
          </div>
        </div>
        {/* In review the spec comes open: nobody approves what they have not read. */}
        <DocSection id="doc-spec" title="Spec" defaultOpen={c.stage === "revisao" || c.stage === "refinamento"} forceOpen={live?.kind === "spec" ? 1 : focus?.kind === "spec" ? focus.nonce : undefined} meta={artifacts.latest.spec ? `v${artifacts.latest.spec.version}` : undefined}>
          <ArtifactBody artifacts={artifacts} kind="spec" working={working && c.stage === "refinamento"} live={live?.kind === "spec" ? live.text : null} focus={focus?.kind === "spec" ? focus : null} emptyText={tr("The spec appears here after refinement.", "A spec aparece aqui depois do refinamento.")} />
        </DocSection>
        {(artifacts.latest.plan || c.stage === "execucao" || live?.kind === "plan") && (
          <DocSection id="doc-plan" title={tr("Execution plan", "Plano de execução")} defaultOpen={c.stage === "execucao"} forceOpen={live?.kind === "plan" ? 1 : focus?.kind === "plan" ? focus.nonce : undefined} meta={artifacts.latest.plan ? `v${artifacts.latest.plan.version}` : undefined}>
            <ArtifactBody artifacts={artifacts} kind="plan" working={working && c.stage === "execucao"} live={live?.kind === "plan" ? live.text : null} focus={focus?.kind === "plan" ? focus : null} emptyText={tr("The plan appears when the team AI executes the spec.", "O plano aparece quando a IA do time executar a spec.")} />
          </DocSection>
        )}
        {/* Actions after the documents, so the decision comes after reading. */}
        <ActionBar card={c} criteria={criteria} />
      </div>
    </section>
  );
}

/** Pipeline types start outside the pipeline: entering it is an explicit action (never a status change). */
function SendToPipeline({ item }: { item: WorkItemDetail }) {
  const { tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [modelChoice, setModelChoice] = useState<ModelChoice | null>(null);
  return (
    <section aria-label={tr("AI pipeline", "Esteira de IA")} className="mt-6 flex flex-wrap items-center gap-3 rounded-card border border-dashed border-primary/40 bg-primary-soft/40 px-4 py-3">
      <div className="min-w-0 flex-1 text-[13px]">
        <p className="font-extrabold">
          {tr("This item can enter the AI pipeline", "Este item pode seguir a esteira de IA")}{" "}
          <InfoTip>{tr("AI writes the spec, the team reviews it, AI opens the PR, and gates take it to approval.", "A IA escreve a spec, o time revisa, a IA abre o PR e os gates levam até a aprovação.")}</InfoTip>
        </p>
      </div>
      <Button
        variant="solid"
        busy={busy}
        disabled={item.can_edit === false || !item.team_id}
        onClick={async () => {
          setBusy(true);
          try {
            await work.action(item.key, "send_to_pipeline", undefined, modelChoice ? { model: modelChoice.model, provider_id: modelChoice.provider_id } : undefined);
            invalidateWork();
            toast.success(tr(`${item.key} entered the pipeline: AI started refinement.`, `${item.key} entrou na esteira: a IA começou o refinamento.`));
          } catch (error) {
            toast.error(refusalText(error));
          } finally {
            setBusy(false);
          }
        }}
      >
        {tr("Send to pipeline", "Enviar para a esteira")}
      </Button>
      <span className="flex w-full items-center justify-end gap-2 text-xs text-muted">
        {tr("refine with", "refinar com")}{" "}
        <ModelPicker compact area="engineering" protocol="openai" teamId={item.team_id} value={modelChoice} onChange={setModelChoice} label={tr("Refinement model", "Modelo do refinamento")} defaultLabel={tr("Team default model", "Modelo padrão do time")} />
      </span>
    </section>
  );
}

/** Sprint of the item: open sprints of the team, or the backlog. */
function SprintPicker({ item }: { item: WorkItemDetail }) {
  const { tr } = useI18n();
  const toast = useToast();
  const teamId = item.team_id;
  const sprints = useQuery({ queryKey: ["work", "sprints", String(teamId)], queryFn: ({ signal }) => work.sprints(teamId ?? 0, signal), enabled: teamId !== null && teamId !== undefined, retry: false });
  if (sprints.error || !teamId) return <span className="text-[13px] text-subtle">—</span>;
  const open = (sprints.data ?? []).filter((sp) => sp.state !== "closed" || String(sp.id) === String(item.sprint_id));
  return (
    <select
      aria-label="Sprint"
      value={item.sprint_id === null || item.sprint_id === undefined ? "" : String(item.sprint_id)}
      onChange={async (e) => {
        // Read before awaiting: the controlled select re-renders while the save runs.
        const chosen = e.target.value;
        try {
          const target = open.find((sp) => String(sp.id) === chosen)?.id ?? null;
          await saveItem(item, { sprint_id: target });
          toast.success(chosen ? tr(`${item.key} added to sprint.`, `${item.key} entrou na sprint.`) : tr(`${item.key} moved back to backlog.`, `${item.key} voltou para o backlog.`));
        } catch (error) {
          toast.error(refusalText(error));
        }
      }}
      className="h-7 max-w-full rounded border border-transparent bg-transparent px-1 text-[13px] hover:border-border-soft focus:border-primary focus:outline-none"
    >
      <option value="">{tr("Backlog (no sprint)", "Backlog (sem sprint)")}</option>
      {open.map((sp) => (
        <option key={String(sp.id)} value={String(sp.id)}>
          {sp.name}
          {sp.state === "active" ? tr(" · active", " · ativa") : sp.state === "closed" ? tr(" · completed", " · concluída") : ""}
        </option>
      ))}
    </select>
  );
}

/* ---------- Small editors ---------- */

function TitleEditor({ value, onSave }: { value: string; onSave: (title: string) => void }) {
  const { tr } = useI18n();
  const [editing, setEditing] = useState(false);
  if (!editing)
    return (
      <h1>
        <button type="button" onClick={() => setEditing(true)} className="-mx-1 rounded px-1 text-left text-2xl leading-tight font-black hover:bg-hover" title={tr("Edit title", "Editar título")}>
          {value}
        </button>
      </h1>
    );
  return (
    <input
      // biome-ignore lint/a11y/noAutofocus: the field replaces the title the person just clicked.
      autoFocus
      defaultValue={value}
      aria-label={tr("Title", "Título")}
      maxLength={255}
      className="w-full rounded border border-primary bg-surface px-1 text-2xl leading-tight font-black outline-none"
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") setEditing(false);
      }}
      onBlur={(e) => {
        const next = e.currentTarget.value.trim();
        setEditing(false);
        if (next && next !== value) onSave(next);
      }}
    />
  );
}

function DescriptionEditor({ value, onSave }: { value: string; onSave: (text: string) => Promise<void> }) {
  const { t, tr } = useI18n();
  const people = usePeople();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  const [busy, setBusy] = useState(false);
  if (!editing)
    return (
      <section aria-label={tr("Description", "Descrição")} className="group pt-4">
        <div className="flex items-center gap-2 pb-1">
          <h2 className="text-sm font-extrabold text-fg">{tr("Description", "Descrição")}</h2>
          <Button
            size="sm"
            variant="ghost"
            className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
            onClick={() => {
              setText(value);
              setEditing(true);
            }}
          >
            {t("common.edit")}
          </Button>
        </div>
        {value.trim() ? (
          <Markdown source={value} />
        ) : (
          <button type="button" onClick={() => setEditing(true)} className="w-full rounded-md border border-dashed border-border px-3 py-3 text-left text-[13px] text-subtle hover:bg-hover">
            {tr("Add a description…", "Adicione uma descrição…")}
          </button>
        )}
      </section>
    );
  return (
    <section aria-label={tr("Description", "Descrição")} className="space-y-2 pt-4">
      <MentionTextarea value={text} onChange={setText} people={people} rows={10} aria-label={tr("Description", "Descrição")} placeholder={tr("Markdown. Use @ to mention someone.", "Markdown. @ menciona alguém.")} onSubmit={() => undefined} />
      <div className="flex gap-2">
        <Button
          size="sm"
          variant="solid"
          busy={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await onSave(text);
              setEditing(false);
            } finally {
              setBusy(false);
            }
          }}
        >
          {t("common.save")}
        </Button>
        <Button size="sm" onClick={() => setEditing(false)}>
          {t("common.cancel")}
        </Button>
      </div>
    </section>
  );
}

/* ---------- Links, children, attachments ---------- */

function LinksSection({ item, index }: { item: WorkItemDetail; index: SchemaIndex }) {
  const { tr } = useI18n();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState<string | null>(null);
  const types = index.schema.link_types ?? [];
  const options = types.flatMap((tItem) => [
    { id: `${tItem.key}:outward`, label: tItem.outward, type: tItem.key, direction: "outward" as const },
    ...(tItem.inward !== tItem.outward ? [{ id: `${tItem.key}:inward`, label: tItem.inward, type: tItem.key, direction: "inward" as const }] : []),
  ]);
  const links = item.links ?? [];
  const label = (typeKey: string, direction: "outward" | "inward") => {
    const tItem = types.find((x) => x.key === typeKey);
    return tItem ? (direction === "outward" ? tItem.outward : tItem.inward) : tr("related to", "relacionado a");
  };
  const groups = new Map<string, typeof links>();
  for (const link of links) {
    const l = link.label ?? label(link.type, link.direction);
    groups.set(l, [...(groups.get(l) ?? []), link]);
  }
  const selected = options.find((o) => o.id === choice);
  return (
    <section aria-label={tr("Linked items", "Itens vinculados")} className="pt-6">
      <div className="flex items-center gap-2 pb-1">
        <h2 className="text-sm font-extrabold text-fg">{tr("Linked items", "Itens vinculados")}</h2>
        <Popover
          open={open}
          onOpenChange={(next) => {
            setOpen(next);
            if (next) setChoice(options[0]?.id ?? null);
          }}
        >
          <PopoverTrigger className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-bold text-primary-fg hover:bg-hover" disabled={!options.length}>
            <Link2 className="size-3.5" aria-hidden="true" /> {tr("Link", "Vincular")}
          </PopoverTrigger>
          <PopoverContent className="w-96 p-0">
            <div className="flex flex-wrap gap-1 border-b border-border-soft p-2">
              {options.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  aria-pressed={choice === o.id}
                  onClick={() => setChoice(o.id)}
                  className={cn("h-7 rounded-md border px-2 text-xs font-semibold", choice === o.id ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft text-muted hover:bg-hover")}
                >
                  {o.label}
                </button>
              ))}
            </div>
            <ItemSearch
              index={index}
              exclude={[item.key, ...links.map((l) => l.key)]}
              placeholder={selected ? `${item.key} ${selected.label}…` : tr("Search item…", "Buscar item…")}
              onPick={async (target) => {
                if (!selected) return;
                setOpen(false);
                try {
                  await work.link(item.key, { type: selected.type, direction: selected.direction, target_key: target.key });
                  invalidateWork();
                  toast.success(`${item.key} ${selected.label} ${target.key}.`);
                } catch (error) {
                  toast.error(refusalText(error));
                }
              }}
            />
          </PopoverContent>
        </Popover>
      </div>
      {links.length ? (
        [...groups.entries()].map(([l, list]) => (
          <div key={l} className="py-1">
            <p className="text-xs font-bold text-muted">{l}</p>
            {list.map((link) => (
              <div key={String(link.id)} className="group flex h-8 items-center gap-2 rounded px-1 text-[13px] hover:bg-hover">
                <TypeIcon type={index.type(link.type_key)} />
                <Link to={`/itens/${encodeURIComponent(link.key)}`} className={cn("font-mono text-xs text-muted hover:underline", isClosed(index.status(link.status)) && "line-through")}>
                  {link.key}
                </Link>
                <span className="min-w-0 flex-1 truncate">{link.title}</span>
                {link.status !== undefined && <StatusPill status={index.status(link.status)} fallback={link.status} />}
                <IconButton
                  label={tr("Remove link", "Remover vínculo")}
                  className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                  onClick={async () => {
                    try {
                      await work.unlink(link.id);
                      invalidateWork();
                    } catch (error) {
                      toast.error(refusalText(error));
                    }
                  }}
                >
                  <X className="size-3.5" aria-hidden="true" />
                </IconButton>
              </div>
            ))}
          </div>
        ))
      ) : (
        <p className="py-1 text-[13px] text-subtle">{tr('Use "Link" to mark blockers and dependencies.', "Use “Vincular” para marcar bloqueios e dependências.")}</p>
      )}
    </section>
  );
}

function ChildrenSection({ item, index }: { item: WorkItemDetail; index: SchemaIndex }) {
  const { tr } = useI18n();
  const { nameOf, avatarOf } = useSession();
  const children = item.children ?? [];
  const done = children.filter((c) => index.status(c.status)?.category === "done").length;
  const level = index.type(item.type)?.level ?? 0;
  const title = level <= 0 ? tr("Subtasks", "Subtarefas") : tr("Child items", "Itens filhos");
  if (level < 0) return null;
  return (
    <section aria-label={title} className="pt-6">
      <div className="flex items-center gap-3 pb-1">
        <h2 className="text-sm font-extrabold text-fg">{title}</h2>
        {children.length > 0 && (
          <>
            <span className="h-1.5 w-32 overflow-hidden rounded-full bg-gray-soft" role="progressbar" aria-valuemin={0} aria-valuemax={children.length} aria-valuenow={done} aria-label={tr(`${done} of ${children.length} done`, `${done} de ${children.length} concluídos`)}>
              <span className="block h-full rounded-full bg-green" style={{ width: `${(done / children.length) * 100}%` }} />
            </span>
            <span className="font-mono text-xs text-subtle">
              {done}/{children.length}
            </span>
          </>
        )}
      </div>
      <div className="rounded-lg border border-border-soft bg-surface">
        {children.map((child) => (
          <div key={child.key} className="flex h-9 items-center gap-2 border-b border-border-soft/70 px-2 text-[13px]">
            <TypeIcon type={index.type(child.type)} />
            <Link to={`/itens/${encodeURIComponent(child.key)}`} className="w-24 shrink-0 font-mono text-xs text-muted hover:underline">
              {child.key}
            </Link>
            <Link to={`/itens/${encodeURIComponent(child.key)}`} className="min-w-0 flex-1 truncate hover:text-primary-fg">
              {child.title}
            </Link>
            <StatusMenu item={child} index={index} />
            {child.assignee ? (
              <Avatar name={child.assignee_person?.display_name ?? nameOf(child.assignee)} subject={child.assignee} src={child.assignee_person?.avatar_url ?? avatarOf(child.assignee)} size={20} />
            ) : (
              <span className="size-5 rounded-full border border-dashed border-border" title={tr("Unassigned", "Sem responsável")} />
            )}
          </div>
        ))}
        {item.team_id !== undefined && item.team_id !== null && <QuickCreate teamId={item.team_id} index={index} parent={item} className="px-2 py-1" />}
      </div>
    </section>
  );
}

function AttachmentsSection({ item }: { item: WorkItemDetail }) {
  const { locale, tr } = useI18n();
  const toast = useToast();
  const { nameOf } = useSession();
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const upload = async (file: File) => {
    setBusy(true);
    try {
      await work.attach(item.key, file);
      invalidateWork();
      toast.success(tr(`${file.name} attached.`, `${file.name} anexado.`));
    } catch (error) {
      toast.error(`${file.name}: ${refusalText(error)}`);
    } finally {
      setBusy(false);
    }
  };
  const drop = {
    onDragOver: (e: DragEvent) => {
      e.preventDefault();
      setOver(true);
    },
    onDragLeave: () => setOver(false),
    onDrop: (e: DragEvent) => {
      e.preventDefault();
      setOver(false);
      for (const file of e.dataTransfer.files) void upload(file);
    },
  };
  const files = item.attachments ?? [];
  return (
    <section aria-label={tr("Attachments", "Anexos")} className={cn("mt-6 rounded-lg", over && "ring-2 ring-primary")} {...drop}>
      <div className="flex items-center gap-2 pb-1">
        <h2 className="text-sm font-extrabold text-fg">{tr("Attachments", "Anexos")}</h2>
        <label className={cn("inline-flex h-7 cursor-pointer items-center gap-1 rounded-md px-2 text-xs font-bold text-primary-fg hover:bg-hover focus-within:outline-2 focus-within:outline-primary", busy && "opacity-60")}>
          <Paperclip className="size-3.5" aria-hidden="true" /> {busy ? tr("Uploading…", "Enviando…") : tr("Attach", "Anexar")}
          <input
            type="file"
            multiple
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              for (const file of e.target.files ?? []) void upload(file);
              e.target.value = "";
            }}
          />
        </label>
      </div>
      {files.length ? (
        <ul className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          {files.map((file) => (
            <li key={String(file.id)}>
              <a href={work.attachmentUrl(file.id)} className="flex items-center gap-2 rounded-lg border border-border-soft bg-surface px-2.5 py-2 text-[13px] hover:border-primary/50" download={file.filename}>
                <FileText className="size-4 shrink-0 text-muted" aria-hidden="true" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold">{file.filename}</span>
                  <span className="block truncate text-xs text-subtle">
                    {file.size ? `${Math.max(1, Math.round(file.size / 1024)).toLocaleString(locale)} KB · ` : ""}
                    {file.uploaded_by ? `${file.uploaded_by_person?.display_name ?? nameOf(file.uploaded_by)} · ` : ""}
                    {formatRelative(file.created_at)}
                  </span>
                </span>
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <p className="rounded-md border border-dashed border-border px-3 py-3 text-[13px] text-subtle">{tr('Drag files here or use "Attach".', "Arraste arquivos para cá ou use “Anexar”.")}</p>
      )}
    </section>
  );
}

/* ---------- Conflict (409) ---------- */

function ConflictDialog({ state, index, onClose }: { state: ConflictState; index: SchemaIndex; onClose: () => void }) {
  const { tr } = useI18n();
  const toast = useToast();
  const { nameOf } = useSession();
  const [busy, setBusy] = useState(false);
  const fields = index.schema.fields ?? [];
  const show = (path: string, value: unknown) => {
    if (value === null || value === undefined || value === "") return tr("empty", "vazio");
    if (path.startsWith("fields.")) {
      const def = fields.find((f) => f.key === path.slice(7));
      return def ? fieldText(def, value, nameOf) : String(value);
    }
    if (path === "assignee" || path === "reporter") return nameOf(String(value));
    if (path === "priority") return index.priorityName(Number(value));
    if (path === "description_md") return `${String(value).slice(0, 80)}${String(value).length > 80 ? "…" : ""}`;
    return Array.isArray(value) ? value.join(", ") : String(value);
  };
  const nativeLabels: Record<string, string> = {
    title: tr("Title", "Título"),
    description_md: tr("Description", "Descrição"),
    assignee: tr("Assignee", "Responsável"),
    priority: tr("Priority", "Prioridade"),
    estimate: tr("Points", "Pontos"),
    labels: tr("Labels", "Categorias"),
    due_date: tr("Due date", "Entrega"),
    start_date: tr("Start date", "Início"),
    parent_key: tr("Parent", "Pai"),
    flagged: tr("Flagged", "Sinalizado"),
  };
  const label = (path: string) => (path.startsWith("fields.") ? (fields.find((f) => f.key === path.slice(7))?.label ?? path.slice(7)) : nativeLabels[path] ?? path);
  return (
    <Dialog
      open
      size="md"
      title={tr("This item changed while you were editing", "Este item mudou enquanto você editava")}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {tr("Reload and discard mine", "Recarregar e descartar a minha")}
          </Button>
          <Button
            variant="solid"
            busy={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await work.patch(state.key, state.latest.version, state.patch);
                invalidateWork();
                toast.success(tr("Merged: your change was applied on top of the current version.", "Mesclado: a sua mudança foi aplicada sobre a versão atual."));
                onClose();
              } catch (error) {
                toast.error(refusalText(error));
                setBusy(false);
              }
            }}
          >
            {tr("Merge and keep mine", "Mesclar e manter a minha")}
          </Button>
        </>
      }
    >
      <p className="text-[13px] text-muted">
        {tr("Someone else saved version", "Alguém salvou a versão")} <span className="font-mono">v{state.latest.version}</span>{" "}
        {tr("with changes to the same fields.", "com mudanças nos mesmos campos.")}
      </p>
      <table className="mt-3 w-full text-[13px]">
        <thead>
          <tr className="text-left text-xs font-bold text-muted">
            <th className="py-1">{tr("Field", "Campo")}</th>
            <th className="py-1">{tr("Current", "Agora")}</th>
            <th className="py-1">{tr("Yours", "A sua")}</th>
          </tr>
        </thead>
        <tbody>
          {state.conflicts.map((c) => (
            <tr key={c.path} className="border-t border-border-soft">
              <td className="py-1.5 pr-2 font-semibold">{label(c.path)}</td>
              <td className="py-1.5 pr-2">{show(c.path, c.latest)}</td>
              <td className="py-1.5 font-semibold text-primary-fg">{show(c.path, c.mine)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Dialog>
  );
}

/* ---------- Page ---------- */

const CHAT_WIDTH = 400;
const CHAT_WIDE = 760;

function clampChat(width: number): number {
  const most = typeof window === "undefined" ? 960 : Math.max(CHAT_WIDTH, Math.min(960, Math.round(window.innerWidth * 0.62)));
  return Math.round(Math.min(most, Math.max(340, width)));
}

export function ItemPage() {
  const { t, tr } = useI18n();
  const contactOrg = useContactConfig();
  const { key = "" } = useParams();
  const toast = useToast();
  const { me, teamById, nameOf, avatarOf } = useSession();
  const detail = useQuery({ queryKey: workKeys.item(key), queryFn: ({ signal }) => work.get(key, signal), retry: false, refetchInterval: 15_000 });
  const item = detail.data;
  const schema = useWorkSchema(item?.team_id);
  const index = useMemo(() => (schema.data ? indexSchema(schema.data) : null), [schema.data]);
  const [conflict, setConflict] = useState<ConflictState | null>(null);
  useTitle(item ? `${item.key} · ${item.title}` : key);
  // The item's conversation with its AI (ADR 0008), live while the page is open.
  const conversation = useConversation(item?.pipeline ? key : null);
  const [focus, setFocus] = useState<DocFocus | null>(null);
  const [panel, setPanel] = useState(() => readStored("item.panel") ?? "conversa");
  const choosePanel = (value: string) => {
    setPanel(value);
    writeStored("item.panel", value);
  };
  // The chat's width on large screens: dragged at its left edge or toggled by "Expandir", kept per viewer
  // and clamped on read (OpenHands' resizable panels do the same with a drag shield over the page).
  const [chatWidth, setChatWidth] = useState(() => clampChat(Number(readStored("item.chatWidth")) || CHAT_WIDTH));
  const wide = chatWidth > CHAT_WIDTH + 40;
  const resize = (width: number) => {
    const value = clampChat(width);
    setChatWidth(value);
    writeStored("item.chatWidth", String(value));
  };
  const startResize = (event: ReactMouseEvent) => {
    event.preventDefault();
    const shield = document.createElement("div");
    Object.assign(shield.style, { position: "fixed", inset: "0", zIndex: "200", cursor: "col-resize" });
    document.body.appendChild(shield);
    let last = chatWidth;
    const move = (e: MouseEvent) => {
      last = clampChat(window.innerWidth - e.clientX);
      setChatWidth(last);
    };
    const up = () => {
      shield.remove();
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      resize(last);
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  };
  const chatDock = useChatDock();
  const docked = Boolean(item?.pipeline) && chatDock.dock.key === key && chatDock.dock.view === "chat" && !chatDock.dock.minimized;
  // Phones: the floating "Conversa com a IA" button hides while the panel is on screen, so it never
  // covers the composer's send button.
  const [panelEl, setPanelEl] = useState<HTMLElement | null>(null);
  const [panelInView, setPanelInView] = useState(false);
  useEffect(() => {
    if (!panelEl || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setPanelInView(entry.isIntersecting), { threshold: 0.1 });
    observer.observe(panelEl);
    return () => observer.disconnect();
  }, [panelEl]);
  const active = conversation.snapshot?.active;
  const liveKind = active?.document_kind ?? (active?.kind === "refinement" ? "spec" : active?.kind === "execution" ? "plan" : null);
  const live = active && liveKind && active.live_document ? { kind: liveKind, text: active.live_document } : null;
  const openDocument = (kind: DocumentKind, version: number) => {
    setFocus({ kind, version, nonce: Date.now() });
    window.requestAnimationFrame(() => document.getElementById(`doc-${kind}`)?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };

  const team = teamById(item?.team_id);
  const parentKey = item?.parent?.key ?? item?.parent_key ?? null;
  const parentItem = useQuery({ queryKey: workKeys.item(parentKey ?? ""), queryFn: ({ signal }) => work.get(parentKey ?? "", signal), enabled: Boolean(parentKey), retry: false, staleTime: 60_000 });
  const parent = parentKey ? { key: parentKey, title: parentItem.data?.title ?? item?.parent?.title ?? parentKey, type: parentItem.data?.type } : null;
  const crumbs = (
    <span className="flex min-w-0 items-center gap-1.5 text-[13px] text-muted">
      <Link to={team ? `/trabalho/${encodeURIComponent(String(team.id))}/quadro` : "/trabalho"} className="shrink-0 font-semibold hover:text-fg">
        {team ? team.name : t("nav.work")}
      </Link>
      {parent && (
        <>
          <ChevronRight className="size-3.5 shrink-0" aria-hidden="true" />
          <Link to={`/itens/${encodeURIComponent(parent.key)}`} className="shrink-0 font-mono text-xs hover:text-fg" title={parent.title}>
            {parent.key}
          </Link>
        </>
      )}
      <ChevronRight className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="shrink-0 font-mono text-xs text-fg">{key}</span>
    </span>
  );

  if (!item || !index) {
    return (
      <>
        <PageHeader title="" titleTag="p" crumbs={crumbs} />
        <div className="px-6 py-6">
          {detail.error instanceof ApiError && detail.error.status === 404 ? (
            <EmptyState
              title={tr("Item not found", "Item não encontrado")}
              message={tr("It does not exist or belongs to a team you cannot view.", "Ele não existe ou é de um time que você não vê.")}
              action={
                <Link to="/trabalho" className="font-bold text-primary-fg">
                  {tr("Back to Work", "Voltar ao Trabalho")}
                </Link>
              }
            />
          ) : detail.error || schema.error ? (
            <ErrorBox error={detail.error ?? schema.error} onRetry={() => void detail.refetch()} />
          ) : (
            <LoadingRows rows={10} />
          )}
        </div>
      </>
    );
  }

  const type = index.type(item.type);
  const save = async (patch: ItemPatch) => {
    try {
      await saveItem(item, patch, { onConflict: setConflict, onMerged: () => toast.info(tr("Someone else changed other fields: merged with your edit.", "Outra pessoa mudou outros campos: mesclei com a sua edição.")) });
    } catch (error) {
      toast.error(refusalText(error));
    }
  };
  const watch = async () => {
    try {
      await work.watch(item.key, !item.watching);
      invalidateWork();
      toast.success(item.watching ? tr("You are no longer watching this item.", "Você não observa mais este item.") : tr("You will receive updates for this item.", "Você vai receber as novidades deste item."));
    } catch (error) {
      toast.error(refusalText(error));
    }
  };
  const fields = index.fieldsFor(item.type);
  const required = new Set(index.requiredFor(item.type, item.status).map((f) => f.key));
  const pending = conflict ? new Set(conflict.conflicts.map((c) => c.path)) : null;
  const reporter = item.reporter;

  return (
    <>
      <PageHeader
        title={<span className="hidden font-semibold text-muted md:inline">{item.title}</span>}
        titleTag="p"
        crumbs={crumbs}
        actions={
          <>
            <Button size="sm" variant={item.watching ? "outline" : "ghost"} onClick={() => void watch()} icon={item.watching ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}>
              <span className="hidden sm:inline">{item.watching ? tr("Unwatch", "Deixar de observar") : tr("Watch", "Observar")}</span>
              {(item.watchers?.length ?? 0) > 0 && <span className="font-mono text-xs text-subtle">{item.watchers?.length}</span>}
            </Button>
            <IconButton
              label={tr("Copy link", "Copiar link")}
              onClick={() =>
                navigator.clipboard?.writeText(`${window.location.origin}/kubbi/app/itens/${encodeURIComponent(item.key)}`).then(
                  () => toast.success(tr("Link copied.", "Link copiado.")),
                  () => toast.error(tr("Could not copy the link.", "Não foi possível copiar o link.")),
                )
              }
            >
              <Link2 className="size-4" aria-hidden="true" />
            </IconButton>
          </>
        }
      />
      <div
        className={cn("grid grid-cols-1 min-h-0 flex-1", item.pipeline ? "lg:grid-cols-[minmax(0,1fr)_var(--chat-w)]" : "lg:grid-cols-[minmax(0,1fr)_340px]")}
        style={item.pipeline ? ({ "--chat-w": `${chatWidth}px` } as CSSProperties) : undefined}
      >
        <div className="min-w-0 px-4 md:px-8">
          <div className="mx-auto w-full max-w-[860px] pt-6 pb-16">
            <p className="flex items-center gap-2 pb-1 text-[13px] font-bold text-muted">
              <TypeIcon type={type} /> {type?.name ?? "Item"}
              <span className="font-mono">{item.key}</span>
              {item.pipeline && <Badge tone="blue">{tr("in AI pipeline", "na esteira de IA")}</Badge>}
              {item.flagged && <Badge tone="yellow">{tr("flagged", "sinalizado")}</Badge>}
            </p>
            <TitleEditor value={item.title} onSave={(title) => void save({ title })} />
            {item.origin && (
              <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
                <SourceMark kind={item.origin.kind} className="size-4" />
                {tr("Alert from", "Alerta de")} <span className="font-bold text-fg">{item.origin.name}</span>
                {item.origin.severity && (
                  <Badge tone={["critical", "fatal", "high", "crítica", "alta"].includes(item.origin.severity.toLowerCase()) ? "critical" : "gray"}>
                    {tr("severity", "severidade")} {item.origin.severity}
                  </Badge>
                )}
                {item.origin.status && (
                  <Badge tone={item.origin.status === "closed" ? "green" : "outline"}>
                    {tr("at source", "na origem")}: {item.origin.status}
                  </Badge>
                )}
                {item.origin.detected_at && (
                  <span>
                    {tr("detected", "detectado")} <RelativeTime value={item.origin.detected_at} />
                  </span>
                )}
                {item.origin.url && safeHref(item.origin.url) && (
                  <a href={safeHref(item.origin.url) ?? undefined} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-bold text-primary-fg hover:underline">
                    {tr("Open in source console", "Abrir no console de origem")} <ExternalLink className="size-3" aria-hidden="true" />
                  </a>
                )}
              </p>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <StatusMenu item={item} index={index} transitions={item.transitions} size="md" />
              {item.sla && <SlaBadge sla={item.sla} />}
            </div>
            <DescriptionEditor value={item.description_md ?? ""} onSave={(description_md) => save({ description_md })} />
            {item.pipeline ? (
              <PipelineBlock itemKey={item.key} live={live} focus={focus} />
            ) : (
              type?.pipeline && <SendToPipeline item={item} />
            )}
            <ChildrenSection item={item} index={index} />
            <LinksSection item={item} index={index} />
            <AttachmentsSection item={item} />
            <Activity item={item} index={index} pipeline={Boolean(item.pipeline)} />
          </div>
        </div>
        {item.pipeline && !panelInView && !(chatDock.dock.key || chatDock.dock.view === "history") && (
          // Small screens: the panel sits after the whole item; a pill jumps to it.
          <button
            type="button"
            onClick={() => {
              choosePanel("conversa");
              document.getElementById("item-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
            className="fixed right-4 bottom-4 z-30 inline-flex items-center gap-1.5 rounded-pill bg-primary-fill px-4 py-2.5 text-[13px] font-bold text-white shadow-lg lg:hidden"
          >
            <MessagesSquare className="size-4" aria-hidden="true" />
            {tr("AI conversation", "Conversa com a IA")}
            {active && <span className="size-1.5 animate-pulse rounded-full bg-white" aria-hidden="true" />}
          </button>
        )}
        <aside
          id="item-panel"
          ref={setPanelEl}
          aria-label={item.pipeline ? tr("AI conversation and item details", "Conversa e detalhes do item") : tr("Item properties", "Propriedades do item")}
          className={cn(
            "border-l border-border-soft bg-surface lg:sticky lg:top-14 lg:h-[calc(100dvh-56px)]",
            item.pipeline ? "relative flex h-[80dvh] flex-col" : "px-4 py-4 lg:overflow-y-auto",
          )}
        >
          {item.pipeline && (
            // A mouse-only grip (hidden from assistive tech): "Expand" does the same by keyboard.
            <div aria-hidden="true" title={tr("Drag to resize (double-click to toggle)", "Arraste para mudar a largura (duplo clique alterna)")} onMouseDown={startResize} onDoubleClick={() => resize(wide ? CHAT_WIDTH : CHAT_WIDE)} className="absolute inset-y-0 -left-1 z-10 hidden w-2 cursor-col-resize hover:bg-primary/30 lg:block" />
          )}
          <Tabs value={item.pipeline ? panel : "detalhes"} onValueChange={choosePanel} className={cn(item.pipeline && "flex min-h-0 flex-1 flex-col")}>
          {item.pipeline && (
            <TabsList aria-label={tr("Item panel", "Painel do item")} className="shrink-0 px-2">
              <TabsTrigger value="conversa">
                <MessagesSquare className="size-3.5" aria-hidden="true" />
                {tr("AI conversation", "Conversa com a IA")}
                {active && (
                  <>
                    <span className="size-1.5 animate-pulse rounded-full bg-primary" aria-hidden="true" />
                    <span className="sr-only">{tr("(AI working)", "(IA trabalhando)")}</span>
                  </>
                )}
                {!!conversation.snapshot?.queue.length && <span className="rounded-full bg-gray-soft px-1.5 font-mono text-[11px]">{conversation.snapshot.queue.length}</span>}
              </TabsTrigger>
              <TabsTrigger value="detalhes">
                <SlidersHorizontal className="size-3.5" aria-hidden="true" />
                {tr("Details", "Detalhes")}
              </TabsTrigger>
              <span className="ml-auto flex items-center gap-0.5 self-center">
                <span className="hidden lg:contents">
                  <IconButton label={wide ? tr("Shrink conversation", "Reduzir a conversa") : tr("Expand conversation", "Expandir a conversa")} onClick={() => resize(wide ? CHAT_WIDTH : CHAT_WIDE)}>
                    {wide ? <Minimize2 className="size-4" aria-hidden="true" /> : <Maximize2 className="size-4" aria-hidden="true" />}
                  </IconButton>
                </span>
                <IconButton label={tr("Detach: conversation stays open when switching pages", "Desanexar: a conversa fica aberta ao trocar de página")} onClick={() => chatDock.open(item.key)}>
                  <PictureInPicture2 className="size-4" aria-hidden="true" />
                </IconButton>
                <IconButton label={tr("Open in another window", "Abrir em outra janela")} onClick={() => popOut(item.key)}>
                  <ExternalLink className="size-4" aria-hidden="true" />
                </IconButton>
              </span>
            </TabsList>
          )}
          {item.pipeline && (
            <TabsContent value="conversa" forceMount className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden">
              {docked ? (
                <div className="m-4 space-y-2 rounded-xl border border-dashed border-border p-4 text-[13px]">
                  <p className="flex items-center gap-2 font-bold">
                    <PictureInPicture2 className="size-4 text-primary-fg" aria-hidden="true" /> {tr("The conversation is in the floating window", "A conversa está na janela flutuante")}
                  </p>
                  <p className="text-xs text-muted">{tr("It stays open when you switch pages.", "Ela continua aberta quando você troca de página.")}</p>
                  <Button size="sm" onClick={() => chatDock.close()}>
                    {tr("Bring back here", "Trazer de volta para cá")}
                  </Button>
                </div>
              ) : (
                <ConversationPanel
                  itemKey={item.key}
                  teamId={item.team_id}
                  snapshot={conversation.snapshot}
                  connection={conversation.connection}
                  error={conversation.error}
                  onOpenDocument={openDocument}
                />
              )}
            </TabsContent>
          )}
          <TabsContent value="detalhes" className={cn(item.pipeline && "min-h-0 flex-1 overflow-y-auto px-4 py-4")}>
          <PropertySection title={tr("Details", "Detalhes")} first>
            <PropertyRow label="Status">
              <StatusMenu item={item} index={index} transitions={item.transitions} />
            </PropertyRow>
            {item.sla && (
              <PropertyRow label="SLA">
                <SlaBadge sla={item.sla} />
              </PropertyRow>
            )}
            <PropertyRow label={tr("Assignee", "Responsável")}>
              <PersonPicker label={tr("Assignee", "Responsável")} value={item.assignee} teamId={item.team_id} onChange={(assignee) => void save({ assignee })} />
              {item.assignee !== me.subject && (
                <button type="button" onClick={() => void save({ assignee: me.subject })} className="ml-auto shrink-0 text-xs font-bold text-primary-fg hover:underline">
                  {tr("Assign to me", "Atribuir a mim")}
                </button>
              )}
            </PropertyRow>
            {item.assignee && item.assignee !== me.subject && (contactOrg.data?.slack_team_id || contactOrg.data?.google_chat_enabled) && (
              <PropertyRow label={tr("Message", "Conversar")}>
                <ContactButtons compact subject={item.assignee} name={item.assignee_person?.display_name ?? nameOf(item.assignee)} contact={item.assignee_person?.contact} />
              </PropertyRow>
            )}
            <PropertyRow label={tr("Reporter", "Relator")}>
              {reporter ? (
                <PersonHoverCard
                  subject={reporter}
                  name={item.reporter_person?.display_name ?? nameOf(reporter)}
                  avatarUrl={item.reporter_person?.avatar_url ?? avatarOf(reporter)}
                  login={item.reporter_person?.github_login}
                  contact={item.reporter_person?.contact}
                >
                  <button type="button" className="flex min-w-0 items-center gap-1.5 rounded hover:underline">
                    <Avatar name={item.reporter_person?.display_name ?? nameOf(reporter)} subject={reporter} src={item.reporter_person?.avatar_url ?? avatarOf(reporter)} size={20} decorative />
                    <span className="truncate">{item.reporter_person?.display_name ?? nameOf(reporter)}</span>
                  </button>
                </PersonHoverCard>
              ) : (
                <span className="text-subtle">—</span>
              )}
            </PropertyRow>
            <PropertyRow label={tr("Priority", "Prioridade")}>
              <PriorityPicker value={item.priority} names={index.schema.priorities} onChange={(priority) => void save({ priority })} />
            </PropertyRow>
            <PropertyRow label={tr("Points", "Pontos")}>
              <FieldEditor field={{ id: "estimate", key: "estimate", label: tr("Points", "Pontos"), kind: "number" }} value={item.estimate} onChange={(v) => void save({ estimate: (v as number | null) ?? null })} />
            </PropertyRow>
            <PropertyRow label={tr("Parent", "Pai")}>
              <ItemPicker
                label={tr("Parent", "Pai")}
                index={index}
                teamId={item.team_id}
                value={parent}
                exclude={[item.key]}
                accept={(candidate) => (index.type(candidate.type)?.level ?? 0) > (type?.level ?? 0)}
                onChange={(parent) => void save({ parent_key: parent?.key ?? null })}
              />
            </PropertyRow>
            <PropertyRow label="Sprint">
              <SprintPicker item={item} />
            </PropertyRow>
            <PropertyRow label={tr("Labels", "Categorias")} wrap>
              <TermsEditor label={tr("Labels", "Categorias")} kind="label" teamId={item.team_id} value={item.labels ?? []} onChange={(labels) => void save({ labels })} />
            </PropertyRow>
            <PropertyRow label={tr("Components", "Componentes")} wrap>
              <TermsEditor label={tr("Components", "Componentes")} kind="component" teamId={item.team_id} value={item.components ?? []} onChange={(components) => void save({ components })} />
            </PropertyRow>
            <PropertyRow label={tr("Start date", "Início")}>
              <FieldEditor field={{ id: "start_date", key: "start_date", label: tr("Start date", "Início"), kind: "date" }} value={item.start_date} onChange={(v) => void save({ start_date: (v as string | null) ?? null })} />
            </PropertyRow>
            <PropertyRow label={tr("Due date", "Entrega")}>
              <FieldEditor field={{ id: "due_date", key: "due_date", label: tr("Due date", "Entrega"), kind: "date" }} value={item.due_date} onChange={(v) => void save({ due_date: (v as string | null) ?? null })} />
            </PropertyRow>
            <PropertyRow label={tr("Flagged", "Sinalizado")}>
              <Switch checked={Boolean(item.flagged)} onChange={(flagged) => void save({ flagged })} label={tr("Flagged", "Sinalizado")} />
            </PropertyRow>
          </PropertySection>

          {fields.length > 0 && (
            <PropertySection title={team ? tr(`${team.name} fields`, `Campos de ${team.name}`) : tr("Team fields", "Campos do time")}>
              {fields.map((field) => (
                <PropertyRow key={field.key} label={<span className={cn(pending?.has(`fields.${field.key}`) && "font-bold text-critical-fg")}>{`${field.label}${required.has(field.key) ? " *" : ""}`}</span>} wrap={field.kind === "longtext" || field.kind === "multiselect" || field.kind === "people"}>
                  <FieldEditor field={field} value={item.fields?.[field.key]} teamId={item.team_id} onChange={(value) => void save({ fields: { [field.key]: value } })} />
                </PropertyRow>
              ))}
            </PropertySection>
          )}

          <PropertySection title={tr("Watchers", "Observadores")}>
            <div className="flex flex-wrap items-center gap-1.5 py-1">
              {(item.watchers ?? []).map((w) => (
                <PersonHoverCard key={w.subject} subject={w.subject} name={w.display_name} avatarUrl={w.avatar_url ?? avatarOf(w.subject)} login={w.github_login} contact={w.contact}>
                  <button type="button" aria-label={w.display_name} className="rounded-full">
                    <Avatar name={w.display_name} subject={w.subject} src={w.avatar_url ?? avatarOf(w.subject)} size={24} decorative />
                  </button>
                </PersonHoverCard>
              ))}
              {!(item.watchers ?? []).length && <span className="text-xs text-subtle">{tr("No watchers yet.", "Ninguém observa ainda.")}</span>}
              <Button size="sm" variant="ghost" onClick={() => void watch()} icon={<Plus className="size-3.5" aria-hidden="true" />}>
                {item.watching ? tr("Unwatch", "Sair") : tr("Watch", "Observar")}
              </Button>
            </div>
          </PropertySection>

          <PropertySection title={tr("Record", "Registro")}>
            <PropertyRow label={tr("Created", "Criado")}>
              <RelativeTime value={item.created_at} />
            </PropertyRow>
            <PropertyRow label={tr("Updated", "Atualizado")}>
              <RelativeTime value={item.updated_at} />
            </PropertyRow>
            <PropertyRow label={tr("Version", "Versão")}>
              <span className="font-mono text-xs text-subtle">v{item.version}</span>
            </PropertyRow>
          </PropertySection>
          </TabsContent>
          </Tabs>
        </aside>
      </div>
      {conflict && (
        <ConflictDialog
          state={conflict}
          index={index}
          onClose={() => {
            setConflict(null);
            void detail.refetch();
          }}
        />
      )}
    </>
  );
}
