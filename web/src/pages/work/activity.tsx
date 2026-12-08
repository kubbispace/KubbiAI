import { useQuery } from "@tanstack/react-query";
import { Bot, Pencil, Trash2 } from "lucide-react";
import { type ReactNode, useState } from "react";
import type { Run } from "../../api/types";
import { type ItemChange, type WorkComment, type WorkItemDetail, work } from "../../api/work";
import { CostAmount } from "../../components/CostAmount";
import { Markdown } from "../../components/Markdown";
import { RelativeTime } from "../../components/RelativeTime";
import { MentionTextarea } from "../../components/MentionTextarea";
import { ModelUsed } from "../../components/ModelPicker";
import { Avatar } from "../../components/Person";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { Terminal } from "../../components/Terminal";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { isMissing } from "../../lib/errors";
import { formatDateTime, formatDuration, formatRelative } from "../../lib/format";
import { runKind, runStatus, stageName } from "../../lib/labels";
import { useRuns } from "../../lib/queries";
import { usePeople } from "./fields";
import { fieldText, formatDay, mentionsToMarkdown, type SchemaIndex, workKeys } from "./model";
import { invalidateWork } from "./save";

type View = "tudo" | "comentarios" | "historico" | "ia";

function useChangeText(index: SchemaIndex) {
  const { t, tr } = useI18n();
  const { nameOf, stages } = useSession();
  const fields = index.schema.fields ?? [];
  const nativeLabels: Record<string, string> = {
    title: tr("Title", "Título"),
    description_md: tr("Description", "Descrição"),
    status_id: "Status",
    status: "Status",
    type: tr("Type", "Tipo"),
    assignee: tr("Assignee", "Responsável"),
    reporter: tr("Reporter", "Relator"),
    priority: tr("Priority", "Prioridade"),
    estimate: tr("Points", "Pontos"),
    parent_key: tr("Parent", "Pai"),
    parent: tr("Parent", "Pai"),
    labels: tr("Labels", "Categorias"),
    components: tr("Components", "Componentes"),
    start_date: tr("Start date", "Início"),
    due_date: tr("Due date", "Entrega"),
    flagged: tr("Flagged", "Sinalizado"),
    rank: tr("Position", "Posição"),
    sprint_id: "Sprint",
    stage: tr("Pipeline stage", "Etapa da esteira"),
  };
  const label = (field: string) => {
    const key = field.startsWith("fields.") ? field.slice(7) : field;
    return nativeLabels[field] ?? fields.find((f) => f.key === key)?.label ?? key;
  };
  const value = (field: string, v: unknown): string => {
    if (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) return tr("empty", "vazio");
    const key = field.startsWith("fields.") ? field.slice(7) : field;
    const def = fields.find((f) => f.key === key);
    if (def) return fieldText(def, v, nameOf);
    if (field === "status") return index.status(String(v))?.name ?? String(v);
    if (field === "type") return index.type(String(v))?.name ?? String(v);
    if (field === "stage") return stageName(String(v), stages);
    if (field === "assignee" || field === "reporter") return nameOf(String(v));
    if (field === "priority") return index.priorityName(Number(v));
    if (field === "start_date" || field === "due_date") return formatDay(String(v));
    if (field === "flagged") return v ? t("common.yes").toLowerCase() : t("common.no").toLowerCase();
    if (field === "description_md") return tr("text updated", "texto atualizado");
    if (Array.isArray(v)) return v.join(", ");
    return String(v);
  };
  return { label, value };
}

/* ---------- Comments ---------- */

