import { Command } from "cmdk";
import {
  BellRing,
  BookMarked,
  Bug,
  Check,
  ChevronDown,
  ChevronsDown,
  ChevronsUp,
  ChevronUp,
  CornerDownRight,
  Equal,
  FolderKanban,
  LifeBuoy,
  type LucideIcon,
  Plus,
  Repeat,
  ShieldAlert,
  Siren,
  SquareCheck,
  UserRound,
  Zap,
} from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import type { Id } from "../../api/types";
import { type FieldDefinition, type FieldOption, type ItemRef, type ItemType, type WorkStatus, work } from "../../api/work";
import { Avatar } from "../../components/Person";
import { Switch } from "../../components/ui/field";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { sameId, useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";
import { cascadeParts, epicTone, fieldText, isEmptyValue, prioritiesList, statusTone } from "./model";

/* ---------- Type, priority, status, epic ---------- */

const TYPE_ICONS: Record<string, LucideIcon> = {
  folder: FolderKanban,
  bolt: Zap,
  bookmark: BookMarked,
  radar: ShieldAlert,
  lifebuoy: LifeBuoy,
  bell: BellRing,
  repeat: Repeat,
  project: FolderKanban,
  epic: Zap,
  story: BookMarked,
  bug: Bug,
  subtask: CornerDownRight,
  incident: Siren,
  siem_alert: ShieldAlert,
  support: LifeBuoy,
  reminder: BellRing,
  recurring: Repeat,
};
const TYPE_TONES: Record<string, string> = {
  project: "text-primary-fg",
  epic: "text-violet",
  story: "text-green-fg",
  bug: "text-critical",
  incident: "text-critical",
  siem_alert: "text-yellow-fg",
  subtask: "text-muted",
};

export function TypeIcon({ type, className }: { type: ItemType | undefined; className?: string }) {
  const Icon = (type && (TYPE_ICONS[type.icon ?? ""] ?? TYPE_ICONS[type.key])) || SquareCheck;
  return <Icon className={cn("size-4 shrink-0", type ? (TYPE_TONES[type.key] ?? "text-primary-fg") : "text-muted", className)} role="img" aria-label={type?.name ?? "Item"} />;
}

const PRIORITY_ICONS: Record<number, [LucideIcon, string]> = {
  1: [ChevronsUp, "text-critical"],
  2: [ChevronUp, "text-critical-fg"],
  3: [Equal, "text-yellow-fg"],
  4: [ChevronDown, "text-primary-fg"],
  5: [ChevronsDown, "text-primary-fg"],
};

export function PriorityIcon({ value, name, className }: { value: number | null | undefined; name?: string; className?: string }) {
  const { tr } = useI18n();
  const meta = value ? PRIORITY_ICONS[value] : undefined;
  if (!meta) return null;
  const [Icon, tone] = meta;
  const label = name ?? prioritiesList().find((p) => p.value === value)?.name ?? "";
  return <Icon className={cn("size-4 shrink-0", tone, className)} role="img" aria-label={tr(`${label} priority`, `Prioridade ${label.toLowerCase()}`)} />;
}

export function StatusPill({ status, fallback, className }: { status: WorkStatus | undefined; fallback?: string | null; className?: string }) {
  return (
    <span className={cn("inline-flex h-5 max-w-full items-center truncate rounded px-1.5 text-xs font-bold", statusTone(status), className)}>
      {status?.name ?? fallback ?? "—"}
    </span>
  );
}

export function EpicChip({ epic, className }: { epic: ItemRef; className?: string }) {
  return (
    <span className={cn("inline-flex h-5 max-w-40 items-center truncate rounded px-1.5 text-xs font-bold", epicTone(epic), className)} title={`${epic.key} · ${epic.title}`}>
      {epic.title}
    </span>
  );
}

/* ---------- People ---------- */

export interface PersonOption {
  subject: string;
  name: string;
  avatar: string | null;
  invited?: boolean;
}

/** People of a team (or of every team I can see), me first. */
export function usePeople(teamId?: Id | null): PersonOption[] {
  const { locale } = useI18n();
  const { me, myName, teams } = useSession();
  return useMemo(() => {
    const out = new Map<string, PersonOption>();
    out.set(me.subject, { subject: me.subject, name: myName, avatar: me.avatar_url ?? null });
    for (const team of teams) {
      if (teamId !== undefined && teamId !== null && !sameId(team.id, teamId)) continue;
      for (const m of team.members ?? [])
        if (!out.has(m.subject)) out.set(m.subject, { subject: m.subject, name: m.display_name, avatar: m.avatar_url ?? null, invited: m.status === "convidado" });
    }
    const [first, ...rest] = [...out.values()];
    return first ? [first, ...rest.sort((a, b) => a.name.localeCompare(b.name, locale))] : [];
  }, [me, myName, teams, teamId, locale]);
}

/** Searchable person list (single or multiple). */
export function PersonList({
  people,
  selected,
  onPick,
  allowNone,
  noneLabel,
}: {
  people: PersonOption[];
  selected: string[];
  onPick: (subject: string | null) => void;
  allowNone?: boolean;
  noneLabel?: string;
}) {
  const { tr } = useI18n();
  const resolvedNoneLabel = noneLabel ?? tr("Unassigned", "Sem responsável");
  return (
    <Command label={tr("People", "Pessoas")} loop>
      <Command.Input autoFocus placeholder={tr("Search person…", "Buscar pessoa…")} className="h-9 w-full border-b border-border-soft bg-transparent px-3 text-[13px] outline-none" />
      <Command.List className="max-h-72 overflow-y-auto p-1">
        <Command.Empty className="px-3 py-4 text-center text-[13px] text-muted">{tr("No one found.", "Ninguém encontrado.")}</Command.Empty>
        {allowNone && (
          <Command.Item value={`__none ${resolvedNoneLabel}`} onSelect={() => onPick(null)} className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px] text-muted">
            <span className="w-4" />
            <UserRound className="size-5 rounded-full bg-gray-soft p-0.5" aria-hidden="true" />
            {resolvedNoneLabel}
          </Command.Item>
        )}
        {people.map((person) => (
          <Command.Item key={person.subject} value={`${person.name} ${person.subject}`} onSelect={() => onPick(person.subject)} className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px]">
            <span className="w-4">{selected.includes(person.subject) && <Check className="size-3.5 text-primary" aria-hidden="true" />}</span>
            <Avatar name={person.name} subject={person.subject} src={person.avatar} invited={person.invited} size={20} decorative />
            <span className="flex-1 truncate">{person.name}</span>
          </Command.Item>
        ))}
      </Command.List>
    </Command>
  );
}

