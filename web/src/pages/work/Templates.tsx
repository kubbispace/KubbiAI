import { useQuery } from "@tanstack/react-query";
import { CopyPlus, LayoutTemplate, Pencil, Plus, Repeat, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import type { Id } from "../../api/types";
import { type Recurrence, type Schedule, type Template, work } from "../../api/work";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { TermsEditor } from "../../components/TermsEditor";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { tr as trCurrent, useI18n } from "../../i18n";
import { isMissing } from "../../lib/errors";
import { formatDateTime } from "../../lib/format";
import { plural, unavailable } from "../../lib/messages";
import { PriorityPicker, TypeIcon } from "./fields";
import type { SchemaIndex } from "./model";
import { invalidateWork, refusalText } from "./save";

type Tr = (en: string, ptBr: string) => string;

/** Contract weekdays: 0 = Monday … 6 = Sunday. */
const weekdaysList = (tr: Tr = trCurrent) => [
  tr("Monday", "segunda"),
  tr("Tuesday", "terça"),
  tr("Wednesday", "quarta"),
  tr("Thursday", "quinta"),
  tr("Friday", "sexta"),
  tr("Saturday", "sábado"),
  tr("Sunday", "domingo"),
];
const offset = () => -new Date().getTimezoneOffset();

export function scheduleText(s: Schedule): string {
  if (s.every === "daily") return trCurrent(`Every day at ${s.at}`, `Todo dia às ${s.at}`);
  if (s.every === "weekly") {
    const weekdays = weekdaysList();
    const days = (s.weekdays?.length ? s.weekdays : [0]).map((d) => weekdays[d] ?? d);
    return trCurrent(`Every ${days.join(", ")} at ${s.at}`, `Toda ${days.join(", ")} às ${s.at}`);
  }
  return trCurrent(`Day ${s.day ?? 1} of every month at ${s.at}`, `Todo dia ${s.day ?? 1} do mês às ${s.at}`);
}

function TemplateDialog({ teamId, index, template, onClose }: { teamId: Id; index: SchemaIndex; template?: Template; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [name, setName] = useState(template?.name ?? "");
  const [type, setType] = useState(template?.type ?? "story");
  const [title, setTitle] = useState(template?.title ?? "");
  const [description, setDescription] = useState(template?.description_md ?? "");
  const [priority, setPriority] = useState<number | null>(template?.priority ?? 3);
  const [labels, setLabels] = useState<string[]>(template?.labels ?? []);
  const [dueIn, setDueIn] = useState(template?.due_in_days != null ? String(template.due_in_days) : "");
  const [children, setChildren] = useState<string[]>((template?.children ?? []).map((c) => c.title));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const subtask = (index.schema.types ?? []).find((tItem) => tItem.level < 0)?.key ?? "subtask";
  const save = async () => {
    if (!name.trim() || !title.trim()) return;
    setBusy(true);
    setError(null);
    const body = {
      name: name.trim(),
      title: title.trim(),
      description_md: description.trim(),
      priority,
      labels,
      children: children.map((c) => c.trim()).filter(Boolean).map((c) => ({ type: subtask, title: c })),
      due_in_days: dueIn.trim() ? Number(dueIn) : null,
    };
    try {
      if (template) await work.patchTemplate(template.id, template.version ?? 1, body);
      else await work.createTemplate({ team_id: teamId, type, ...body });
      invalidateWork();
      toast.success(template ? tr("Template saved.", "Modelo salvo.") : tr("Template created.", "Modelo criado."));
      onClose();
    } catch (err) {
      setError(new Error(refusalText(err)));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      size="lg"
      title={template ? tr(`Edit ${template.name}`, `Editar ${template.name}`) : tr("New template", "Novo modelo")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!name.trim() || !title.trim()}>
            {tr("Save template", "Salvar modelo")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_180px]">
          <Field label={tr("Template name", "Nome do modelo")}>{(control) => <Input {...control} value={name} maxLength={80} placeholder={tr("e.g. Monthly access review", "Ex.: Revisão mensal de acessos")} onChange={(e) => setName(e.target.value)} />}</Field>
          <Field label={tr("Type", "Tipo")}>
            {(control) => (
              <Select {...control} value={type} onChange={(e) => setType(e.target.value)}>
                {(index.schema.types ?? [])
                  .filter((tItem) => !tItem.archived && tItem.level >= 0)
                  .map((tItem) => (
                    <option key={tItem.key} value={tItem.key}>
                      {tItem.name}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
        </div>
        <Field label={tr("Item title", "Título do item")} hint={tr("Use {data} for the current date in recurring items.", "Use {data} para a data do dia em itens recorrentes.")}>
          {(control) => <Input {...control} value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} />}
        </Field>
        <Field label={tr("Description", "Descrição")} optional>
          {(control) => <Textarea {...control} rows={5} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label={tr("Due in", "Prazo")} optional hint={tr("Days until due", "Dias até a entrega")}>
            {(control) => <Input {...control} inputMode="numeric" value={dueIn} onChange={(e) => setDueIn(e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <div className="flex flex-col gap-1">
            <span className="text-[13px] font-bold">{tr("Priority", "Prioridade")}</span>
            <PriorityPicker value={priority} onChange={setPriority} names={index.priorities} />
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-[13px] font-bold">
              {tr("Labels", "Categorias")} <span className="font-normal text-muted">({t("common.optional")})</span>
            </span>
            <span className="min-h-8 rounded-md border border-border px-1.5 py-1">
              <TermsEditor label={tr("Labels", "Categorias")} kind="label" teamId={teamId} value={labels} onChange={setLabels} />
            </span>
            <span className="text-xs text-muted">{tr("Team labels appear as you type.", "As do time aparecem enquanto você digita.")}</span>
          </div>
        </div>
        <fieldset>
          <legend className="pb-1 text-[13px] font-bold">{tr("Subtasks created together", "Subtarefas criadas junto")}</legend>
          <div className="space-y-1">
            {children.map((c, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: the list is edited by position.
              <div key={i} className="flex items-center gap-2">
                <TypeIcon type={index.type(subtask)} />
                <Input aria-label={tr(`Subtask ${i + 1}`, `Subtarefa ${i + 1}`)} value={c} onChange={(e) => setChildren((list) => list.map((x, j) => (j === i ? e.target.value : x)))} className="h-7" />
                <IconButton label={tr("Remove subtask", "Remover subtarefa")} tone="danger" onClick={() => setChildren((list) => list.filter((_, j) => j !== i))}>
                  <Trash2 className="size-3.5" aria-hidden="true" />
                </IconButton>
              </div>
            ))}
            <Button size="sm" variant="ghost" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setChildren((list) => [...list, ""])}>
              {tr("Subtask", "Subtarefa")}
            </Button>
          </div>
        </fieldset>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function RecurrenceDialog({ templates, recurrence, onClose }: { templates: Template[]; recurrence?: Recurrence; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [template, setTemplate] = useState(String(recurrence?.template_id ?? templates[0]?.id ?? ""));
  const [every, setEvery] = useState<Schedule["every"]>(recurrence?.schedule.every ?? "weekly");
  const [weekday, setWeekday] = useState(recurrence?.schedule.weekdays?.[0] ?? 0);
  const [day, setDay] = useState(recurrence?.schedule.day ?? 1);
  const [time, setTime] = useState(recurrence?.schedule.at ?? "09:00");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const weekdays = weekdaysList(tr);
  const save = async () => {
    if (!template) return;
    setBusy(true);
    setError(null);
    const schedule: Schedule = { every, at: time, weekdays: every === "weekly" ? [weekday] : null, day: every === "monthly" ? day : null, utc_offset_minutes: offset() };
    try {
      if (recurrence) await work.patchRecurrence(recurrence.id, { schedule });
      else await work.createRecurrence({ template_id: Number(template) || template, schedule, enabled: true });
      invalidateWork();
      const summary = scheduleText(schedule).toLowerCase();
      toast.success(tr(`Recurrence saved: ${summary}.`, `Recorrência salva: ${summary}.`));
      onClose();
    } catch (err) {
      setError(new Error(refusalText(err)));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={recurrence ? tr("Edit recurrence", "Editar recorrência") : tr("New recurrence", "Nova recorrência")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!template}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr("Template", "Modelo")}>
          {(control) => (
            <Select {...control} value={template} onChange={(e) => setTemplate(e.target.value)}>
              {templates.map((tItem) => (
                <option key={String(tItem.id)} value={String(tItem.id)}>
                  {tItem.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label={tr("Repeat", "Repetir")}>
            {(control) => (
              <Select {...control} value={every} onChange={(e) => setEvery(e.target.value as Schedule["every"])}>
                <option value="daily">{tr("every day", "todo dia")}</option>
                <option value="weekly">{tr("every week", "toda semana")}</option>
                <option value="monthly">{tr("every month", "todo mês")}</option>
              </Select>
            )}
          </Field>
          {every === "weekly" && (
            <Field label={tr("Day", "Dia")}>
              {(control) => (
                <Select {...control} value={String(weekday)} onChange={(e) => setWeekday(Number(e.target.value))}>
                  {weekdays.map((d, i) => (
                    <option key={d} value={i}>
                      {d}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          {every === "monthly" && (
            <Field label={tr("Day of month", "Dia do mês")}>
              {(control) => <Input {...control} type="number" min={1} max={28} value={day} onChange={(e) => setDay(Math.min(28, Math.max(1, Number(e.target.value) || 1)))} />}
            </Field>
          )}
          <Field label={tr("Time", "Hora")}>{(control) => <Input {...control} type="time" value={time} onChange={(e) => setTime(e.target.value)} />}</Field>
        </div>
        <p className="text-xs text-muted">{tr('The item enters the team backlog, created as "automation".', "O item entra no backlog do time, criado como “automação”.")}</p>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/** Templates (item + subtasks) and recurring items of the team. */
export function Templates({ teamId, index }: { teamId: Id; index: SchemaIndex }) {
  const { tr } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const templates = useQuery({ queryKey: ["work", "templates", String(teamId)], queryFn: ({ signal }) => work.templates(teamId, signal), retry: false });
  const recurrences = useQuery({ queryKey: ["work", "recurrences", String(teamId)], queryFn: ({ signal }) => work.recurrences(teamId, signal), retry: false });
  const [editing, setEditing] = useState<Template | "new" | null>(null);
  const [recurring, setRecurring] = useState<Recurrence | "new" | null>(null);
  const [creating, setCreating] = useState<Id | null>(null);
  if (isMissing(templates.error)) {
    return <EmptyState icon={<LayoutTemplate className="size-5" />} title={tr("Item templates unavailable", "Modelos de item indisponíveis")} message={unavailable()} />;
  }
  const list = templates.data ?? [];
  const create = async (tItem: Template) => {
    setCreating(tItem.id);
    try {
      const item = await work.instantiate(tItem.id);
      invalidateWork();
      toast.success(tr(`${item.key} created from ${tItem.name}.`, `${item.key} criado a partir de ${tItem.name}.`));
      navigate(`/itens/${encodeURIComponent(item.key)}`);
    } catch (error) {
      toast.error(refusalText(error));
    } finally {
      setCreating(null);
    }
  };
  return (
    <div className="grid grid-cols-1 gap-4 px-4 py-4 md:px-6 xl:grid-cols-[minmax(0,1fr)_420px]">
      <section aria-label={tr("Templates", "Modelos")} className="space-y-2">
        <div className="flex items-center">
          <h2 className="text-sm font-extrabold text-fg">{tr("Templates", "Modelos")}</h2>
          <Button size="sm" variant="solid" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setEditing("new")}>
            {tr("New template", "Novo modelo")}
          </Button>
        </div>
        {templates.data === undefined ? (
          templates.error ? (
            <ErrorBox error={templates.error} />
          ) : (
            <LoadingRows rows={3} />
          )
        ) : list.length ? (
          <div className="overflow-hidden rounded-card border border-border-soft bg-surface">
            {list.map((tItem) => (
              <div key={String(tItem.id)} className="flex items-center gap-3 border-b border-border-soft/70 px-3 py-2 text-[13px]">
                <TypeIcon type={index.type(tItem.type)} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-bold">{tItem.name}</span>
                  <span className="block truncate text-xs text-muted">
                    {tItem.title}
                    {tItem.children?.length ? ` · ${plural(tItem.children.length, tr("subtask", "subtarefa"), tr("subtasks", "subtarefas"))}` : ""}
                  </span>
                </span>
                <Button size="sm" busy={creating === tItem.id} icon={<CopyPlus className="size-3.5" aria-hidden="true" />} onClick={() => void create(tItem)}>
                  {tr("Create item", "Criar item")}
                </Button>
                <IconButton label={tr(`Edit ${tItem.name}`, `Editar ${tItem.name}`)} onClick={() => setEditing(tItem)}>
                  <Pencil className="size-3.5" aria-hidden="true" />
                </IconButton>
              </div>
            ))}
          </div>
        ) : (
          <EmptyState icon={<LayoutTemplate className="size-5" />} title={tr("No templates", "Nenhum modelo")} message={tr("Create a template to generate items with ready-made subtasks.", "Crie um modelo para gerar itens com subtarefas prontas.")} />
        )}
      </section>
      <section aria-label={tr("Recurring", "Recorrentes")} className="space-y-2">
        <div className="flex items-center">
          <h2 className="flex items-center gap-1.5 text-sm font-extrabold text-fg">
            <Repeat className="size-3.5" aria-hidden="true" /> {tr("Recurring", "Recorrentes")}
          </h2>
          <Button size="sm" className="ml-auto" disabled={!list.length} icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setRecurring("new")}>
            {tr("New", "Nova")}
          </Button>
        </div>
        {(recurrences.data ?? []).map((r) => {
          const tItem = list.find((x) => String(x.id) === String(r.template_id));
          return (
            <div key={String(r.id)} className="rounded-lg border border-border-soft bg-surface px-3 py-2 text-[13px]">
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => setRecurring(r)} className="min-w-0 flex-1 truncate text-left font-bold hover:text-primary-fg">
                  {tItem?.name ?? tr(`Template ${r.template_id}`, `Modelo ${r.template_id}`)}
                </button>
                <Switch
                  checked={r.enabled}
                  label={r.enabled ? tr("Pause recurrence", "Pausar recorrência") : tr("Enable recurrence", "Ligar recorrência")}
                  onChange={async (enabled) => {
                    try {
                      await work.patchRecurrence(r.id, { enabled });
                      invalidateWork();
                    } catch (error) {
                      toast.error(refusalText(error));
                    }
                  }}
                />
              </div>
              <p className="text-xs text-muted">{scheduleText(r.schedule)}</p>
              <p className="flex items-center gap-2 pt-0.5 text-xs text-subtle">
                {r.enabled && r.next_run_at ? (
                  <>
                    {tr("next", "próxima")}: {formatDateTime(r.next_run_at)}
                  </>
                ) : (
                  <Badge tone="gray">{tr("paused", "pausada")}</Badge>
                )}
              </p>
            </div>
          );
        })}
        {recurrences.data && !recurrences.data.length && (
          <p className="text-xs text-subtle">
            {list.length ? tr("Use a template to create items every week or month.", "Use um modelo para criar itens toda semana ou todo mês.") : tr("Create a template first.", "Crie um modelo primeiro.")}
          </p>
        )}
      </section>
      {editing && <TemplateDialog teamId={teamId} index={index} template={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
      {recurring && <RecurrenceDialog templates={list} recurrence={recurring === "new" ? undefined : recurring} onClose={() => setRecurring(null)} />}
    </div>
  );
}
