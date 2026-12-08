import { useQuery } from "@tanstack/react-query";
import { FlaskConical, Plus, Trash2, Workflow } from "lucide-react";
import { useState } from "react";
import type { Id } from "../../api/types";
import { type FilterRule, type Rule, type RuleAction, type RuleEvent, type RuleRun, type RuleTest, work } from "../../api/work";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RefLink } from "../../components/RefLink";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { tr as trCurrent, useI18n } from "../../i18n";
import { isMissing } from "../../lib/errors";
import { unavailable } from "../../lib/messages";
import { usePeople } from "./fields";
import { ItemPicker } from "./ItemPicker";
import type { SchemaIndex } from "./model";
import { invalidateWork, isVersionConflict, refusalText } from "./save";

type Tr = (en: string, ptBr: string) => string;

const eventsList = (tr: Tr = trCurrent): { value: RuleEvent; label: string }[] => [
  { value: "item_created", label: tr("Item created", "Item criado") },
  { value: "status_changed", label: tr("Status changed", "Status mudou") },
  { value: "field_changed", label: tr("Field changed", "Campo mudou") },
  { value: "comment_added", label: tr("Comment added", "Comentário adicionado") },
  { value: "intake_accepted", label: tr("Request accepted in triage", "Pedido aceito na triagem") },
  { value: "sla_warning", label: tr("SLA at risk", "SLA em risco") },
  { value: "sla_breached", label: tr("SLA breached", "SLA estourado") },
];
const actionsList = (tr: Tr = trCurrent): { value: RuleAction["kind"]; label: string }[] => [
  { value: "assign", label: tr("Assign", "Atribuir") },
  { value: "transition", label: tr("Change status", "Mudar status") },
  { value: "set_field", label: tr("Set field", "Definir campo") },
  { value: "add_label", label: tr("Add label", "Adicionar categoria") },
  { value: "comment", label: tr("Comment", "Comentar") },
  { value: "notify", label: tr("Notify", "Notificar") },
  { value: "send_to_pipeline", label: tr("Send to AI pipeline", "Enviar para a esteira de IA") },
];
/** Native fields an action may set (contract: SETTABLE), plus the team's custom fields as cf.<key>. */
const settableFields = (tr: Tr = trCurrent) => [
  { value: "priority", label: tr("Priority", "Prioridade") },
  { value: "estimate", label: tr("Points", "Pontos") },
  { value: "due_date", label: tr("Due date", "Entrega") },
  { value: "start_date", label: tr("Start date", "Início") },
  { value: "flagged", label: tr("Flagged", "Sinalizado") },
  { value: "flag_reason", label: tr("Flag reason", "Motivo do sinal") },
];
const nativeFields = (tr: Tr = trCurrent) => [
  { value: "type", label: tr("Type", "Tipo") },
  { value: "status", label: "Status" },
  { value: "priority", label: tr("Priority", "Prioridade") },
  { value: "assignee", label: tr("Assignee", "Responsável") },
  { value: "labels", label: tr("Labels", "Categorias") },
  { value: "flagged", label: tr("Flagged", "Sinalizado") },
  { value: "due_date", label: tr("Due date", "Entrega") },
];
const operatorsList = (tr: Tr = trCurrent) => [
  { value: "eq", label: tr("is", "é") },
  { value: "neq", label: tr("is not", "não é") },
  { value: "is_empty", label: tr("is empty", "está vazio") },
  { value: "is_not_empty", label: tr("is not empty", "está preenchido") },
  { value: "has_any", label: tr("contains any of", "contém algum de") },
  { value: "lt", label: tr("before / less than", "antes de / menor que") },
];

export function triggerText(t: Rule["trigger"], index: SchemaIndex): string {
  if (t.event === "status_changed") {
    return t.to_status
      ? trCurrent(`Status changes to ${index.status(t.to_status)?.name ?? t.to_status}`, `Status vai para ${index.status(t.to_status)?.name ?? t.to_status}`)
      : trCurrent("Status changes", "Status muda");
  }
  if (t.event === "field_changed") {
    const key = (t.field ?? "").replace(/^cf\./, "");
    const fieldName = index.schema.fields?.find((f) => f.key === key)?.label ?? nativeFields().find((n) => n.value === t.field)?.label ?? t.field ?? trCurrent("Field", "Campo");
    return trCurrent(`${fieldName} changes`, `${fieldName} muda`);
  }
  return eventsList().find((e) => e.value === t.event)?.label ?? t.event;
}