export function PersonPicker({
  value,
  onChange,
  teamId,
  label,
  trigger,
  disabled,
}: {
  value: string | null | undefined;
  onChange: (subject: string | null) => void;
  teamId?: Id | null;
  label: string;
  trigger?: ReactNode;
  disabled?: boolean;
}) {
  const { tr } = useI18n();
  const [open, setOpen] = useState(false);
  const people = usePeople(teamId);
  const { nameOf, avatarOf } = useSession();
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger disabled={disabled} aria-label={label} className="inline-flex min-w-0 items-center gap-1.5 rounded px-1 py-0.5 text-left hover:bg-hover disabled:pointer-events-none">
        {trigger ??
          (value ? (
            <>
              <Avatar name={nameOf(value)} subject={value} src={avatarOf(value)} size={20} decorative />
              <span className="truncate">{nameOf(value)}</span>
            </>
          ) : (
            <span className="text-subtle">{tr("Unassigned", "Sem responsável")}</span>
          ))}
      </PopoverTrigger>
      <PopoverContent className="w-72 p-0">
        <PersonList
          people={people}
          selected={value ? [value] : []}
          allowNone
          onPick={(subject) => {
            setOpen(false);
            if (subject !== (value ?? null)) onChange(subject);
          }}
        />
      </PopoverContent>
    </Popover>
  );
}

/* ---------- Option lists ---------- */