function CommentEntry({ comment }: { comment: WorkComment }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { me, nameOf, avatarOf } = useSession();
  const people = usePeople();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(comment.body_md);
  const name = comment.author_person?.display_name ?? nameOf(comment.author);
  const mine = comment.author === me.subject && !comment.deleted;
  const save = async () => {
    try {
      await work.editComment(comment.id, text);
      setEditing(false);
      invalidateWork();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    }
  };
  const remove = async () => {
    try {
      await work.deleteComment(comment.id);
      toast.success(tr("Comment deleted.", "Comentário excluído."));
      invalidateWork();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    }
  };
  return (
    <li className="flex gap-3 py-3" id={`comentario-${comment.id}`}>
      <Avatar name={name} subject={comment.author} src={comment.author_person?.avatar_url ?? avatarOf(comment.author)} size={32} decorative />
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-2 text-[13px]">
          <span className="font-bold">{name}</span>
          <RelativeTime value={comment.created_at} />
          {comment.edited_at && <span className="text-xs text-subtle">{tr("(edited)", "(editado)")}</span>}
          {mine && !editing && (
            <span className="ml-auto flex gap-1">
              <Button size="sm" variant="ghost" onClick={() => setEditing(true)} aria-label={tr("Edit comment", "Editar comentário")}>
                <Pencil className="size-3.5" aria-hidden="true" />
              </Button>
              <Button size="sm" variant="danger-ghost" onClick={() => void remove()} aria-label={tr("Delete comment", "Excluir comentário")}>
                <Trash2 className="size-3.5" aria-hidden="true" />
              </Button>
            </span>
          )}
        </p>
        {editing ? (
          <div className="mt-1 space-y-2">
            <MentionTextarea value={text} onChange={setText} people={people} rows={3} aria-label={tr("Edit comment", "Editar comentário")} onSubmit={() => void save()} />
            <div className="flex gap-2">
              <Button size="sm" variant="solid" onClick={() => void save()} disabled={!text.trim()}>
                {t("common.save")}
              </Button>
              <Button size="sm" onClick={() => setEditing(false)}>
                {t("common.cancel")}
              </Button>
            </div>
          </div>
        ) : comment.deleted ? (
          <p className="mt-0.5 text-[13px] text-subtle italic">{tr("Comment deleted.", "Comentário excluído.")}</p>
        ) : (
          <Markdown source={mentionsToMarkdown(comment.body_md)} className="mt-0.5" />
        )}
      </div>
    </li>
  );
}

export function CommentComposer({ itemKey }: { itemKey: string }) {
  const { tr } = useI18n();
  const people = usePeople();
  const { myName, me } = useSession();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    if (!text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await work.comment(itemKey, text.trim());
      setText("");
      invalidateWork();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex gap-3 pt-3">
      <Avatar name={myName} subject={me.subject} src={me.avatar_url} size={32} decorative />
      <div className="min-w-0 flex-1 space-y-2">
        <MentionTextarea value={text} onChange={setText} people={people} rows={3} placeholder={tr("Write a comment… use @ to mention someone (Ctrl+Enter to send)", "Comente… use @ para mencionar alguém (Ctrl+Enter envia)")} aria-label={tr("New comment", "Novo comentário")} onSubmit={() => void submit()} />
        <InlineError error={error} />
        <Button size="sm" variant="primary" busy={busy} disabled={!text.trim()} onClick={() => void submit()}>
          {tr("Comment", "Comentar")}
        </Button>
      </div>
    </div>
  );
}

/* ---------- History ---------- */

interface Batch {
  id: string;
  actor: string;
  actorPerson?: ItemChange["actor_person"];
  source: string;
  at: string;
  changes: ItemChange[];
}

function batches(changes: ItemChange[]): Batch[] {
  const out: Batch[] = [];
  for (const change of [...changes].sort((a, b) => b.at.localeCompare(a.at))) {
    const id = String(change.batch_id ?? `${change.actor}-${change.source}-${change.at.slice(0, 16)}`);
    const last = out[out.length - 1];
    if (last && last.id === id) last.changes.push(change);
    else out.push({ id, actor: change.actor, actorPerson: change.actor_person, source: change.source, at: change.at, changes: [change] });
  }
  return out;
}

