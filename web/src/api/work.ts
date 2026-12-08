// Work management ("o Jira da plataforma"), under /kubbi/platform/api/work.
// Contract: docs/arquitetura/contratos/trabalho.md (wave A). Types and statuses are addressed by
// `key`; filters are trees in the body; PATCH needs If-Match and answers 412 version_conflict.
import type { AlertOrigin } from "./alerts";
import { http, listOf, request } from "./client";
import type { Id, PersonView } from "./types";

export type StatusCategory = "triage" | "backlog" | "todo" | "in_progress" | "done" | "cancelled";
export type FieldKind = "text" | "longtext" | "number" | "date" | "datetime" | "bool" | "select" | "multiselect" | "cascade" | "person" | "people" | "team" | "url";
export type ChangeSource = "ui" | "api" | "gate" | "github" | "agent" | "automation" | "bulk";

export interface WorkStatus {
  key: string;
  name: string;
  category: StatusCategory;
  /** Pipeline stages where this status holds; null = neutral (any stage). */
  stages?: string[] | null;
  /** Status the item takes when a gate moves it to these stages. */
  default_for?: string[];
  waiting?: boolean;
  color?: string | null;
}

export interface WorkTransition {
  /** Status key or "*". */
  from: string;
  to: string;
  roles?: string[];
  require_comment?: boolean;
  required_fields?: string[];
}

export interface Workflow {
  team_id?: Id | null;
  own?: boolean;
  name: string;
  statuses: WorkStatus[];
  transitions: WorkTransition[];
  version?: number;
}

export interface ItemType {
  key: string;
  name: string;
  icon?: string | null;
  color?: string | null;
  /** 2 project, 1 epic, 0 story/bug/…, −1 subtask. */
  level: number;
  /** Walks the AI pipeline (stages, gates, PR/checks). */
  pipeline: boolean;
  archived?: boolean;
}

export interface FieldOption {
  id: string;
  label: string;
  color?: string | null;
  /** Cascade: the option this one hangs from. */
  parent_id?: string | null;
  archived?: boolean;
}

export interface FieldDefinition {
  id: Id;
  key: string;
  label: string;
  kind: FieldKind;
  options?: FieldOption[];
  /** Type keys; empty = every type. */
  applies_to?: string[];
  required_for?: { types?: string[]; statuses?: string[] };
  position?: number;
  archived?: boolean;
  scope?: "organization" | "team" | "product";
  team_id?: Id | null;
  product_id?: Id | null;
  /** People of the team may add a choice from the item (select and multiselect). */
  open_options?: boolean;
}

export interface LinkType {
  key: string;
  name?: string;
  outward: string;
  inward: string;
}

export interface Priority {
  value: number;
  name: string;
}

export interface WorkSchema {
  types: ItemType[];
  /** The types this team's space uses (null: every type). */
  space_types?: string[] | null;
  workflow: Workflow;
  fields: FieldDefinition[];
  link_types: LinkType[];
  priorities?: Priority[];
  stages?: string[];
}

/** The item types a space uses (Jira's issue type scheme), and the ready-made choices. */
export interface SpaceTypes {
  team_id: Id;
  types: string[] | null;
  preset: string | null;
  presets: { key: string; name: string; description: string; types: string[] }[];
}

export interface ItemRef {
  key: string;
  title: string;
  type?: string;
  status?: string;
}