function OptionList({
  options,
  selected,
  onPick,
  multiple,
  label,
  onCreate,
}: {
  options: FieldOption[];
  selected: string[];
  onPick: (id: string | null) => void;
  multiple?: boolean;
  label: string;
  /** When the person may add a choice: creates it and returns its id (null when it failed). */
  onCreate?: (label: string) => Promise<string | null>;
}) {
  const { tr } = useI18n();
  const live = options.filter((o) => !o.archived || selected.includes(o.id));
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const typed = query.trim();
  // An archived choice with the same name is not offered for creation either (it is restored instead).
  const known = typed && options.some((o) => o.label.toLocaleLowerCase() === typed.toLocaleLowerCase());
  return (
    <Command label={label} loop>
      {(live.length > 7 || onCreate) && (
        <Command.Input
          autoFocus
          value={query}
          onValueChange={setQuery}
          placeholder={onCreate ? tr(`Search or create in ${label.toLowerCase()}…`, `Buscar ou criar em ${label.toLowerCase()}…`) : tr(`Search in ${label.toLowerCase()}…`, `Buscar em ${label.toLowerCase()}…`)}
          className="h-9 w-full border-b border-border-soft bg-transparent px-3 text-[13px] outline-none"
        />
      )}
      <Command.List className="max-h-72 overflow-y-auto p-1">
        <Command.Empty className="px-3 py-4 text-center text-[13px] text-muted">{tr("Nothing found.", "Nada encontrado.")}</Command.Empty>
        {!multiple && (
          <Command.Item value={`__none ${tr("clear", "limpar")}`} onSelect={() => onPick(null)} className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px] text-muted">
            <span className="w-4" />
            {tr("Clear", "Limpar")}
          </Command.Item>
        )}
        {live.map((option) => (
          <Command.Item key={option.id} value={`${option.label} ${option.id}`} onSelect={() => onPick(option.id)} className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px]">
            <span className="w-4">{selected.includes(option.id) && <Check className="size-3.5 text-primary" aria-hidden="true" />}</span>
            <span className="flex-1 truncate">{option.label}</span>
          </Command.Item>
        ))}
        {onCreate && typed && !known && (
          <Command.Item
            value={`__create ${typed}`}
            disabled={creating}
            onSelect={async () => {
              setCreating(true);
              const id = await onCreate(typed.slice(0, 80));
              setCreating(false);
              if (id) {
                setQuery("");
                onPick(id);
              }
            }}
            className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px] text-primary-fg"
          >
            <Plus className="size-3.5" aria-hidden="true" />
            <span className="flex-1 truncate">
              {tr("Create", "Criar")} <span className="font-bold">“{typed}”</span>
            </span>
          </Command.Item>
        )}
      </Command.List>
    </Command>
  );
}

