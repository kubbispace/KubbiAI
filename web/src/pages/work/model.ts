import { useQuery } from "@tanstack/react-query";
import type { Id } from "../../api/types";
import { type BoardColumn, type FieldDefinition, type FilterRule, type FilterTree, type ItemType, type StatusCategory, type WorkItem, type WorkSchema, type WorkStatus, work } from "../../api/work";
import { getLocale, t, tr } from "../../i18n";

export const workKeys = {
  all: ["work"] as const,
  schema: (teamId: Id | null | undefined) => ["work", "schema", String(teamId ?? "")] as const,
  items: (body: unknown) => ["work", "items", body] as const,
  item: (key: string) => ["work", "item", key] as const,
  comments: (key: string) => ["work", "comments", key] as const,
  history: (key: string) => ["work", "history", key] as const,
  views: (teamId: Id) => ["work", "views", String(teamId)] as const,
};

export const useWorkSchema = (teamId: Id | null | undefined) =>
  useQuery({ queryKey: workKeys.schema(teamId), queryFn: ({ signal }) => work.schema(teamId, signal), staleTime: 5 * 60_000, retry: false, enabled: teamId !== undefined });

/* ---------- Schema lookups ---------- */

export const PRIORITIES: { value: number; name: string }[] = [
  { value: 1, name: "Highest" },
  { value: 2, name: "High" },
  { value: 3, name: "Medium" },
  { value: 4, name: "Low" },
  { value: 5, name: "Lowest" },
];

export function prioritiesList(): { value: number; name: string }[] {
  return [
    { value: 1, name: tr("Highest", "Muito alta") },
    { value: 2, name: tr("High", "Alta") },
    { value: 3, name: tr("Medium", "Média") },
    { value: 4, name: tr("Low", "Baixa") },
    { value: 5, name: tr("Lowest", "Muito baixa") },
  ];
}

export interface SchemaIndex {
  schema: WorkSchema;
  type: (key: string | null | undefined) => ItemType | undefined;
  status: (key: string | null | undefined) => WorkStatus | undefined;
  /** Statuses of the team's effective workflow, in flow order. */
  statuses: WorkStatus[];
  fieldsFor: (typeKey: string | null | undefined) => FieldDefinition[];
  requiredFor: (typeKey: string, statusKey?: string) => FieldDefinition[];
  /** The workflow has a transition from → to (roles and gates are the server's call). */
  canMove: (from: string, to: string) => boolean;
  /** Transition into `to` asks for a comment. */
  needsComment: (from: string, to: string) => boolean;
  priorities: { value: number; name: string }[];
  priorityName: (value: number | null | undefined) => string;
}

export function indexSchema(schema: WorkSchema): SchemaIndex {
  const types = schema.types ?? [];
  const statuses = schema.workflow?.statuses ?? [];
  const transitions = schema.workflow?.transitions ?? [];
  const fields = [...(schema.fields ?? [])].filter((f) => !f.archived).sort((a, b) => (a.position ?? 0) - (b.position ?? 0));
  const applies = (f: FieldDefinition, typeKey: string | null | undefined) => !f.applies_to?.length || (typeKey ? f.applies_to.includes(typeKey) : false);
  const transition = (from: string, to: string) => transitions.find((t) => t.to === to && (t.from === "*" || t.from === from));
  return {
    schema,
    type: (key) => types.find((t) => t.key === key),
    status: (key) => statuses.find((s) => s.key === key),
    statuses,
    fieldsFor: (typeKey) => fields.filter((f) => applies(f, typeKey)),
    requiredFor: (typeKey, statusKey) =>
      fields.filter((f) => applies(f, typeKey) && (f.required_for?.types?.includes(typeKey) || (statusKey ? f.required_for?.statuses?.includes(statusKey) : false))),
    canMove: (from, to) => from === to || (transitions.length ? Boolean(transition(from, to)) : statuses.some((s) => s.key === to)),
    needsComment: (from, to) => Boolean(transition(from, to)?.require_comment),
    get priorities() {
      return schema.priorities?.length ? schema.priorities : prioritiesList();
    },
    priorityName: (value) => (schema.priorities?.length ? schema.priorities : prioritiesList()).find((p) => p.value === value)?.name ?? tr("No priority", "Sem prioridade"),
  };
}