function BatchEntry({ batch, index }: { batch: Batch; index: SchemaIndex }) {
  const { tr } = useI18n();
  const { nameOf, avatarOf } = useSession();
  const text = useChangeText(index);
  const sourceLabels: Record<string, string> = {
    api: tr("via API", "pela API"),
    jira: "Jira",
    automation: tr("automation", "automação"),
    agent: tr("AI", "IA"),
    gate: tr("pipeline gate", "gate da esteira"),
    github: "GitHub",
  };
  const agent = batch.actor.startsWith("agent:") || batch.source === "agent";
  const name = batch.actorPerson?.display_name ?? (batch.actor === "system" ? tr("Platform", "Plataforma") : nameOf(batch.actor));
  return (
    <li className="flex gap-3 py-2.5">
      <Avatar name={name} subject={batch.actor} src={batch.actorPerson?.avatar_url ?? avatarOf(batch.actor)} size={24} agent={agent} decorative />
      <div className="min-w-0 flex-1 text-[13px]">
        <p className="flex flex-wrap items-center gap-1.5">
          <span className="font-bold">{name}</span>
          <span className="text-muted">{tr("updated", "alterou")}</span>
          {batch.source !== "ui" && <Badge tone={batch.source === "gate" || batch.source === "agent" ? "blue" : batch.source === "github" ? "violet" : "outline"}>{sourceLabels[batch.source] ?? batch.source}</Badge>}
          <RelativeTime value={batch.at} long className="ml-auto" />
        </p>
        <ul className="mt-1 space-y-0.5">
          {batch.changes.map((change) =>
            change.field === "created" ? (
              <li key={String(change.id)} className="text-muted">
                {tr("created the item", "criou o item")}
              </li>
            ) : (
              <li key={String(change.id)} className="flex flex-wrap items-baseline gap-1.5">
                <span className="w-28 shrink-0 text-xs font-semibold text-muted">{text.label(change.field)}</span>
                {change.added || change.removed ? (
                  <>
                    {(change.added ?? []).length > 0 && <span className="font-semibold text-green-fg">+ {text.value(change.field, change.added)}</span>}
                    {(change.removed ?? []).length > 0 && <span className="text-subtle line-through">− {text.value(change.field, change.removed)}</span>}
                  </>
                ) : (
                  <>
                    <span className="text-subtle line-through">{text.value(change.field, change.old)}</span>
                    <span aria-hidden="true">→</span>
                    <span className="sr-only">{tr("to", "para")}</span>
                    <span className="font-semibold">{text.value(change.field, change.new)}</span>
                  </>
                )}
              </li>
            ),
          )}
        </ul>
      </div>
    </li>
  );
}

/* ---------- AI runs ---------- */

function RunEntry({ run }: { run: Run }) {
  const { tr } = useI18n();
  const [label, tone] = runStatus(run.status);
  return (
    <li className="py-2.5">
      <details className="group">
        <summary className="flex cursor-pointer list-none items-center gap-2 text-[13px]">
          <Bot className="size-4 text-primary-fg" aria-hidden="true" />
          <span className="font-bold">{runKind(run.kind)}</span>
          <Badge tone={tone}>{label}</Badge>
          <span className="font-mono text-xs text-subtle">#{run.id}</span>
          {run.model && <span className="hidden min-w-0 truncate font-mono text-xs text-muted md:inline" title={run.provider_name ?? undefined}>{run.model}</span>}
          <span className="ml-auto flex items-center gap-3 font-mono text-xs text-subtle">
            {run.cost_cents ? <CostAmount costCents={run.cost_cents} /> : null}
            <span>{formatDuration(run.started_at, run.finished_at)}</span>
            <span title={formatDateTime(run.started_at)}>{formatRelative(run.started_at)}</span>
          </span>
        </summary>
        <ModelUsed providerId={run.provider_id} provider={run.provider_name} model={run.model} costCents={run.cost_cents} className="mt-2" />
        <Terminal text={run.output ?? run.error ?? ""} title={tr(`Output of run #${run.id}`, `Saída da execução #${run.id}`)} empty={tr("No output recorded.", "Sem saída registrada.")} className="mt-2 max-h-72" />
      </details>
    </li>
  );
}

