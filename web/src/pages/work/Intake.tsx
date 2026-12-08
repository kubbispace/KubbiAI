import { useQuery } from "@tanstack/react-query";
import { BookOpenText, Copy, Inbox, Merge, Plus, Sparkles } from "lucide-react";
import { useState } from "react";
import type { ModelChoice } from "../../api/models";
import type { Id } from "../../api/types";
import { type IntakeEntry, type IntakeForm, type IntakeFormField, work } from "../../api/work";
import { EmptyState } from "../../components/EmptyState";
import { Markdown } from "../../components/Markdown";
import { ModelPicker } from "../../components/ModelPicker";
import { Avatar } from "../../components/Person";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RefLink } from "../../components/RefLink";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { tr as trCurrent, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing } from "../../lib/errors";
import { plural, unavailable } from "../../lib/messages";
import { FieldEditor, PriorityPicker, TypeIcon } from "./fields";
import { mentionsToMarkdown, type SchemaIndex } from "./model";
import { invalidateWork, refusalText } from "./save";

/* ---------- Triage card ---------- */

function TriageCard({ entry, index, teamId }: { entry: IntakeEntry; index: SchemaIndex; teamId: Id }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { teams, nameOf, avatarOf } = useSession();
  const s = entry.suggestion ?? {};
  const item = entry.item;
  const [type, setType] = useState(s.type ?? item.type);
  const [team, setTeam] = useState(String(s.team_id ?? item.team_id ?? teamId));
  const [priority, setPriority] = useState<number | null>(s.priority ?? item.priority ?? 3);
  const [fields, setFields] = useState<Record<string, unknown>>({ ...(item.fields ?? {}), ...(s.fields ?? {}) });
  const [busy, setBusy] = useState<string | null>(null);
  const [modelChoice, setModelChoice] = useState<ModelChoice | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const kind = index.type(type);
  const suggestedFields = Object.keys(s.fields ?? {});
  const fieldDefs = index.fieldsFor(type).filter((f) => suggestedFields.includes(f.key) || index.requiredFor(type).some((r) => r.key === f.key));
  const author = item.reporter;
  const changed = (key: string, suggested: unknown, current: unknown) => (suggested !== undefined && suggested !== null && String(suggested) !== String(current) ? key : null);

  const run = async (what: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(what);
    try {
      await fn();
      invalidateWork();
      toast.success(done);
    } catch (error) {
      toast.error(`${item.key}: ${refusalText(error)}`);
      setBusy(null);
    }
  };
  const accept = (pipeline: boolean) =>
    run(
      "accept",
      () =>
        work.acceptIntake(item.key, {
          type,
          team_id: Number(team) || team,
          priority,
          fields,
          send_to_pipeline: pipeline,
          ...(pipeline && modelChoice ? { model: modelChoice.model, provider_id: modelChoice.provider_id } : {}),
        }),
      pipeline ? tr(`${item.key} accepted and sent to the pipeline.`, `${item.key} aceito e enviado para a esteira.`) : tr(`${item.key} accepted into the backlog.`, `${item.key} aceito no backlog.`),
    );

  return (
    <article aria-label={`${item.key} ${item.title}`} className="rounded-card border border-border-soft bg-surface">
      <header className="flex flex-wrap items-center gap-2 border-b border-border-soft px-4 py-2.5">
        <TypeIcon type={index.type(item.type)} />
        <RefLink to={`/itens/${encodeURIComponent(item.key)}`} className="font-mono text-xs text-muted">
          {item.key}
        </RefLink>
        <h3 className="min-w-0 flex-1 truncate text-sm font-extrabold">{item.title}</h3>
        {entry.form?.name && <Badge tone="outline">{entry.form.name}</Badge>}
        {author && (
          <span className="inline-flex items-center gap-1.5 text-xs text-muted">
            <Avatar name={item.reporter_person?.display_name ?? nameOf(author)} subject={author} src={item.reporter_person?.avatar_url ?? avatarOf(author)} size={20} decorative />
            {item.reporter_person?.display_name ?? nameOf(author)}
          </span>
        )}
        <RelativeTime value={item.created_at} />
      </header>
      <div className="grid grid-cols-1 gap-4 px-4 py-3 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="min-w-0 text-[13px]">
          {(entry.description_md ?? item.description_md)?.trim() ? <Markdown source={mentionsToMarkdown(entry.description_md ?? item.description_md ?? "")} /> : <p className="text-subtle">{tr("No description.", "Sem descrição.")}</p>}
        </div>
        <section aria-label={tr("AI suggestions", "Sugestões da IA")} className="space-y-2 rounded-lg border border-primary/25 bg-primary-soft/40 p-3">
          <p className="flex items-center gap-1.5 text-xs font-extrabold text-primary-fg">
            <Sparkles className="size-3.5" aria-hidden="true" />{" "}
            {s.source === "heuristic" ? tr("Automatic suggestions", "Sugestões automáticas") : tr("AI suggestions", "Sugestões da IA")}{" "}
            <span className="font-normal text-muted">{tr("— review and accept", "— revise e aceite")}</span>
          </p>
          {s.source === "heuristic" && <p className="text-xs text-muted">{tr("No model configured: rule-based text suggestions.", "Sem modelo: sugestões por regras do texto.")}</p>}
          <div className="grid grid-cols-[88px_1fr] items-center gap-x-2 gap-y-1.5 text-[13px]">
            <span className="text-xs text-muted">{tr("Type", "Tipo")}</span>
            <span className="flex items-center gap-1.5">
              <TypeIcon type={kind} />
              <Select aria-label={tr("Type", "Tipo")} value={type} onChange={(e) => setType(e.target.value)} className="h-7 text-[13px]">
                {(index.schema.types ?? [])
                  .filter((tItem) => !tItem.archived && tItem.level >= 0)
                  .map((tItem) => (
                    <option key={tItem.key} value={tItem.key}>
                      {tItem.name}
                    </option>
                  ))}
              </Select>
              {changed("type", s.type, item.type) && <Badge tone="blue">{tr("suggested", "sugerido")}</Badge>}
            </span>
            <span className="text-xs text-muted">{tr("Team", "Time")}</span>
            <span className="flex items-center gap-1.5">
              <Select aria-label={tr("Team", "Time")} value={team} onChange={(e) => setTeam(e.target.value)} className="h-7 text-[13px]">
                {teams.map((tItem) => (
                  <option key={String(tItem.id)} value={String(tItem.id)}>
                    {tItem.name}
                  </option>
                ))}
              </Select>
              {changed("team", s.team_id, item.team_id) && <Badge tone="blue">{tr("suggested", "sugerido")}</Badge>}
            </span>
            <span className="text-xs text-muted">{tr("Priority", "Prioridade")}</span>
            <span className="flex items-center gap-1.5">
              <PriorityPicker value={priority} onChange={setPriority} names={index.priorities} />
              {changed("priority", s.priority, item.priority) && <Badge tone="blue">{tr("suggested", "sugerido")}</Badge>}
            </span>
            {fieldDefs.map((f) => (
              <span key={f.key} className="contents">
                <span className="truncate text-xs text-muted" title={f.label}>
                  {f.label}
                </span>
                <span className="flex min-w-0 items-center gap-1.5">
                  <FieldEditor field={f} value={fields[f.key]} teamId={team} onChange={(v) => setFields((c) => ({ ...c, [f.key]: v }))} />
                  {suggestedFields.includes(f.key) && <Badge tone="blue">{tr("suggested", "sugerido")}</Badge>}
                </span>
              </span>
            ))}
          </div>
          {(s.duplicates ?? []).length > 0 && (
            <div className="space-y-1 border-t border-primary/20 pt-2">
              <p className="flex items-center gap-1 text-xs font-bold text-muted">
                <Copy className="size-3.5" aria-hidden="true" /> {tr("Possible duplicates", "Possíveis duplicados")}
              </p>
              {(s.duplicates ?? []).map((d) => (
                <div key={d.key} className="flex items-center gap-2 text-[13px]">
                  <RefLink to={`/itens/${encodeURIComponent(d.key)}`} className="font-mono text-xs text-primary-fg">
                    {d.key}
                  </RefLink>
                  <span className="min-w-0 flex-1 truncate">{d.title}</span>
                  {d.score != null && <span className="font-mono text-xs text-subtle">{Math.round(d.score * 100)}%</span>}
                  <Button
                    size="sm"
                    variant="ghost"
                    busy={busy === `merge-${d.key}`}
                    disabled={busy !== null}
                    icon={<Merge className="size-3.5" aria-hidden="true" />}
                    onClick={() =>
                      void run(
                        `merge-${d.key}`,
                        () => work.mergeIntake(item.key, d.key),
                        tr(`${item.key} merged into ${d.key} ("duplicates" link added and item cancelled).`, `${item.key} mesclado em ${d.key} (vínculo “duplica” e item cancelado).`),
                      )
                    }
                  >
                    {tr("Merge", "Mesclar")}
                  </Button>
                </div>
              ))}
            </div>
          )}
          {(s.knowledge ?? []).length > 0 && (
            <div className="space-y-1 border-t border-primary/20 pt-2">
              <p className="flex items-center gap-1 text-xs font-bold text-muted">
                <BookOpenText className="size-3.5" aria-hidden="true" /> {tr("Related knowledge", "Conhecimento relacionado")}
              </p>
              {(s.knowledge ?? []).map((k) => {
                const [id, anchor] = String(k.ref).split("#");
                return (
                  <RefLink key={String(k.ref)} to={`/biblioteca/${encodeURIComponent(id ?? "")}${anchor ? `#k-${anchor}` : ""}`} className="flex max-w-full truncate text-[13px] text-primary-fg">
                    <span className="truncate">
                      {k.title}
                      {k.section_path && <span className="text-xs text-muted"> · {k.section_path}</span>}
                    </span>
                  </RefLink>
                );
              })}
            </div>
          )}
        </section>
      </div>
      <footer className="flex flex-wrap items-center gap-2 border-t border-border-soft px-4 py-2.5">
        <Button variant="solid" size="sm" busy={busy === "accept"} disabled={busy !== null} onClick={() => void accept(false)}>
          {tr("Accept to backlog", "Aceitar no backlog")}
        </Button>
        {kind?.pipeline && (
          <>
            <Button size="sm" disabled={busy !== null} onClick={() => void accept(true)}>
              {tr("Accept and send to pipeline", "Aceitar e enviar para a esteira")}
            </Button>
            <ModelPicker compact area="engineering" protocol="openai" teamId={team} value={modelChoice} onChange={setModelChoice} label={tr("Refinement model", "Modelo do refinamento")} defaultLabel={tr("refine with default", "refinar com o padrão")} />
          </>
        )}
        <Button size="sm" variant="danger-ghost" disabled={busy !== null} onClick={() => setRejecting(true)} className="ml-auto">
          {t("common.reject")}
        </Button>
      </footer>
      {rejecting && (
        <Dialog
          open
          size="sm"
          title={tr(`Reject ${item.key}`, `Rejeitar ${item.key}`)}
          onClose={() => setRejecting(false)}
          onSubmit={() => {
            if (!reason.trim()) return;
            setRejecting(false);
            void run("reject", () => work.rejectIntake(item.key, reason.trim()), tr(`${item.key} rejected; requester notified.`, `${item.key} rejeitado; quem pediu foi avisado.`));
          }}
          footer={
            <>
              <Button onClick={() => setRejecting(false)}>{t("common.cancel")}</Button>
              <Button type="submit" variant="danger" disabled={!reason.trim()}>
                {t("common.reject")}
              </Button>
            </>
          }
        >
          <Field label={tr("Reason", "Motivo")} hint={tr("Sent to the requester.", "Vai para quem pediu.")}>
            {(control) => <Textarea {...control} rows={3} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />}
          </Field>
        </Dialog>
      )}
    </article>
  );
}

/* ---------- Forms of the team ---------- */

export function nativeFormFields(tr: (en: string, ptBr: string) => string = trCurrent) {
  return [
    { key: "priority", label: tr("Priority", "Prioridade") },
    { key: "due_date", label: tr("Target date", "Data desejada") },
    { key: "labels", label: tr("Labels", "Categorias") },
    { key: "components", label: tr("Components", "Componentes") },
  ];
}

export const NATIVE_FORM_FIELDS = [
  { key: "priority", get label() { return trCurrent("Priority", "Prioridade"); } },
  { key: "due_date", get label() { return trCurrent("Target date", "Data desejada"); } },
  { key: "labels", get label() { return trCurrent("Labels", "Categorias"); } },
  { key: "components", get label() { return trCurrent("Components", "Componentes"); } },
];

export function FormDialog({ teamId, index, form, onClose }: { teamId: Id; index: SchemaIndex; form?: IntakeForm; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [name, setName] = useState(form?.name ?? "");
  const [description, setDescription] = useState(form?.description ?? "");
  const [type, setType] = useState(form?.type ?? "support");
  const [fields, setFields] = useState<IntakeFormField[]>(form?.fields ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const available = [...nativeFormFields(tr), ...index.fieldsFor(type).map((f) => ({ key: `cf.${f.key}`, label: f.label }))];
  const pick = (key: string) => fields.find((f) => f.field === key);
  const toggle = (key: string) => setFields((c) => (c.some((f) => f.field === key) ? c.filter((f) => f.field !== key) : [...c, { field: key, required: false }]));
  const update = (key: string, patch: Partial<IntakeFormField>) => setFields((c) => c.map((f) => (f.field === key ? { ...f, ...patch } : f)));
  const save = async () => {
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    const body = { name: name.trim(), description: description.trim(), type, fields, enabled: form?.enabled ?? true };
    try {
      if (form) await work.patchForm(form.id, form.version ?? 1, body);
      else await work.createForm({ team_id: teamId, ...body });
      invalidateWork();
      toast.success(form ? tr("Form updated.", "Formulário atualizado.") : tr("Form created.", "Formulário criado."));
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
      title={form ? tr(`Edit ${form.name}`, `Editar ${form.name}`) : tr("New request form", "Novo formulário de pedido")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!name.trim()}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_200px]">
          <Field label={tr("Name", "Nome")}>{(control) => <Input {...control} value={name} maxLength={80} placeholder={tr("e.g. Access request", "Ex.: Pedido de acesso")} onChange={(e) => setName(e.target.value)} />}</Field>
          <Field label={tr("Item type", "Tipo do item")}>
            {(control) => (
              <Select {...control} value={type} onChange={(e) => setType(e.target.value)}>
                {(index.schema.types ?? [])
                  .filter((tItem) => !tItem.archived && tItem.level === 0)
                  .map((tItem) => (
                    <option key={tItem.key} value={tItem.key}>
                      {tItem.name}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
        </div>
        <Field label={tr("Intro text", "Texto de abertura")} optional hint={tr("Explain what the team does with the request and expected response time.", "Explique o que o time faz com o pedido e o prazo de resposta.")}>
          {(control) => <Textarea {...control} rows={2} maxLength={600} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        <fieldset>
          <legend className="pb-1 text-[13px] font-bold">{tr("Fields requested from the requester", "Campos pedidos a quem abre")}</legend>
          <p className="pb-2 text-xs text-muted">{tr("Summary and details are always included.", "Resumo e detalhes sempre entram.")}</p>
          <div className="space-y-1">
            {available.map((f) => {
              const chosen = pick(f.key);
              return (
                <div key={f.key} className="grid grid-cols-[auto_160px_1fr_auto] items-center gap-2 rounded-md px-1 py-0.5 text-[13px]">
                  <input type="checkbox" aria-label={tr(`Request ${f.label}`, `Pedir ${f.label}`)} checked={Boolean(chosen)} onChange={() => toggle(f.key)} className="accent-primary" />
                  <span className="truncate font-semibold">{f.label}</span>
                  <input
                    aria-label={tr(`Help text for ${f.label}`, `Ajuda de ${f.label}`)}
                    disabled={!chosen}
                    value={chosen?.help ?? ""}
                    placeholder={tr("Help text (optional)", "Texto de ajuda (opcional)")}
                    onChange={(e) => update(f.key, { help: e.target.value })}
                    className="h-7 min-w-0 rounded border border-border-soft bg-surface px-2 text-[13px] disabled:opacity-40"
                  />
                  <label className={cn("flex items-center gap-1 text-xs", !chosen && "opacity-40")}>
                    <input type="checkbox" disabled={!chosen} checked={Boolean(chosen?.required)} onChange={(e) => update(f.key, { required: e.target.checked })} className="accent-primary" />
                    {tr("required", "obrigatório")}
                  </label>
                </div>
              );
            })}
            {!available.length && <p className="text-xs text-subtle">{tr("This type has no team fields.", "Este tipo não tem campos do time.")}</p>}
          </div>
        </fieldset>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/** Intake of the team: triage queue with AI suggestions, plus the team's request forms. */
export function Intake({ teamId, index }: { teamId: Id; index: SchemaIndex }) {
  const { tr } = useI18n();
  const toast = useToast();
  const queue = useQuery({ queryKey: ["work", "intake", String(teamId)], queryFn: ({ signal }) => work.intake(teamId, "pending", signal), retry: false, refetchInterval: 30_000 });
  const forms = useQuery({ queryKey: ["work", "forms", String(teamId)], queryFn: ({ signal }) => work.forms(teamId, signal), retry: false });
  const [editing, setEditing] = useState<IntakeForm | "new" | null>(null);

  if (isMissing(queue.error) && isMissing(forms.error)) {
    return <EmptyState icon={<Inbox className="size-5" />} title={tr("Intake unavailable", "Entrada de pedidos indisponível")} message={unavailable()} />;
  }
  const entries = queue.data ?? [];
  return (
    <div className="grid grid-cols-1 gap-4 px-4 py-4 md:px-6 xl:grid-cols-[minmax(0,1fr)_300px]">
      <section aria-label={tr("Triage queue", "Fila de triagem")} className="min-w-0 space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-extrabold text-fg">
          {tr("To triage", "Para triar")} <span className="font-mono text-xs font-semibold text-subtle">{entries.length}</span>
        </h2>
        {queue.data === undefined ? (
          queue.error ? (
            <ErrorBox error={queue.error} onRetry={() => void queue.refetch()} />
          ) : (
            <LoadingRows rows={4} />
          )
        ) : entries.length ? (
          entries.map((entry) => <TriageCard key={entry.item.key} entry={entry} index={index} teamId={teamId} />)
        ) : (
          <EmptyState icon={<Inbox className="size-5" />} title={tr("Nothing to triage", "Nada para triar")} message={tr("Requests from team forms arrive here.", "Os pedidos dos formulários do time chegam aqui.")} />
        )}
      </section>
      <aside aria-label={tr("Request forms", "Formulários de pedido")} className="space-y-2">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-extrabold text-fg">{tr("Forms", "Formulários")}</h2>
          <Button size="sm" variant="ghost" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setEditing("new")}>
            {tr("New", "Novo")}
          </Button>
        </div>
        {(forms.data ?? []).map((form) => (
          <div key={String(form.id)} className="rounded-lg border border-border-soft bg-surface px-3 py-2 text-[13px]">
            <div className="flex items-center gap-2">
              <TypeIcon type={index.type(form.type)} />
              <button type="button" onClick={() => setEditing(form)} className="min-w-0 flex-1 truncate text-left font-bold hover:text-primary-fg">
                {form.name}
              </button>
              <Switch
                checked={form.enabled}
                label={form.enabled ? tr(`Disable ${form.name}`, `Desligar ${form.name}`) : tr(`Enable ${form.name}`, `Ligar ${form.name}`)}
                onChange={async (enabled) => {
                  try {
                    await work.patchForm(form.id, form.version ?? 1, { enabled });
                    invalidateWork();
                  } catch (error) {
                    toast.error(refusalText(error));
                  }
                }}
              />
            </div>
            <p className="pt-0.5 text-xs text-muted">
              {plural(form.fields.length, tr("field", "campo"), tr("fields", "campos"))} · {form.enabled ? tr("open for requests", "aberto para pedidos") : tr("closed", "fechado")}
            </p>
            <RefLink to={`/pedidos/${encodeURIComponent(String(form.id))}`} className="pt-1 text-xs font-bold text-primary-fg">
              {tr("Open form", "Abrir formulário")}
            </RefLink>
          </div>
        ))}
        {forms.data && !forms.data.length && <p className="text-xs text-subtle">{tr("Create a form to receive requests.", "Crie um formulário para receber pedidos.")}</p>}
      </aside>
      {editing && <FormDialog teamId={teamId} index={index} form={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