const actionText = (a: RuleAction, index: SchemaIndex, tr: Tr = trCurrent) => {
  if (a.kind === "transition") {
    const status = index.status(a.to_status)?.name ?? a.to_status;
    return tr(`Change to ${status}`, `Mudar para ${status}`);
  }
  if (a.kind === "set_field") {
    const field = index.schema.fields?.find((f) => `cf.${f.key}` === a.field)?.label ?? settableFields(tr).find((f) => f.value === a.field)?.label ?? a.field;
    return tr(`Set ${field}`, `Definir ${field}`);
  }
  if (a.kind === "add_label") return tr(`Add label ${a.label ?? ""}`, `Adicionar categoria ${a.label ?? ""}`);
  return actionsList(tr).find((x) => x.value === a.kind)?.label ?? a.kind;
};

const runText = (run: RuleRun, tr: Tr = trCurrent) =>
  run.status === "ok" ? tr("ran", "executou") : run.status === "failed" ? tr("failed", "falhou") : tr("skipped", "ignorada");

const describe = (value: unknown, index?: SchemaIndex, tr: Tr = trCurrent) => {
  if (typeof value === "string") return value;
  if (index && value && typeof value === "object" && "kind" in value) {
    const a = value as RuleAction;
    const to = Array.isArray(a.to) ? a.to.join(", ") : a.to;
    return `${actionText(a, index, tr)}${to ? ` → ${to}` : ""}${a.title ? ` (“${a.title}”)` : ""}${a.body ? `: “${a.body}”` : ""}`;
  }
  return JSON.stringify(value);
};

function RunList({ runs }: { runs: RuleRun[] }) {
  const { tr } = useI18n();
  const events = eventsList(tr);
  if (!runs.length) return <p className="text-xs text-subtle">{tr("No runs yet.", "Nenhuma execução ainda.")}</p>;
  return (
    <ul className="space-y-1.5">
      {runs.map((run) => (
        <li key={String(run.id ?? `${run.key}-${run.at}`)} className="rounded-md border border-border-soft px-2 py-1.5 text-[13px]">
          <details>
            <summary className="flex cursor-pointer list-none items-center gap-2">
              <Badge tone={run.status === "ok" ? "green" : run.status === "failed" ? "critical" : "gray"}>{runText(run, tr)}</Badge>
              {run.key && (
                <RefLink to={`/itens/${encodeURIComponent(run.key)}`} className="font-mono text-xs text-primary-fg">
                  {run.key}
                </RefLink>
              )}
              {run.event && <span className="text-xs text-muted">{events.find((e) => e.value === run.event)?.label ?? run.event}</span>}
              <RelativeTime value={run.at} className="ml-auto" />
            </summary>
            <ol className="mt-1.5 space-y-0.5 border-l-2 border-border-soft pl-2 font-mono text-xs text-muted">
              {run.reason && (
                <li>
                  {tr("reason", "motivo")}: {run.reason}
                </li>
              )}
              {(run.actions ?? []).map((line, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: the action log has no ids.
                <li key={i}>{describe(line, undefined, tr)}</li>
              ))}
            </ol>
          </details>
        </li>
      ))}
    </ul>
  );
}