/* ---------- Status and categories ---------- */

export const CATEGORY_LABEL: Record<StatusCategory, string> = {
  triage: "Triage",
  backlog: "Backlog",
  todo: "To do",
  in_progress: "In progress",
  done: "Done",
  cancelled: "Cancelled",
};

export function categoryLabel(category: StatusCategory): string {
  switch (category) {
    case "triage":
      return tr("Triage", "Triagem");
    case "backlog":
      return "Backlog";
    case "todo":
      return tr("To do", "A fazer");
    case "in_progress":
      return tr("In progress", "Em andamento");
    case "done":
      return tr("Done", "Concluído");
    case "cancelled":
      return tr("Cancelled", "Cancelado");
  }
}

/** Classes for the status pill (tokens only: no injected colours). */
export function statusTone(status: WorkStatus | undefined): string {
  if (!status) return "bg-gray-soft text-muted";
  if (status.waiting) return status.key === "blocked" ? "bg-critical-soft text-critical-fg" : "bg-yellow-soft text-yellow-fg";
  switch (status.category) {
    case "in_progress":
      return "bg-primary-soft text-primary-fg";
    case "done":
      return "bg-green-soft text-green-fg";
    case "cancelled":
      return "bg-gray-soft text-subtle line-through";
    default:
      return "bg-gray-soft text-muted";
  }
}

export const isClosed = (status: WorkStatus | undefined) => status?.category === "done" || status?.category === "cancelled";

/** Board columns when the team has no saved board: one per group of categories, cancelled ones left out. */
export function defaultColumns(index: SchemaIndex): BoardColumn[] {
  const pick = (test: (s: WorkStatus) => boolean) => index.statuses.filter(test).map((s) => s.key);
  const columns: BoardColumn[] = [
    { id: "backlog", name: "Backlog", statuses: pick((s) => s.category === "triage" || s.category === "backlog") },
    { id: "a_fazer", name: tr("To do", "A fazer"), statuses: pick((s) => s.category === "todo") },
    { id: "andamento", name: tr("In progress", "Em andamento"), statuses: pick((s) => s.category === "in_progress" && !s.waiting) },
    { id: "aguardando", name: tr("Waiting", "Aguardando"), statuses: pick((s) => Boolean(s.waiting)) },
    { id: "concluido", name: tr("Done", "Concluído"), statuses: pick((s) => s.category === "done") },
  ];
  return columns.filter((c) => c.statuses.length);
}

/* ---------- Epic colours ---------- */

const EPIC_TONES = ["bg-violet/12 text-violet", "bg-primary-soft text-primary-fg", "bg-green-soft text-green-fg", "bg-yellow-soft text-yellow-fg", "bg-critical-soft text-critical-fg", "bg-gray-soft text-fg"];

export function epicTone(epic: { key: string }): string {
  let hash = 0;
  for (const c of epic.key) hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
  return EPIC_TONES[hash % EPIC_TONES.length] ?? "";
}

/* ---------- Filters (trees in the request body, never in the URL) ---------- */

export type QuickFilter = "mine" | "recent" | "no_team";

export const QUICK_FILTERS: { id: QuickFilter; label: string }[] = [
  { id: "mine", label: "Assigned to me" },
  { id: "recent", label: "Recent" },
  { id: "no_team", label: "No team" },
];

export function quickFiltersList(): { id: QuickFilter; label: string }[] {
  return [
    { id: "mine", label: tr("Assigned to me", "Atribuído para mim") },
    { id: "recent", label: tr("Recent", "Recentes") },
    { id: "no_team", label: tr("No team", "Sem time") },
  ];
}

