// Space settings → Fields: the custom fields of the space and, for choice fields, their options.
// Options have stable ids and are archived, never deleted (items keep their value). Who configures the
// field (an admin for organization fields, the team's tech lead for the team's own) archives, restores
// and decides whether people of the team may add a choice from the item; anyone allowed adds here too.
import { Archive, ChevronDown, ChevronRight, Plus, RotateCcw } from "lucide-react";
import { useState } from "react";
import type { Id } from "../../api/types";
import { type FieldDefinition, type FieldOption, work } from "../../api/work";
import { Badge } from "../../components/ui/badge";
import { Switch } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";

type Tr = (en: string, ptBr: string) => string;

function kindName(kind: string, tr: Tr): string {
  switch (kind) {
    case "text":
      return tr("Text", "Texto");
    case "longtext":
      return tr("Long text", "Texto longo");
    case "number":
      return tr("Number", "Número");
    case "date":
      return tr("Date", "Data");
    case "bool":
      return tr("Yes/no", "Sim/não");
    case "select":
      return tr("Select", "Seleção");
    case "multiselect":
      return tr("Multi-select", "Seleção múltipla");
    case "cascade":
      return tr("Cascading select", "Seleção em cascata");
    case "person":
      return tr("Person", "Pessoa");
    case "people":
      return tr("People", "Pessoas");
    case "team":
      return tr("Team", "Time");
    case "url":
      return "Link";
    default:
      return kind;
  }
}

function scopeName(scope: string, tr: Tr): string {
  switch (scope) {
    case "organization":
      return tr("organization", "organização");
    case "team":
      return tr("team", "time");
    case "product":
      return tr("product", "produto");
    default:
      return scope;
  }
}

const refresh = () => void queryClient.invalidateQueries({ queryKey: ["work", "schema"] });