/** Multiple choice: toggles are buffered and committed when the popover closes. */
function MultiPicker({ label, value, render, commit, list }: { label: string; value: string[]; render: ReactNode; commit: (next: string[]) => void; list: (draft: string[], toggle: (id: string | null) => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string[]>(value);
  const onOpenChange = (next: boolean) => {
    if (next) setDraft(value);
    else if (draft.join("\u0000") !== value.join("\u0000")) commit(draft);
    setOpen(next);
  };
  const toggle = (id: string | null) => {
    if (id === null) return;
    setDraft((current) => (current.includes(id) ? current.filter((v) => v !== id) : [...current, id]));
  };
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger aria-label={label} className="inline-flex min-w-0 flex-wrap items-center gap-1 rounded px-1 py-0.5 text-left hover:bg-hover">
        {render}
      </PopoverTrigger>
      <PopoverContent className="w-72 p-0">{list(draft, toggle)}</PopoverContent>
    </Popover>
  );
}

const asList = (value: unknown): string[] => (Array.isArray(value) ? value.map(String) : isEmptyValue(value) ? [] : [String(value)]);
const inlineInput =
  "h-7 w-full min-w-0 rounded border border-transparent bg-transparent px-1 text-[13px] hover:border-border-soft focus:border-primary focus:bg-surface focus:outline-none";

/** Inline editor for a custom field, by kind. `onChange` receives the new value (null clears). */
export function FieldEditor({ field: given, value, onChange, disabled, teamId }: { field: FieldDefinition; value: unknown; onChange: (value: unknown) => void; disabled?: boolean; teamId?: Id | null }) {
  const { tr } = useI18n();
  const { nameOf, avatarOf, teams, me, canManageTeam } = useSession();
  const toast = useToast();
  const people = usePeople(teamId);
  const [open, setOpen] = useState(false);
  const [parent, setParent] = useState<string | null>(null);
  // Choices created here show at once, before the schema comes back with them.
  const [extra, setExtra] = useState<FieldOption[]>([]);
  const field = useMemo(() => ({ ...given, options: [...(given.options ?? []), ...extra.filter((e) => !(given.options ?? []).some((o) => o.id === e.id))] }), [given, extra]);
  const text = fieldText(field, value, nameOf, (id) => teams.find((t) => String(t.id) === id)?.name);
  const options = field.options ?? [];
  const emptyText = tr("Empty", "Vazio");
  const empty = <span className="text-subtle">{emptyText}</span>;
  // Whoever configures the field may always add; people of the team when the field is open to it.
  const manages = given.scope === "organization" || !given.scope ? me.admin : canManageTeam(given.team_id ?? teamId);
  const create =
    (given.kind === "select" || given.kind === "multiselect") && (given.open_options || manages)
      ? async (label: string) => {
          try {
            const added = await work.addOption(given.id, label);
            setExtra((x) => [...x, added.option]);
            void queryClient.invalidateQueries({ queryKey: ["work", "schema"] });
            if (added.created) toast.success(tr(`"${added.option.label}" added to ${given.label}.`, `“${added.option.label}” cadastrado em ${given.label}.`));
            return added.option.id;
          } catch (error) {
            toast.error(messageOf(error));
            return null;
          }
        }
      : undefined;

  if (disabled) return <span className="truncate text-[13px]">{text || empty}</span>;

  switch (field.kind) {
    case "bool":
      return <Switch checked={Boolean(value)} onChange={(next) => onChange(next)} label={field.label} />;
    case "number":
      return (
        <input
          key={String(value ?? "")}
          type="number"
          inputMode="decimal"
          aria-label={field.label}
          defaultValue={value === null || value === undefined ? "" : String(value)}
          placeholder={emptyText}
          className={cn(inlineInput, "font-mono")}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
          onBlur={(e) => {
            const raw = e.currentTarget.value.trim();
            const next = raw === "" ? null : Number(raw);
            if (next !== (value ?? null) && (next === null || Number.isFinite(next))) onChange(next);
          }}
        />
      );
    case "date":
    case "datetime":
      return (
        <input
          key={String(value ?? "")}
          type={field.kind === "date" ? "date" : "datetime-local"}
          aria-label={field.label}
          defaultValue={value ? String(value).slice(0, field.kind === "date" ? 10 : 16) : ""}
          className={cn(inlineInput, "font-mono")}
          onBlur={(e) => {
            const next = e.currentTarget.value || null;
            if (next !== (value ? String(value).slice(0, field.kind === "date" ? 10 : 16) : null)) onChange(next);
          }}
        />
      );
    case "text":
    case "url":
      return (
        <input
          key={String(value ?? "")}
          type={field.kind === "url" ? "url" : "text"}
          aria-label={field.label}
          defaultValue={value ? String(value) : ""}
          placeholder={emptyText}
          className={inlineInput}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
          onBlur={(e) => {
            const next = e.currentTarget.value.trim() || null;
            if (next !== (value ?? null)) onChange(next);
          }}
        />
      );
    case "longtext":
      return (
        <textarea
          key={String(value ?? "")}
          aria-label={field.label}
          defaultValue={value ? String(value) : ""}
          placeholder={emptyText}
          rows={2}
          className={cn(inlineInput, "h-auto min-h-7 resize-y py-1")}
          onBlur={(e) => {
            const next = e.currentTarget.value.trim() || null;
            if (next !== (value ?? null)) onChange(next);
          }}
        />
      );
    case "person":
      return <PersonPicker label={field.label} value={value ? String(value) : null} teamId={teamId} onChange={onChange} />;
    case "team": {
      const teamOptions: FieldOption[] = teams.map((t) => ({ id: String(t.id), label: t.name }));
      return (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger aria-label={field.label} className="inline-flex min-w-0 items-center gap-1 rounded px-1 py-0.5 text-left text-[13px] hover:bg-hover">
            {isEmptyValue(value) ? empty : <span className="truncate">{teams.find((t) => String(t.id) === String(value))?.name ?? String(value)}</span>}
          </PopoverTrigger>
          <PopoverContent className="w-72 p-0">
            <OptionList
              label={field.label}
              options={teamOptions}
              selected={isEmptyValue(value) ? [] : [String(value)]}
              onPick={(id) => {
                setOpen(false);
                onChange(id === null ? null : Number(id) || id);
              }}
            />
          </PopoverContent>
        </Popover>
      );
    }
    case "people":
    case "multiselect": {
      const selected = asList(value);
      const isPeople = field.kind === "people";
      return (
        <MultiPicker
          label={field.label}
          value={selected}
          commit={(next) => onChange(next.length ? next : null)}
          render={
            selected.length ? (
              selected.map((id) =>
                isPeople ? (
                  <span key={id} className="inline-flex items-center gap-1 text-[13px]">
                    <Avatar name={nameOf(id)} subject={id} src={avatarOf(id)} size={20} decorative />
                    {nameOf(id)}
                  </span>
                ) : (
                  <span key={id} className="rounded border border-border-soft px-1.5 py-px text-xs">
                    {options.find((o) => o.id === id)?.label ?? id}
                  </span>
                ),
              )
            ) : (
              empty
            )
          }
          list={(draft, toggle) =>
            isPeople ? (
              <PersonList people={people} selected={draft} onPick={toggle} />
            ) : (
              <OptionList label={field.label} options={options} selected={draft} multiple onPick={toggle} onCreate={create} />
            )
          }
        />
      );
    }
    case "cascade": {
      const { parent: top, child } = cascadeParts(value);
      const parents = options.filter((o) => !o.parent_id);
      const children = options.filter((o) => o.parent_id && o.parent_id === (parent ?? top));
      return (
        <Popover
          open={open}
          onOpenChange={(next) => {
            setOpen(next);
            if (next) setParent(null);
          }}
        >
          <PopoverTrigger aria-label={field.label} className="inline-flex min-w-0 items-center gap-1 rounded px-1 py-0.5 text-left text-[13px] hover:bg-hover">
            {text ? <span className="truncate">{text}</span> : empty}
          </PopoverTrigger>
          <PopoverContent className="w-80 p-0">
            {parent === null ? (
              <OptionList
                label={field.label}
                options={parents}
                selected={top ? [top] : []}
                onPick={(id) => {
                  if (id === null) {
                    setOpen(false);
                    onChange(null);
                  } else if (options.some((o) => o.parent_id === id)) setParent(id);
                  else {
                    setOpen(false);
                    onChange({ parent: id });
                  }
                }}
              />
            ) : (
              <div>
                <button type="button" onClick={() => setParent(null)} className="flex h-8 w-full items-center gap-1 border-b border-border-soft px-3 text-left text-xs font-bold text-muted hover:bg-hover">
                  ‹ {options.find((o) => o.id === parent)?.label}
                </button>
                <OptionList
                  label={field.label}
                  options={children}
                  selected={child ? [child] : []}
                  onPick={(id) => {
                    setOpen(false);
                    onChange(id === null ? { parent } : { parent, child: id });
                  }}
                />
              </div>
            )}
          </PopoverContent>
        </Popover>
      );
    }
    default:
      return (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger aria-label={field.label} className="inline-flex min-w-0 items-center gap-1 rounded px-1 py-0.5 text-left text-[13px] hover:bg-hover">
            {text ? <span className="truncate">{text}</span> : empty}
            <ChevronDown className="size-3 shrink-0 opacity-60" aria-hidden="true" />
          </PopoverTrigger>
          <PopoverContent className="w-72 p-0">
            <OptionList
              label={field.label}
              options={options}
              selected={value ? [String(value)] : []}
              onCreate={create}
              onPick={(id) => {
                setOpen(false);
                if (id !== (value ?? null)) onChange(id);
              }}
            />
          </PopoverContent>
        </Popover>
      );
  }
}

/** Priority picker (1 = highest … 5 = lowest). */
export function PriorityPicker({ value, onChange, names }: { value: number | null | undefined; onChange: (value: number | null) => void; names?: { value: number; name: string }[] }) {
  const { tr } = useI18n();
  const [open, setOpen] = useState(false);
  const list = names?.length ? names : prioritiesList();
  const current = list.find((p) => p.value === value);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger aria-label={tr("Priority", "Prioridade")} className="inline-flex items-center gap-1.5 rounded px-1 py-0.5 text-[13px] hover:bg-hover">
        <PriorityIcon value={value} name={current?.name} />
        {current ? current.name : <span className="text-subtle">{tr("No priority", "Sem prioridade")}</span>}
      </PopoverTrigger>
      <PopoverContent className="w-52">
        {list.map((p) => (
          <button
            key={p.value}
            type="button"
            onClick={() => {
              setOpen(false);
              if (p.value !== (value ?? null)) onChange(p.value);
            }}
            className="flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[13px] hover:bg-hover"
          >
            <span className="w-4">{value === p.value && <Check className="size-3.5 text-primary" aria-hidden="true" />}</span>
            <PriorityIcon value={p.value} name={p.name} />
            {p.name}
          </button>
        ))}
      </PopoverContent>
    </Popover>
  );
}