/* ---------- Tabs ---------- */

export function Activity({ item, index, pipeline }: { item: WorkItemDetail; index: SchemaIndex; pipeline: boolean }) {
  const { tr } = useI18n();
  const [view, setView] = useState<View>("tudo");
  const comments = useQuery({ queryKey: workKeys.comments(item.key), queryFn: ({ signal }) => work.comments(item.key, signal), retry: false });
  const history = useQuery({ queryKey: workKeys.history(item.key), queryFn: ({ signal }) => work.history(item.key, signal), retry: false });
  const runs = useRuns({ card_key: item.key });
  const runList = pipeline || (runs.data?.length ?? 0) > 0 ? (runs.data ?? []) : [];
  const groups = batches(history.data ?? []);

  type Entry = { at: string; key: string; node: ReactNode };
  const entries: Entry[] = [
    ...(view === "tudo" || view === "comentarios" ? (comments.data ?? []).map((c) => ({ at: c.created_at, key: `c${c.id}`, node: <CommentEntry key={`c${c.id}`} comment={c} /> })) : []),
    ...(view === "tudo" || view === "historico" ? groups.map((b) => ({ at: b.at, key: `h${b.id}`, node: <BatchEntry key={`h${b.id}`} batch={b} index={index} /> })) : []),
    ...(view === "tudo" || view === "ia" ? runList.map((r) => ({ at: r.started_at ?? "", key: `r${r.id}`, node: <RunEntry key={`r${r.id}`} run={r} /> })) : []),
    // Chronological, oldest first, with the composer at the end (as Paperclip and Jira).
  ].sort((a, b) => a.at.localeCompare(b.at));
  const loading = (view !== "ia" && comments.isLoading) || (view !== "comentarios" && history.isLoading);
  const empty: Record<View, string> = {
    tudo: tr("No activity yet.", "Nenhuma atividade ainda."),
    comentarios: tr("No comments yet. Use @ to mention someone.", "Nenhum comentário. Use @ para chamar alguém."),
    historico: isMissing(history.error) ? tr("Field history unavailable in this environment.", "Histórico por campo indisponível neste ambiente.") : tr("No changes recorded.", "Nenhuma mudança registrada."),
    ia: pipeline ? tr("AI has not worked on this item yet.", "A IA ainda não trabalhou neste item.") : tr("This item type does not go through the AI pipeline.", "Este tipo não passa pela esteira de IA."),
  };

  return (
    <section aria-label={tr("Activity", "Atividade")} className="pt-6">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3">
        <h2 className="text-sm font-extrabold">{tr("Activity", "Atividade")}</h2>
        <Tabs value={view} onValueChange={(v) => setView(v as View)} className="min-w-0 max-w-full">
          <TabsList className="border-b-0">
            <TabsTrigger value="tudo">{tr("All", "Tudo")}</TabsTrigger>
            <TabsTrigger value="comentarios">
              {tr("Comments", "Comentários")} {comments.data?.length ? <span className="text-xs text-muted tabular-nums">{comments.data.length}</span> : null}
            </TabsTrigger>
            <TabsTrigger value="historico">{tr("History", "Histórico")}</TabsTrigger>
            <TabsTrigger value="ia">
              {tr("AI runs", "Execuções da IA")} {runList.length ? <span className="text-xs text-muted tabular-nums">{runList.length}</span> : null}
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      {loading ? (
        <LoadingRows rows={3} />
      ) : entries.length ? (
        <ul className="divide-y divide-border-soft">{entries.map((e) => e.node)}</ul>
      ) : (
        <p className="py-4 text-[13px] text-muted">{empty[view]}</p>
      )}
      {(view === "tudo" || view === "comentarios") && <CommentComposer itemKey={item.key} />}
    </section>
  );
}