export interface WorkItem {
  key: string;
  type: string;
  type_name?: string;
  title: string;
  status: string;
  status_name?: string;
  status_category?: StatusCategory;
  /** Entered the AI pipeline. */
  pipeline?: boolean;
  stage?: string | null;
  stage_name?: string | null;
  team_id?: Id | null;
  product_id?: Id | null;
  repo?: string | null;
  parent_key?: string | null;
  priority?: number | null;
  assignee?: string | null;
  assignee_person?: PersonView | null;
  reporter?: string | null;
  reporter_person?: PersonView | null;
  estimate?: number | null;
  start_date?: string | null;
  due_date?: string | null;
  labels?: string[];
  components?: string[];
  flagged?: boolean;
  flag_reason?: string | null;
  progress?: number | null;
  /** Custom field values by definition key (select = option id, cascade = {parent, child}). */
  fields?: Record<string, unknown>;
  rank?: string | null;
  version: number;
  resolved_at?: string | null;
  created_at?: string;
  updated_at?: string;
  /** Parent as a reference (title for crumbs and chips). */
  parent?: ItemRef | null;
  /** Nearest epic ancestor, sent by the server (the chip on cards and rows). */
  epic?: ItemRef | null;
  /** Direct subtasks: total and done, sent by the server. */
  subtasks?: { total: number; done: number } | null;
  /** Sprint the item is in (null = backlog). */
  sprint_id?: Id | null;
  /** SLA clocks (detail), when a policy applies. */
  sla?: SlaClock[] | null;
}

/* ---------- Wave B (contract §9) ---------- */

export type SprintState = "planning" | "active" | "closed";

export interface SprintSnapshot {
  committed?: number;
  completed?: number;
  completed_items?: number;
  carried?: number;
  carried_items?: number;
  added?: number;
  removed?: number;
}

export interface Sprint {
  id: Id;
  team_id: Id;
  name: string;
  goal?: string | null;
  state: SprintState;
  start_date?: string | null;
  end_date?: string | null;
  /** Points the team expects to deliver. */
  capacity?: number | null;
  started_at?: string | null;
  completed_at?: string | null;
  /** Points in the sprint when it started. */
  committed?: number | null;
  snapshot?: SprintSnapshot | null;
  version: number;
  /** Points in the sprint now (backlog view). */
  points?: number;
}

export interface BacklogData {
  sprints: (Sprint & { items: WorkItem[] })[];
  backlog: { items: WorkItem[]; points: number };
}

export interface SprintInput {
  team_id?: Id;
  name: string;
  goal?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  capacity?: number | null;
}

/** One SLA clock of an item (first response or resolution). */
export interface SlaClock {
  metric: "first_response" | "resolution" | string;
  goal_minutes?: number | null;
  state: "running" | "paused" | "met" | "breached";
  due_at?: string | null;
  remaining_minutes?: number | null;
}

export interface SlaRow {
  key: string;
  title?: string;
  type?: string;
  team_id?: Id;
  assignee?: string | null;
  assignee_person?: PersonView | null;
  priority?: number | null;
  metric: SlaClock["metric"];
  state: SlaClock["state"];
  due_at?: string | null;
  remaining_minutes?: number | null;
  goal_minutes?: number | null;
  /** The alert source that opened the item (ADR 0009). */
  origin?: AlertOrigin | null;
}

export interface Burndown {
  sprint?: Sprint | null;
  days: string[];
  remaining: (number | null)[];
  ideal: (number | null)[];
  scope?: (number | null)[];
  completed?: (number | null)[];
}

export interface Velocity {
  sprints: { id: Id; name: string }[];
  committed: number[];
  completed: number[];
}

export interface Percentiles {
  avg?: number | null;
  p50?: number | null;
  p85?: number | null;
}

export interface CycleReport {
  by_type: { type: string; count: number; lead: Percentiles; cycle: Percentiles }[];
  items: { key: string; type?: string; title?: string; resolved_at: string; lead_days: number; cycle_days: number | null }[];
}

export interface CfdReport {
  days: string[];
  series: { status: string; name: string; category: StatusCategory; values: number[] }[];
}

export interface ThroughputReport {
  buckets: string[];
  values: number[];
  by_type?: Record<string, number[]>;
}

export interface IntakeSuggestion {
  type?: string | null;
  team_id?: Id | null;
  priority?: number | null;
  fields?: Record<string, unknown>;
  duplicates?: { key: string; title: string; score?: number | null }[];
  knowledge?: { ref: string | number; title: string; section_path?: string | null }[];
  source?: "model" | "heuristic";
}