function ActionEditor({ action, index, teamId, onChange, onRemove }: { action: RuleAction; index: SchemaIndex; teamId: Id; onChange: (a: RuleAction) => void; onRemove: () => void }) {
  const { tr } = useI18n();
  const people = usePeople(teamId);
  const actions = actionsList(tr);
  const settable = settableFields(tr);
  const custom = (index.schema.fields ?? []).filter((f) => f.kind === "select" || f.kind === "bool" || f.kind === "text" || f.kind === "number");
  const fieldKey = action.field?.startsWith("cf.") ? action.field.slice(3) : null;
  const field = custom.find((f) => f.key === fieldKey);
  const to = Array.isArray(action.to) ? action.to : action.to ? [action.to] : [];
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border border-border-soft px-2 py-1.5">
      <Select aria-label={tr("Action", "Ação")} value={action.kind} onChange={(e) => onChange({ kind: e.target.value as RuleAction["kind"] })} className="h-7 w-56 text-[13px]">
        {actions.map((a) => (
          <option key={a.value} value={a.value}>
            {a.label}
          </option>
        ))}
      </Select>
      {action.kind === "transition" && (
        <Select aria-label={tr("Target status", "Status de destino")} value={action.to_status ?? ""} onChange={(e) => onChange({ ...action, to_status: e.target.value })} className="h-7 w-48 text-[13px]">
          <option value="">{tr("Choose…", "Escolha…")}</option>
          {index.statuses.map((s) => (
            <option key={s.key} value={s.key}>
              {s.name}
            </option>
          ))}
        </Select>
      )}
      {action.kind === "set_field" && (
        <>
          <Select aria-label={tr("Field", "Campo")} value={action.field ?? ""} onChange={(e) => onChange({ ...action, field: e.target.value, value: null })} className="h-7 w-44 text-[13px]">
            <option value="">{tr("Field…", "Campo…")}</option>
            {settable.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
            {custom.map((f) => (
              <option key={f.key} value={`cf.${f.key}`}>
                {f.label}
              </option>
            ))}
          </Select>
          {action.field === "priority" ? (
            <Select aria-label={tr("Value", "Valor")} value={String(action.value ?? "")} onChange={(e) => onChange({ ...action, value: Number(e.target.value) })} className="h-7 w-40 text-[13px]">
              <option value="">{tr("Value…", "Valor…")}</option>
              {index.priorities.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.name}
                </option>
              ))}
            </Select>
          ) : field?.kind === "select" ? (
            <Select aria-label={tr("Value", "Valor")} value={String(action.value ?? "")} onChange={(e) => onChange({ ...action, value: e.target.value })} className="h-7 w-44 text-[13px]">
              <option value="">{tr("Value…", "Valor…")}</option>
              {(field.options ?? []).map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </Select>
          ) : field?.kind === "bool" || action.field === "flagged" ? (
            <Switch checked={Boolean(action.value)} onChange={(v) => onChange({ ...action, value: v })} label={tr("Value", "Valor")} showLabel />
          ) : action.field ? (
            <Input
              aria-label={tr("Value", "Valor")}
              type={action.field.endsWith("_date") ? "date" : field?.kind === "number" || action.field === "estimate" ? "number" : "text"}
              value={String(action.value ?? "")}
              onChange={(e) => onChange({ ...action, value: field?.kind === "number" || action.field === "estimate" ? Number(e.target.value) : e.target.value })}
              className="h-7 w-44"
            />
          ) : null}
        </>
      )}
      {action.kind === "assign" && (
        <Select aria-label={tr("Assign to", "Atribuir a")} value={typeof action.to === "string" ? action.to : ""} onChange={(e) => onChange({ ...action, to: e.target.value || null })} className="h-7 w-56 text-[13px]">
          <option value="">{tr("Unassigned (clear)", "Ninguém (desatribuir)")}</option>
          <option value="@reporter">{tr("Reporter", "Quem relatou")}</option>
          {people.map((p) => (
            <option key={p.subject} value={p.subject}>
              {p.name}
            </option>
          ))}
        </Select>
      )}
      {action.kind === "add_label" && <Input aria-label={tr("Label", "Categoria")} value={action.label ?? ""} maxLength={50} onChange={(e) => onChange({ ...action, label: e.target.value })} className="h-7 w-44" />}
      {action.kind === "comment" && <Input aria-label={tr("Comment", "Comentário")} placeholder={tr("Comment (Markdown)", "Comentário (Markdown)")} value={action.body ?? ""} maxLength={2000} onChange={(e) => onChange({ ...action, body: e.target.value })} className="h-7 min-w-48 flex-1" />}
      {action.kind === "notify" && (
        <>
          <Select
            aria-label={tr("Notify", "Notificar")}
            value={to[0] ?? "@assignee"}
            onChange={(e) => onChange({ ...action, to: [e.target.value] })}
            className="h-7 w-52 text-[13px]"
          >
            <option value="@assignee">{tr("Assignee", "Responsável")}</option>
            <option value="@reporter">{tr("Reporter", "Quem relatou")}</option>
            <option value="@watchers">{tr("Watchers", "Observadores")}</option>
            {people.map((p) => (
              <option key={p.subject} value={p.subject}>
                {p.name}
              </option>
            ))}
          </Select>
          <Input aria-label={tr("Notification title", "Título da notificação")} placeholder={tr("Title", "Título")} value={action.title ?? ""} maxLength={200} onChange={(e) => onChange({ ...action, title: e.target.value })} className="h-7 min-w-40 flex-1" />
        </>
      )}
      {action.kind === "send_to_pipeline" && <span className="text-xs text-muted">{tr("Only for pipeline item types.", "Só para tipos da esteira.")}</span>}
      <IconButton label={tr("Remove action", "Remover ação")} tone="danger" className="ml-auto" onClick={onRemove}>
        <Trash2 className="size-3.5" aria-hidden="true" />
      </IconButton>
    </div>
  );
}