/** "Times envolvidos" (multiselect of teams), when the schema has one. */
export function teamsField(fields: FieldDefinition[]): FieldDefinition | undefined {
  return fields.find((f) => f.key === "times_envolvidos") ?? fields.find((f) => f.kind === "team");
}

export interface ClientFilter {
  quick: QuickFilter[];
  people: string[];
  types: string[];
  epicKey: string | null;
  q: string;
}

export function filterTree(teamId: Id, f: ClientFilter, teams: FieldDefinition | undefined, extra: FilterTree[] = []): FilterTree {
  const rules: (FilterRule | FilterTree)[] = [{ field: "team_id", operator: "eq", value: Number(teamId) || teamId }];
  if (f.quick.includes("mine")) rules.push({ field: "assignee", operator: "eq", value: "@me" });
  if (f.quick.includes("recent")) rules.push({ field: "updated_at", operator: "gte", value: "-1d" });
  if (f.quick.includes("no_team") && teams) rules.push({ field: `cf.${teams.key}`, operator: "is_empty" });
  if (f.people.length) rules.push({ field: "assignee", operator: "in", value: f.people });
  if (f.types.length) rules.push({ field: "type", operator: "in", value: f.types });
  if (f.epicKey) rules.push({ op: "or", rules: [{ field: "ancestor", operator: "eq", value: f.epicKey }, { field: "key", operator: "eq", value: f.epicKey }] });
  if (f.q.trim()) rules.push({ op: "or", rules: [{ field: "text", operator: "contains", value: f.q.trim() }, { field: "key", operator: "eq", value: f.q.trim().toUpperCase() }] });
  return { op: "and", rules: [...rules, ...extra] };
}

/* ---------- Grouping (swimlanes, list groups) ---------- */

export type GroupBy = "none" | "epic" | "assignee" | "priority" | "status" | "type";

export const GROUP_LABEL: Record<GroupBy, string> = { none: "None", epic: "Epic", assignee: "Assignee", priority: "Priority", status: "Status", type: "Type" };

export function groupLabel(by: GroupBy): string {
  switch (by) {
    case "none":
      return t("common.none");
    case "epic":
      return tr("Epic", "Épico");
    case "assignee":
      return tr("Assignee", "Responsável");
    case "priority":
      return tr("Priority", "Prioridade");
    case "status":
      return "Status";
    case "type":
      return tr("Type", "Tipo");
  }
}

export interface Group<T> {
  id: string;
  label: string;
  items: T[];
}

export function groupItems(items: WorkItem[], by: GroupBy, index: SchemaIndex, nameOf: (s: string) => string, locale?: string): Group<WorkItem>[] {
  if (by === "none") return [{ id: "all", label: "", items }];
  const groups = new Map<string, Group<WorkItem>>();
  const put = (id: string, label: string, item: WorkItem) => {
    const group = groups.get(id) ?? { id, label, items: [] };
    group.items.push(item);
    groups.set(id, group);
  };
  for (const item of items) {
    if (by === "epic") put(item.epic?.key ?? "", item.epic ? item.epic.title : tr("No epic", "Sem épico"), item);
    else if (by === "assignee") put(item.assignee ?? "", item.assignee ? (item.assignee_person?.display_name ?? nameOf(item.assignee)) : tr("Unassigned", "Sem responsável"), item);
    else if (by === "priority") put(String(item.priority ?? 9), item.priority ? index.priorityName(item.priority) : tr("No priority", "Sem prioridade"), item);
    else if (by === "type") put(item.type, index.type(item.type)?.name ?? item.type, item);
    else put(item.status, index.status(item.status)?.name ?? item.status_name ?? item.status, item);
  }
  const order = (g: Group<WorkItem>) => {
    if (by === "priority") return Number(g.id);
    if (by === "status") return index.statuses.findIndex((s) => s.key === g.id);
    if (by === "type") return -(index.type(g.id)?.level ?? 0);
    return g.id === "" ? Number.MAX_SAFE_INTEGER : 0;
  };
  const loc = locale ?? getLocale();
  return [...groups.values()].sort((a, b) => order(a) - order(b) || a.label.localeCompare(b.label, loc));
}