function FieldRow({ field, teamId }: { field: FieldDefinition; teamId: Id }) {
  const { tr } = useI18n();
  const { me, canManageTeam } = useSession();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const options = field.options ?? [];
  const choices = field.kind === "select" || field.kind === "multiselect" || field.kind === "cascade";
  const manages = field.scope === "organization" || !field.scope ? me.admin : canManageTeam(field.team_id ?? teamId);
  const canAdd = (field.kind === "select" || field.kind === "multiselect") && (manages || field.open_options);
  const active = options.filter((o) => !o.archived);
  const archived = options.filter((o) => o.archived);
  const required = Boolean(field.required_for?.types?.length || field.required_for?.statuses?.length);

  const run = async (what: string, action: () => Promise<unknown>, done: string) => {
    setBusy(what);
    try {
      await action();
      refresh();
      toast.success(done);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(null);
    }
  };
  const toggle = (option: FieldOption, archive: boolean) =>
    run(
      option.id,
      () => work.patchField(field.id, { options: options.map((o) => (o.id === option.id ? { ...o, archived: archive } : o)) }),
      archive
        ? tr(`"${option.label}" archived: hidden from choices, existing items keep it.`, `“${option.label}” arquivado: some das escolhas, os itens mantêm.`)
        : tr(`"${option.label}" restored to choices.`, `“${option.label}” de volta às escolhas.`),
    );
  const add = () => {
    const text = label.trim();
    if (!text) return;
    void run(
      "add",
      async () => {
        const out = await work.addOption(field.id, text);
        if (!out.created) throw new Error(tr(`"${out.option.label}" already exists in ${field.label}.`, `“${out.option.label}” já existe em ${field.label}.`));
        setLabel("");
      },
      tr(`"${text}" added to ${field.label}.`, `“${text}” cadastrado em ${field.label}.`),
    );
  };

  return (
    <li className="px-3 py-2 text-[13px]">
      <div className="flex items-center gap-2">
        {choices ? (
          <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-1.5 text-left font-semibold hover:text-primary-fg">
            {open ? <ChevronDown className="size-3.5 shrink-0" aria-hidden="true" /> : <ChevronRight className="size-3.5 shrink-0" aria-hidden="true" />}
            <span className="truncate">{field.label}</span>
            <span className="shrink-0 text-xs font-normal text-muted">
              · {active.length} {active.length === 1 ? tr("option", "opção") : tr("options", "opções")}
            </span>
          </button>
        ) : (
          <span className="min-w-0 flex-1 truncate pl-5 font-semibold">{field.label}</span>
        )}
        <span className="text-xs text-muted">{kindName(field.kind, tr)}</span>
        {field.scope && <Badge tone="outline">{scopeName(field.scope, tr)}</Badge>}
        {required && <Badge tone="yellow">{tr("required", "obrigatório")}</Badge>}
      </div>
      {choices && open && (
        <div className="mt-2 space-y-2 pl-5">
          <ul aria-label={tr(`Options for ${field.label}`, `Opções de ${field.label}`)} className="flex flex-wrap gap-1.5">
            {active.map((o) => (
              <li key={o.id} className="inline-flex items-center gap-1 rounded-md border border-border-soft bg-surface px-1.5 py-0.5 text-xs">
                {o.parent_id && <span className="text-subtle">{options.find((p) => p.id === o.parent_id)?.label} ›</span>}
                {o.label}
                {manages && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => void toggle(o, true)}
                    aria-label={tr(`Archive ${o.label}`, `Arquivar ${o.label}`)}
                    title={tr("Archive: hidden from choices, existing items keep it", "Arquivar: some das escolhas, os itens mantêm")}
                    className="rounded p-0.5 text-muted hover:bg-hover hover:text-fg"
                  >
                    <Archive className="size-3" aria-hidden="true" />
                  </button>
                )}
              </li>
            ))}
          </ul>
          {archived.length > 0 && (
            <div className="space-y-1">
              <p className="text-xs text-subtle">{tr("Archived", "Arquivadas")}</p>
              <ul className="flex flex-wrap gap-1.5">
                {archived.map((o) => (
                  <li key={o.id} className="inline-flex items-center gap-1 rounded-md border border-dashed border-border-soft px-1.5 py-0.5 text-xs text-muted line-through decoration-muted/60">
                    {o.label}
                    {manages && (
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void toggle(o, false)}
                        aria-label={tr(`Restore ${o.label}`, `Restaurar ${o.label}`)}
                        title={tr("Restore", "Restaurar")}
                        className="rounded p-0.5 no-underline hover:bg-hover hover:text-fg"
                      >
                        <RotateCcw className="size-3" aria-hidden="true" />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {canAdd ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                add();
              }}
              className="flex items-center gap-1.5"
            >
              <input
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                maxLength={80}
                placeholder={tr("New option, e.g. Zone 8", "Nova opção, por exemplo Zona 8")}
                aria-label={tr(`New option in ${field.label}`, `Nova opção em ${field.label}`)}
                className="h-7 w-56 min-w-0 rounded-md border border-border bg-surface px-2 text-xs focus:border-primary focus:outline-none"
              />
              <button type="submit" disabled={!label.trim() || busy !== null} className={cn("inline-flex h-7 items-center gap-1 rounded-pill px-2.5 text-xs font-semibold text-primary-fg hover:bg-hover", (!label.trim() || busy !== null) && "opacity-50")}>
                <Plus className="size-3.5" aria-hidden="true" /> {tr("Add", "Cadastrar")}
              </button>
            </form>
          ) : (
            field.kind !== "cascade" && (
              <p className="text-xs text-muted">
                {field.scope === "organization"
                  ? tr("Only an admin can add options to this field.", "Só um admin cadastra opções neste campo.")
                  : tr("Only the team tech lead can add options to this field.", "Só o tech lead do time cadastra opções neste campo.")}
              </p>
            )
          )}
          {manages && (field.kind === "select" || field.kind === "multiselect") && (
            <div className="flex flex-col gap-0.5">
              <Switch
                checked={Boolean(field.open_options)}
                disabled={busy !== null}
                onChange={(on) =>
                  void run(
                    "open",
                    () => work.patchField(field.id, { open_options: on }),
                    on ? tr("Team members can add options from items.", "Pessoas do time podem cadastrar opções pelo item.") : tr("Only field managers can add options.", "Só quem configura o campo cadastra opções."),
                  )
                }
                label={tr("Team members can add options directly from items", "Pessoas do time podem cadastrar opções pelo próprio item")}
                showLabel
              />
              <span className="pl-11 text-xs text-muted">
                {field.scope === "organization"
                  ? tr("Archiving and restoring remain restricted to admins.", "Arquivar e restaurar continua com os admins.")
                  : tr("Archiving and restoring remain restricted to the tech lead.", "Arquivar e restaurar continua com o tech lead.")}
              </span>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

export function FieldsSettings({ teamId, fields }: { teamId: Id; fields: FieldDefinition[] }) {
  const { tr } = useI18n();
  if (!fields.length) return <p className="text-[13px] text-muted">{tr("No custom fields.", "Sem campos próprios.")}</p>;
  return (
    <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
      {fields.map((field) => (
        <FieldRow key={String(field.id)} field={field} teamId={teamId} />
      ))}
    </ul>
  );
}