function RuleDialog({ teamId, index, rule, onClose }: { teamId: Id; index: SchemaIndex; rule?: Rule; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [name, setName] = useState(rule?.name ?? "");
  const [trigger, setTrigger] = useState<Rule["trigger"]>(rule?.trigger ?? { event: "item_created" });
  const [conditions, setConditions] = useState<FilterRule[]>(() => (rule?.condition?.rules ?? []).filter((r): r is FilterRule => "field" in r));
  const [actions, setActions] = useState<RuleAction[]>(rule?.actions ?? [{ kind: "assign", to: null }]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [testKey, setTestKey] = useState<{ key: string; title: string } | null>(null);
  const [test, setTest] = useState<RuleTest | null>(null);
  const [testing, setTesting] = useState(false);
  const runs = useQuery({ queryKey: ["work", "rule-runs", String(rule?.id)], queryFn: ({ signal }) => work.ruleRuns(rule?.id ?? 0, signal), enabled: Boolean(rule), retry: false });
  const events = eventsList(tr);
  const operators = operatorsList(tr);
  const fieldOptions = [...nativeFields(tr), ...(index.schema.fields ?? []).map((f) => ({ value: `cf.${f.key}`, label: f.label }))];
  const body = { name: name.trim(), enabled: rule?.enabled ?? true, trigger, condition: conditions.length ? { op: "and" as const, rules: conditions } : null, actions };
  const invalid = !name.trim() || !actions.length;

  const save = async () => {
    if (invalid) return;
    setBusy(true);
    setError(null);
    try {
      if (rule) await work.patchRule(rule.id, rule.version, body);
      else await work.createRule({ team_id: teamId, ...body });
      invalidateWork();
      toast.success(rule ? tr("Rule saved.", "Regra salva.") : tr("Rule created and enabled.", "Regra criada e ligada."));
      onClose();
    } catch (err) {
      setError(new Error(isVersionConflict(err) ? tr("Someone else changed this rule while you were editing. Close and reopen it.", "Alguém mudou esta regra enquanto você editava. Feche e abra de novo.") : refusalText(err)));
      setBusy(false);
    }
  };
  const dryRun = async () => {
    if (!rule || !testKey) return;
    setTesting(true);
    try {
      setTest(await work.testRule(rule.id, testKey.key));
    } catch (err) {
      toast.error(refusalText(err));
    } finally {
      setTesting(false);
    }
  };

  return (
    <Dialog
      open
      size="xl"
      title={rule ? tr(`Rule: ${rule.name}`, `Regra: ${rule.name}`) : tr("New automation", "Nova automação")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={invalid}>
            {tr("Save rule", "Salvar regra")}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-[13px]">
        <Field label={tr("Name", "Nome")}>{(control) => <Input {...control} value={name} maxLength={80} placeholder={tr("e.g. Critical incident → assign to on-call", "Ex.: Incidente crítico → atribuir ao plantão")} onChange={(e) => setName(e.target.value)} />}</Field>
        <section aria-label={tr("When", "Quando")} className="rounded-lg border border-border-soft p-3">
          <h3 className="pb-2 text-primary-fg text-sm font-extrabold text-fg">{tr("When", "Quando")}</h3>
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label={tr("Trigger", "Gatilho")} value={trigger.event} onChange={(e) => setTrigger({ event: e.target.value as RuleEvent })} className="h-8 w-64">
              {events.map((ev) => (
                <option key={ev.value} value={ev.value}>
                  {ev.label}
                </option>
              ))}
            </Select>
            {trigger.event === "status_changed" && (
              <Select aria-label={tr("To status", "Para o status")} value={trigger.to_status ?? ""} onChange={(e) => setTrigger({ event: "status_changed", to_status: e.target.value || null })} className="h-8 w-56">
                <option value="">{tr("any status", "qualquer status")}</option>
                {index.statuses.map((s) => (
                  <option key={s.key} value={s.key}>
                    {tr(`to ${s.name}`, `para ${s.name}`)}
                  </option>
                ))}
              </Select>
            )}
            {trigger.event === "field_changed" && (
              <Select aria-label={tr("Field", "Campo")} value={trigger.field ?? ""} onChange={(e) => setTrigger({ event: "field_changed", field: e.target.value })} className="h-8 w-56">
                <option value="">{tr("Choose…", "Escolha…")}</option>
                {fieldOptions.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </Select>
            )}
          </div>
        </section>
        <section aria-label={tr("If", "Se")} className="rounded-lg border border-border-soft p-3">
          <div className="flex items-center pb-2">
            <h3 className="text-primary-fg text-sm font-extrabold text-fg">{tr("If", "Se")}</h3>
            <span className="pl-2 text-xs text-muted">{conditions.length ? tr("all conditions match", "todas as condições") : tr("no conditions: applies to every team item", "sem condição: vale para todo item do time")}</span>
            <Button size="sm" variant="ghost" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setConditions((c) => [...c, { field: "type", operator: "eq", value: "incident" }])}>
              {tr("Condition", "Condição")}
            </Button>
          </div>
          <div className="space-y-1.5">
            {conditions.map((c, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: conditions are edited in place by position.
              <div key={i} className="flex flex-wrap items-center gap-2">
                <Select aria-label={tr("Field", "Campo")} value={c.field} onChange={(e) => setConditions((list) => list.map((x, j) => (j === i ? { ...x, field: e.target.value, value: "" } : x)))} className="h-7 w-48 text-[13px]">
                  {fieldOptions.map((f) => (
                    <option key={f.value} value={f.value}>
                      {f.label}
                    </option>
                  ))}
                </Select>
                <Select aria-label={tr("Operator", "Operador")} value={c.operator} onChange={(e) => setConditions((list) => list.map((x, j) => (j === i ? { ...x, operator: e.target.value } : x)))} className="h-7 w-44 text-[13px]">
                  {operators.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </Select>
                {c.operator !== "is_empty" && c.operator !== "is_not_empty" &&
                  (c.field === "type" ? (
                    <Select aria-label={tr("Value", "Valor")} value={String(c.value ?? "")} onChange={(e) => setConditions((list) => list.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} className="h-7 w-44 text-[13px]">
                      {(index.schema.types ?? []).map((tItem) => (
                        <option key={tItem.key} value={tItem.key}>
                          {tItem.name}
                        </option>
                      ))}
                    </Select>
                  ) : c.field === "status" ? (
                    <Select aria-label={tr("Value", "Valor")} value={String(c.value ?? "")} onChange={(e) => setConditions((list) => list.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} className="h-7 w-44 text-[13px]">
                      {index.statuses.map((s) => (
                        <option key={s.key} value={s.key}>
                          {s.name}
                        </option>
                      ))}
                    </Select>
                  ) : c.field === "priority" ? (
                    <Select aria-label={tr("Value", "Valor")} value={String(c.value ?? "")} onChange={(e) => setConditions((list) => list.map((x, j) => (j === i ? { ...x, value: Number(e.target.value) } : x)))} className="h-7 w-44 text-[13px]">
                      {index.priorities.map((p) => (
                        <option key={p.value} value={p.value}>
                          {p.name}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    <Input aria-label={tr("Value", "Valor")} value={String(c.value ?? "")} onChange={(e) => setConditions((list) => list.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} className="h-7 w-44" />
                  ))}
                <IconButton label={tr("Remove condition", "Remover condição")} tone="danger" onClick={() => setConditions((list) => list.filter((_, j) => j !== i))}>
                  <Trash2 className="size-3.5" aria-hidden="true" />
                </IconButton>
              </div>
            ))}
          </div>
        </section>
        <section aria-label={tr("Then", "Então")} className="rounded-lg border border-border-soft p-3">
          <div className="flex items-center pb-2">
            <h3 className="text-primary-fg text-sm font-extrabold text-fg">
              {tr("Then", "Então")} <InfoTip>{tr('Actions run in order, signed as "automation". A rule never approves a gate.', "As ações rodam em ordem, assinadas como “automação”. Uma regra nunca aprova gate.")}</InfoTip>
            </h3>
            <span className="pl-2 text-xs text-muted">{tr("in order", "em ordem")}</span>
            <Button size="sm" variant="ghost" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} disabled={actions.length >= 10} onClick={() => setActions((a) => [...a, { kind: "comment", body: "" }])}>
              {tr("Action", "Ação")}
            </Button>
          </div>
          <div className="space-y-1.5">
            {actions.map((a, i) => (
              <ActionEditor
                // biome-ignore lint/suspicious/noArrayIndexKey: actions are an ordered list edited by position.
                key={i}
                action={a}
                index={index}
                teamId={teamId}
                onChange={(next) => setActions((list) => list.map((x, j) => (j === i ? next : x)))}
                onRemove={() => setActions((list) => list.filter((_, j) => j !== i))}
              />
            ))}
            {!actions.length && <p className="text-xs font-semibold text-critical-fg">{tr("Add at least one action.", "Adicione ao menos uma ação.")}</p>}
          </div>
        </section>
        {rule && (
          <section aria-label={tr("Dry run", "Teste a seco")} className="rounded-lg border border-dashed border-border p-3">
            <h3 className="flex items-center gap-1.5 pb-2 text-sm font-extrabold text-fg">
              <FlaskConical className="size-3.5" aria-hidden="true" /> {tr("Dry run", "Teste a seco")}
            </h3>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-muted">{tr("Item", "Item")}</span>
              <ItemPicker label={tr("Item to test", "Item para testar")} index={index} teamId={teamId} value={testKey} onChange={(item) => setTestKey(item ? { key: item.key, title: item.title } : null)} />
              <Button size="sm" busy={testing} disabled={!testKey} onClick={() => void dryRun()}>
                {tr("Test without saving", "Testar sem gravar")}
              </Button>
            </div>
            {test && (
              <div className="mt-2 rounded-md border border-border-soft px-2 py-1.5 text-[13px]">
                <p className="flex items-center gap-2">
                  <Badge tone={test.matches ? "green" : "gray"}>{test.matches ? tr("rule would trigger", "a regra dispararia") : tr("would not trigger", "não dispararia")}</Badge>
                  <span className="text-muted">{tr("nothing was saved", "nada foi gravado")}</span>
                </p>
                {test.matches && (
                  <ol className="mt-1.5 space-y-0.5 border-l-2 border-border-soft pl-2 font-mono text-xs text-muted">
                    {test.actions.map((a, i) => (
                      // biome-ignore lint/suspicious/noArrayIndexKey: the dry-run plan has no ids.
                      <li key={i}>{describe(a, index, tr)}</li>
                    ))}
                  </ol>
                )}
              </div>
            )}
          </section>
        )}
        {rule && (
          <section aria-label={tr("Runs", "Execuções")}>
            <h3 className="pb-1.5 text-sm font-extrabold text-fg">{tr("Runs", "Execuções")}</h3>
            {runs.data ? <RunList runs={runs.data} /> : runs.error ? <ErrorBox error={runs.error} /> : <LoadingRows rows={2} />}
          </section>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/** Rules "when / if / then" of the team, with dry run and execution log. */
export function Automations({ teamId, index }: { teamId: Id; index: SchemaIndex }) {
  const { tr } = useI18n();
  const toast = useToast();
  const rules = useQuery({ queryKey: ["work", "rules", String(teamId)], queryFn: ({ signal }) => work.rules(teamId, signal), retry: false });
  const [editing, setEditing] = useState<Rule | "new" | null>(null);
  if (isMissing(rules.error)) {
    return <EmptyState icon={<Workflow className="size-5" />} title={tr("Automations unavailable", "Automações indisponíveis")} message={unavailable()} />;
  }
  return (
    <div className="space-y-3 px-4 py-4 md:px-6">
      <div className="flex items-center gap-2">
        <p className="text-[13px] text-muted">{tr("Each rule runs automatically when the event occurs.", "Cada regra roda sozinha quando o evento acontece.")}</p>
        <Button size="sm" variant="solid" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setEditing("new")}>
          {tr("New rule", "Nova regra")}
        </Button>
      </div>
      {rules.data === undefined ? (
        rules.error ? (
          <ErrorBox error={rules.error} onRetry={() => void rules.refetch()} />
        ) : (
          <LoadingRows rows={4} />
        )
      ) : rules.data.length ? (
        <div className="overflow-hidden rounded-card border border-border-soft bg-surface">
          {rules.data.map((rule) => (
            <div key={String(rule.id)} className="flex flex-wrap items-center gap-3 border-b border-border-soft/70 px-4 py-2.5 text-[13px]">
              <Switch
                checked={rule.enabled}
                label={rule.enabled ? tr(`Disable ${rule.name}`, `Desligar ${rule.name}`) : tr(`Enable ${rule.name}`, `Ligar ${rule.name}`)}
                onChange={async (enabled) => {
                  try {
                    await work.patchRule(rule.id, rule.version, { enabled });
                    invalidateWork();
                  } catch (error) {
                    toast.error(refusalText(error));
                  }
                }}
              />
              <button type="button" onClick={() => setEditing(rule)} className="min-w-0 flex-1 text-left">
                <span className="block truncate font-bold hover:text-primary-fg">{rule.name}</span>
                <span className="block truncate text-xs text-muted">
                  <strong className="font-semibold text-fg">{tr("When", "Quando")}</strong> {triggerText(rule.trigger, index).toLowerCase()}
                  {rule.condition?.rules.length ? (
                    <>
                      {" "}
                      · <strong className="font-semibold text-fg">{tr("if", "se")}</strong>{" "}
                      {rule.condition.rules.length === 1
                        ? tr("1 condition", "1 condição")
                        : tr(`${rule.condition.rules.length} conditions`, `${rule.condition.rules.length} condições`)}
                    </>
                  ) : null}{" "}
                  · <strong className="font-semibold text-fg">{tr("then", "então")}</strong> {rule.actions.map((a) => actionText(a, index, tr).toLowerCase()).join(", ")}
                </span>
              </button>
              <Badge tone={rule.enabled ? "green" : "gray"}>{rule.enabled ? tr("enabled", "ligada") : tr("disabled", "desligada")}</Badge>
            </div>
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<Workflow className="size-5" />}
          title={tr("No automations", "Nenhuma automação")}
          message={tr("Create a rule to automate what the team repeats.", "Crie uma regra para automatizar o que o time repete.")}
          action={
            <Button variant="solid" onClick={() => setEditing("new")}>
              {tr("Create first rule", "Criar a primeira regra")}
            </Button>
          }
        />
      )}
      {editing && <RuleDialog teamId={teamId} index={index} rule={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