export type IntakeState = "pending" | "accepted" | "rejected" | "merged";

export interface IntakeEntry {
  item: WorkItem & { description_md?: string | null };
  description_md?: string | null;
  reason?: string | null;
  form?: { id: Id; name: string } | null;
  state: IntakeState;
  suggestion?: IntakeSuggestion | null;
}

export interface IntakeFormField {
  /** description_md | priority | due_date | labels | components | cf.<key> */
  field: string;
  label?: string | null;
  help?: string | null;
  required?: boolean;
}

/** SLA policy of a team: goals in minutes per priority ("1".."5"). */
export interface SlaPolicy {
  id: Id;
  team_id: Id;
  name: string;
  types?: string[];
  goals?: Record<string, { first_response_minutes?: number | null; resolution_minutes?: number | null }>;
  enabled?: boolean;
}

export interface IntakeForm {
  id: Id;
  team_id: Id;
  name: string;
  description?: string | null;
  type: string;
  fields: IntakeFormField[];
  enabled: boolean;
  version?: number;
}

export type RuleEvent = "item_created" | "status_changed" | "field_changed" | "comment_added" | "intake_accepted" | "sla_warning" | "sla_breached";

export interface RuleAction {
  kind: "set_field" | "assign" | "add_label" | "comment" | "notify" | "transition" | "send_to_pipeline";
  field?: string;
  value?: unknown;
  /** assign: subject, "@reporter" or null; notify: subjects or @assignee/@reporter/@watchers. */
  to?: string | string[] | null;
  label?: string;
  body?: string;
  title?: string;
  to_status?: string;
}

export interface Rule {
  id: Id;
  team_id: Id;
  name: string;
  enabled: boolean;
  trigger: { event: RuleEvent; to_status?: string | null; field?: string | null };
  condition?: FilterTree | null;
  actions: RuleAction[];
  version: number;
}

export interface RuleRun {
  id?: Id;
  rule_id?: Id;
  key?: string | null;
  event?: string;
  status: "ok" | "failed" | "skipped";
  reason?: string | null;
  actions?: unknown[];
  depth?: number;
  at?: string;
}

export interface RuleTest {
  matches: boolean;
  actions: unknown[];
}

export interface Template {
  id: Id;
  team_id: Id;
  name: string;
  type: string;
  title: string;
  description_md?: string | null;
  priority?: number | null;
  labels?: string[];
  fields?: Record<string, unknown>;
  due_in_days?: number | null;
  children?: { type: string; title: string; description_md?: string | null }[];
  version?: number;
}

export interface Schedule {
  every: "daily" | "weekly" | "monthly";
  at: string;
  weekdays?: number[] | null;
  day?: number | null;
  utc_offset_minutes?: number;
}

export interface Recurrence {
  id: Id;
  team_id: Id;
  template_id: Id;
  schedule: Schedule;
  enabled: boolean;
  next_run_at?: string | null;
}

export interface AvailableTransition {
  to: string;
  name?: string;
  category?: StatusCategory;
  allowed: boolean;
  /** Going there runs the pipeline `reject` (reviewer + comment). */
  reject?: boolean;
  reason?: string | null;
  reason_text?: string | null;
  require_comment?: boolean;
}

export interface ItemLink {
  id: Id;
  type: string;
  direction: "outward" | "inward";
  label?: string;
  key: string;
  title: string;
  status?: string;
  type_key?: string;
}

export interface Attachment {
  id: Id;
  filename: string;
  media_type?: string | null;
  size?: number | null;
  sha256?: string | null;
  uploaded_by?: string | null;
  uploaded_by_person?: PersonView | null;
  created_at?: string;
}