/* ---------- Rank ---------- */

export const byRank = (a: WorkItem, b: WorkItem) => (a.rank ?? "~").localeCompare(b.rank ?? "~") || a.key.localeCompare(b.key, getLocale(), { numeric: true });

/* ---------- Mentions: @[Nome](subject) ---------- */

export const MENTION = /@\[([^\]]{1,80})\]\(([^)\s]{1,200})\)/g;

/** Markdown with mention tokens shown as bold "@Nome". */
export function mentionsToMarkdown(body: string): string {
  return body.replace(MENTION, (_, name: string) => `**@${name.replace(/[*_`]/g, "")}**`);
}

/* ---------- Field values ---------- */

export function isEmptyValue(value: unknown): boolean {
  if (value === undefined || value === null || value === "") return true;
  if (Array.isArray(value)) return value.length === 0;
  if (typeof value === "object") return !(value as { parent?: unknown }).parent;
  return false;
}

export function optionLabel(field: FieldDefinition, id: unknown): string {
  return field.options?.find((o) => o.id === String(id))?.label ?? String(id);
}

/** Cascade value {parent, child?} (arrays from older answers are accepted). */
export function cascadeParts(value: unknown): { parent: string | null; child: string | null } {
  if (Array.isArray(value)) return { parent: value[0] ? String(value[0]) : null, child: value[1] ? String(value[1]) : null };
  if (value && typeof value === "object") {
    const v = value as { parent?: unknown; child?: unknown };
    return { parent: v.parent ? String(v.parent) : null, child: v.child ? String(v.child) : null };
  }
  return { parent: null, child: null };
}

/** Text for a custom field value (list cells, history, conflicts). */
export function fieldText(field: FieldDefinition, value: unknown, nameOf: (s: string) => string, teamName?: (id: string) => string | undefined): string {
  if (isEmptyValue(value)) return "";
  switch (field.kind) {
    case "select":
      return optionLabel(field, value);
    case "multiselect":
      return (Array.isArray(value) ? value : [value]).map((v) => optionLabel(field, v)).join(", ");
    case "team":
      return (Array.isArray(value) ? value : [value]).map((v) => teamName?.(String(v)) ?? optionLabel(field, v)).join(", ");
    case "cascade": {
      const { parent, child } = cascadeParts(value);
      return [parent, child]
        .filter(Boolean)
        .map((v) => optionLabel(field, v))
        .join(" › ");
    }
    case "person":
      return nameOf(String(value));
    case "people":
      return (Array.isArray(value) ? value : [value]).map((v) => nameOf(String(v))).join(", ");
    case "bool":
      return value ? t("common.yes") : t("common.no");
    case "date":
      return formatDay(String(value));
    case "datetime":
      return new Date(String(value)).toLocaleString(getLocale(), { dateStyle: "short", timeStyle: "short" });
    case "number":
      return Number(value).toLocaleString(getLocale());
    default:
      return String(value);
  }
}

export function formatDay(value: string | null | undefined): string {
  if (!value) return "";
  const [y, m, d] = value.slice(0, 10).split("-");
  if (!y || !m || !d) return value;
  return getLocale() === "pt-BR" ? `${d}/${m}/${y}` : `${y}-${m}-${d}`;
}

export const isOverdue = (item: WorkItem, status: WorkStatus | undefined) =>
  Boolean(item.due_date && !isClosed(status) && item.due_date.slice(0, 10) < new Date().toISOString().slice(0, 10));