export interface PipelineInfo {
  stage: string;
  status_detail?: string | null;
  pr_url?: string | null;
  release_approved?: boolean;
  allowed_actions?: string[];
  card?: string;
}

export interface Watcher extends PersonView {
  reason?: string;
}

export interface WorkItemDetail extends WorkItem {
  description_md?: string | null;
  /** The alert source that opened the item (ADR 0009). */
  origin?: AlertOrigin | null;
  children?: WorkItem[];
  links?: ItemLink[];
  watchers?: Watcher[];
  watching?: boolean;
  transitions?: AvailableTransition[];
  attachments?: Attachment[];
  pipeline_info?: PipelineInfo | null;
  can_edit?: boolean;
}

export interface WorkComment {
  id: Id;
  author: string;
  author_person?: PersonView | null;
  /** Mentions are inline tokens: @[Nome](subject). */
  body_md: string;
  mentions?: PersonView[];
  created_at: string;
  edited_at?: string | null;
  deleted?: boolean;
}

export interface ItemChange {
  id: Id;
  batch_id?: Id | null;
  actor: string;
  actor_person?: PersonView | null;
  source: ChangeSource | string;
  field: string;
  old?: unknown;
  new?: unknown;
  /** Lists record what entered and left. */
  added?: unknown[];
  removed?: unknown[];
  at: string;
}

export interface FilterRule {
  field: string;
  operator: string;
  value?: unknown;
}

export interface FilterTree {
  op: "and" | "or";
  rules: (FilterRule | FilterTree)[];
}

export interface BoardColumn {
  id: string;
  name: string;
  statuses: string[];
  wip_min?: number | null;
  wip_max?: number | null;
}

export interface QuickFilterDef {
  id: string;
  name: string;
  filter: FilterTree;
}

export interface BoardConfig {
  columns: BoardColumn[];
  swimlane?: { by: string } | null;
  quick_filters?: QuickFilterDef[];
}

export interface SavedView {
  id: Id;
  name: string;
  scope: "private" | "team" | "org";
  team_id?: Id | null;
  owner?: string;
  layout: "list" | "board";
  filter?: FilterTree | null;
  sort?: { field: string; dir?: string }[] | null;
  columns?: string[];
  board?: BoardConfig | null;
  version: number;
  editable?: boolean;
}

export interface SearchPage {
  data: WorkItem[];
  next_cursor?: string | null;
  total?: number;
}

export interface NewItem {
  type: string;
  title: string;
  team_id?: Id;
  description_md?: string;
  parent_key?: string;
  assignee?: string | null;
  priority?: number | null;
  estimate?: number | null;
  fields?: Record<string, unknown>;
  pipeline?: boolean;
  /** For the AI pipeline: the product (and its repository) the AI works on. */
  product_id?: Id;
  repo?: string;
}

/** PATCH body: `fields` merges (null clears a key). */
export interface ItemPatch {
  title?: string;
  description_md?: string;
  assignee?: string | null;
  priority?: number | null;
  estimate?: number | null;
  parent_key?: string | null;
  labels?: string[];
  components?: string[];
  start_date?: string | null;
  due_date?: string | null;
  flagged?: boolean;
  flag_reason?: string | null;
  progress?: number | null;
  sprint_id?: Id | null;
  fields?: Record<string, unknown>;
}

export interface BulkResult {
  key: string;
  ok: boolean;
  error?: string | null;
}

export interface NewView {
  name: string;
  scope: SavedView["scope"];
  team_id?: Id;
  layout: SavedView["layout"];
  filter?: FilterTree;
  sort?: { field: string; dir?: string }[];
  columns?: string[];
  board?: BoardConfig;
}

const base = "/work";
const seg = (value: Id | string) => encodeURIComponent(String(value));
const ifMatch = (version: number) => ({ "If-Match": `"${version}"` });

/** A team's category (label) or component, with how many items carry it. */
export interface Term {
  name: string;
  uses: number;
}
export type TermKind = "label" | "component";

export const work = {
  addOption: (fieldId: Id, label: string) => http.post<{ field: FieldDefinition; option: FieldOption; created: boolean }>(`${base}/config/fields/${fieldId}/options`, { label }),
  patchField: (fieldId: Id, patch: { options?: FieldOption[]; open_options?: boolean; label?: string }) => http.patch<FieldDefinition>(`${base}/config/fields/${fieldId}`, patch),
  terms: (teamId: Id, kind: TermKind, signal?: AbortSignal) => http.get<{ data: Term[] }>(`${base}/terms`, { team_id: String(teamId), kind }, signal),
  archiveTerm: (teamId: Id, kind: TermKind, name: string) => http.del<void>(`${base}/terms`, { team_id: String(teamId), kind, name }),
  schema: (teamId: Id | null | undefined, signal?: AbortSignal) => http.get<WorkSchema>(`${base}/schema`, { team_id: teamId ?? undefined }, signal),
  search: async (body: { filter?: FilterTree; sort?: { field: string; dir?: "asc" | "desc" }[]; cursor?: string | null; limit?: number; view_id?: Id; quick_filters?: string[] }, signal?: AbortSignal): Promise<SearchPage> => {
    const page = await request<SearchPage | WorkItem[]>("POST", `${base}/items/search`, { body, signal });
    return Array.isArray(page) ? { data: page } : { ...page, data: listOf<WorkItem>(page) };
  },
  create: (input: NewItem) => http.post<WorkItemDetail>(`${base}/items`, input),
  get: (key: string, signal?: AbortSignal) => http.get<WorkItemDetail>(`${base}/items/${seg(key)}`, undefined, signal),
  /** Partial update with optimistic concurrency: 412 version_conflict when `version` is stale. */
  patch: (key: string, version: number, patch: ItemPatch) => request<WorkItemDetail>("PATCH", `${base}/items/${seg(key)}`, { body: patch, headers: ifMatch(version) }),
  transitions: async (key: string, signal?: AbortSignal) => listOf<AvailableTransition>(await http.get(`${base}/items/${seg(key)}/transitions`, undefined, signal)),
  transition: (key: string, input: { to_status: string; comment?: string; fields?: Record<string, unknown> }) =>
    http.post<WorkItemDetail>(`${base}/items/${seg(key)}/transitions`, input),
  action: (key: string, action: string, comment?: string, data?: Record<string, unknown>) =>
    http.post<WorkItemDetail>(`${base}/items/${seg(key)}/actions`, { action, ...(comment ? { comment } : {}), ...(data ? { data } : {}) }),
  rank: (key: string, input: { before_key?: string | null; after_key?: string | null }) => http.post<WorkItemDetail>(`${base}/items/${seg(key)}/rank`, input),
  bulk: async (input: { keys: string[]; patch?: ItemPatch; to_status?: string; comment?: string }) => {
    const body = await http.post<{ results?: BulkResult[] } | BulkResult[]>(`${base}/items/bulk`, input);
    return Array.isArray(body) ? body : (body.results ?? listOf<BulkResult>(body));
  },
  comments: async (key: string, signal?: AbortSignal) => listOf<WorkComment>(await http.get(`${base}/items/${seg(key)}/comments`, undefined, signal)),
  comment: (key: string, body_md: string) => http.post<WorkComment>(`${base}/items/${seg(key)}/comments`, { body_md }),
  editComment: (id: Id, body_md: string) => http.patch<WorkComment>(`${base}/comments/${seg(id)}`, { body_md }),
  deleteComment: (id: Id) => http.del<unknown>(`${base}/comments/${seg(id)}`),
  watch: (key: string, on: boolean) => (on ? http.put<unknown>(`${base}/items/${seg(key)}/watchers/me`, {}) : http.del<unknown>(`${base}/items/${seg(key)}/watchers/me`)),
  link: (key: string, input: { type: string; direction: "outward" | "inward"; target_key: string }) => http.post<ItemLink>(`${base}/items/${seg(key)}/links`, input),
  unlink: (linkId: Id) => http.del<unknown>(`${base}/links/${seg(linkId)}`),
  attach: (key: string, file: File) => {
    const data = new FormData();
    data.append("file", file);
    return request<Attachment>("POST", `${base}/items/${seg(key)}/attachments`, { body: data });
  },
  detach: (id: Id) => http.del<unknown>(`${base}/attachments/${seg(id)}`),
  attachmentUrl: (id: Id) => `/kubbi/platform/api${base}/attachments/${seg(id)}`,
  history: async (key: string, signal?: AbortSignal) => {
    const body = await http.get<{ changes?: ItemChange[] } | ItemChange[]>(`${base}/items/${seg(key)}/history`, undefined, signal);
    return Array.isArray(body) ? body : (body.changes ?? []);
  },
  views: async (teamId: Id, signal?: AbortSignal) => listOf<SavedView>(await http.get(`${base}/views`, { team_id: teamId }, signal)),
  createView: (input: NewView) => http.post<SavedView>(`${base}/views`, input),
  patchView: (id: Id, version: number, input: Partial<NewView>) => request<SavedView>("PATCH", `${base}/views/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  /* Wave B */
  backlog: (teamId: Id, signal?: AbortSignal) => http.get<BacklogData>(`${base}/backlog`, { team_id: teamId }, signal),
  sprints: async (teamId: Id, signal?: AbortSignal) => listOf<Sprint>(await http.get(`${base}/sprints`, { team_id: teamId }, signal)),
  createSprint: (input: SprintInput) => http.post<Sprint>(`${base}/sprints`, input),
  patchSprint: (id: Id, version: number, input: Partial<Omit<SprintInput, "team_id">>) => request<Sprint>("PATCH", `${base}/sprints/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  startSprint: (id: Id) => http.post<Sprint>(`${base}/sprints/${seg(id)}/start`),
  completeSprint: (id: Id, input: { unfinished: "backlog" | "sprint"; target_sprint_id?: Id | null; justifications: Record<string, string> }) =>
    http.post<Sprint>(`${base}/sprints/${seg(id)}/complete`, input),
  burndown: (sprintId: Id, signal?: AbortSignal) => http.get<Burndown>(`${base}/reports/burndown`, { sprint_id: sprintId }, signal),
  velocity: (teamId: Id, signal?: AbortSignal) => http.get<Velocity>(`${base}/reports/velocity`, { team_id: teamId, sprints: 6 }, signal),
  cycleTime: (teamId: Id, from: string, signal?: AbortSignal) => http.get<CycleReport>(`${base}/reports/cycle-time`, { team_id: teamId, from }, signal),
  cfd: (teamId: Id, from: string, signal?: AbortSignal) => http.get<CfdReport>(`${base}/reports/cfd`, { team_id: teamId, from }, signal),
  throughput: (teamId: Id, from: string, signal?: AbortSignal) => http.get<ThroughputReport>(`${base}/reports/throughput`, { team_id: teamId, from, bucket: "week" }, signal),
  spaceTypes: (teamId: Id, signal?: AbortSignal) => http.get<SpaceTypes>(`${base}/config/space-types`, { team_id: teamId }, signal),
  putSpaceTypes: (teamId: Id, body: { types?: string[] | null; preset?: string | null }) => http.put<SpaceTypes>(`${base}/config/space-types`, { team_id: teamId, ...body }),
  slaPolicies: async (teamId: Id, signal?: AbortSignal) => listOf<SlaPolicy>(await http.get(`${base}/sla/policies`, { team_id: teamId }, signal)),
  sla: async (teamId: Id, signal?: AbortSignal) => listOf<SlaRow>(await http.get(`${base}/sla`, { team_id: teamId }, signal)),
  intake: async (teamId: Id, state: IntakeState = "pending", signal?: AbortSignal) => listOf<IntakeEntry>(await http.get(`${base}/intake`, { team_id: teamId, state }, signal)),
  acceptIntake: (key: string, input: { type?: string; team_id?: Id; priority?: number | null; fields?: Record<string, unknown>; send_to_pipeline?: boolean; model?: string; provider_id?: Id }) =>
    http.post<WorkItemDetail>(`${base}/intake/${seg(key)}/accept`, input),
  rejectIntake: (key: string, reason: string) => http.post<unknown>(`${base}/intake/${seg(key)}/reject`, { reason }),
  mergeIntake: (key: string, target: string, comment?: string) => http.post<unknown>(`${base}/intake/${seg(key)}/merge`, { target_key: target, ...(comment ? { comment } : {}) }),
  forms: async (teamId?: Id, signal?: AbortSignal) => listOf<IntakeForm>(await http.get(`${base}/intake/forms`, { team_id: teamId }, signal)),
  createForm: (input: Omit<IntakeForm, "id" | "version">) => http.post<IntakeForm>(`${base}/intake/forms`, input),
  patchForm: (id: Id, version: number, input: Partial<Omit<IntakeForm, "id" | "version" | "team_id">>) => request<IntakeForm>("PATCH", `${base}/intake/forms/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  submitForm: (id: Id, input: { title: string; description_md?: string; priority?: number | null; due_date?: string | null; labels?: string[]; components?: string[]; fields?: Record<string, unknown> }) =>
    http.post<WorkItem>(`${base}/intake/forms/${seg(id)}/submit`, input),
  rules: async (teamId: Id, signal?: AbortSignal) => listOf<Rule>(await http.get(`${base}/rules`, { team_id: teamId }, signal)),
  createRule: (input: Omit<Rule, "id" | "version">) => http.post<Rule>(`${base}/rules`, input),
  patchRule: (id: Id, version: number, input: Partial<Omit<Rule, "id" | "version" | "team_id">>) => request<Rule>("PATCH", `${base}/rules/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  testRule: (id: Id, key: string) => http.post<RuleTest>(`${base}/rules/${seg(id)}/test`, { key }),
  ruleRuns: async (id: Id, signal?: AbortSignal) => listOf<RuleRun>(await http.get(`${base}/rules/${seg(id)}/runs`, undefined, signal)),
  templates: async (teamId: Id, signal?: AbortSignal) => listOf<Template>(await http.get(`${base}/templates`, { team_id: teamId }, signal)),
  createTemplate: (input: Omit<Template, "id" | "version" | "team_id" | "type"> & { team_id: Id; type: string }) => http.post<Template>(`${base}/templates`, input),
  patchTemplate: (id: Id, version: number, input: Partial<Omit<Template, "id" | "version" | "team_id" | "type">>) => request<Template>("PATCH", `${base}/templates/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  instantiate: (id: Id, input: { parent_key?: string | null } = {}) => http.post<WorkItemDetail>(`${base}/templates/${seg(id)}/instantiate`, input),
  recurrences: async (teamId: Id, signal?: AbortSignal) => listOf<Recurrence>(await http.get(`${base}/recurrences`, { team_id: teamId }, signal)),
  createRecurrence: (input: { template_id: Id; schedule: Schedule; enabled?: boolean }) => http.post<Recurrence>(`${base}/recurrences`, input),
  patchRecurrence: (id: Id, input: { schedule?: Schedule; enabled?: boolean }) => http.patch<Recurrence>(`${base}/recurrences/${seg(id)}`, input),
  /** Drop on a board column: the server picks the first status of the column the flow allows, then ranks. */
  move: (viewId: Id, input: { key: string; column_id: string; before_key?: string | null; after_key?: string | null }) => http.post<WorkItemDetail>(`${base}/views/${seg(viewId)}/move`, input),
};
