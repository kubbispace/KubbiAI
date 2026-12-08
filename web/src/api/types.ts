// Types that mirror the platform API (/kubbi/platform/api) as served by
// src/kubbiai/platform/routes.py; docs/plataforma.md is the design reference.
// The backend uses integer ids; they stay opaque here (compared with String()).
export type Id = number | string;

export type Role = "po" | "tech_lead" | "dev" | "qa" | "secops";

export interface Membership {
  team_id: Id;
  team: string;
  product_id: Id;
  product: string;
  role: Role;
}

export interface OnboardingState {
  completed: boolean;
  profile?: boolean;
  github?: boolean;
  teams?: boolean;
  keys?: boolean;
}

export interface Me {
  subject: string;
  name: string;
  admin: boolean;
  memberships: Membership[];
  /** v2: profile and onboarding (absent on older gateways). */
  display_name?: string | null;
  email?: string | null;
  onboarding?: OnboardingState;
  github?: { connected: boolean; login?: string | null; available?: boolean };
  /** Same-origin photo (/kubbi/platform/api/avatars/{github_id}). */
  avatar_url?: string | null;
  /** Contact the person filled in (profile): Slack member ID and Google Chat e-mail. */
  slack_user_id?: string | null;
  chat_email?: string | null;
  contact?: PersonContact | null;
}

/** How to reach a person: Slack DM needs the workspace (organization config) and the member ID. */
export interface PersonContact {
  slack?: { team_id: string; user_id: string } | null;
  google_chat?: { email: string } | null;
}

export type StageId =
  | "requisito"
  | "refinamento"
  | "revisao"
  | "execucao"
  | "quality_gate"
  | "dev"
  | "aprovacao"
  | "concluido"
  | "cancelado";

export interface Stage {
  id: StageId | string;
  name: string;
  kind: string;
  gate: string;
}

export interface Pipeline {
  stages: Stage[];
}

export interface HeartbeatCounts {
  ok: number;
  warn: number;
  crit: number;
  error: number;
}

export interface Stats {
  by_stage: Partial<Record<string, number>>;
  my_pending: number;
  unread: number;
  heartbeats: HeartbeatCounts;
}

export interface Product {
  id: Id;
  key: string;
  name: string;
  description?: string;
  jira_project?: string | null;
  /** v2: repository full names (org/repo). */
  repos?: string[];
  /** v2: owning team. */
  team_id?: Id | null;
  dev_workflow?: string | null;
  verify_check?: string | null;
  created_at?: string;
}

export interface ProductInput {
  key: string;
  name: string;
  description?: string;
  team_id?: Id;
  repos?: string[];
  dev_workflow?: string;
  verify_check?: string;
}

export interface Member {
  team_id?: Id;
  subject: string;
  display_name: string;
  role: Role;
  /** v2: GitHub members without a platform account are "convidado". */
  status?: "ativo" | "convidado" | string;
  github_login?: string | null;
  avatar_url?: string | null;
  contact?: PersonContact | null;
}

export interface JoinRequest {
  id: Id;
  team_id?: Id;
  team?: string;
  subject: string;
  display_name?: string;
  status?: "pending" | "approved" | "rejected" | string;
  can_decide?: boolean;
  created_at?: string;
  person?: PersonView | null;
}

/** Directory view of a subject (Directory.view in the backend): name, GitHub login and photo. */
export interface PersonView {
  subject: string;
  display_name: string;
  github_login?: string | null;
  avatar_url?: string | null;
  contact?: PersonContact | null;
}

/* ---------- Organization chart (GET /org) ---------- */

export interface OrgPerson {
  subject?: string | null;
  login?: string | null;
  github_login?: string | null;
  display_name: string;
  role: Role | string;
  status?: "ativo" | "convidado" | string;
  avatar_url?: string | null;
  contact?: PersonContact | null;
}

export interface OrgAgent {
  id: Id;
  name: string;
  stage?: string | null;
  purpose?: string | null;
  enabled: boolean;
  running?: boolean;
  last_run?: { id?: Id; kind?: string; status?: string; started_at?: string | null; finished_at?: string | null } | null;
  last_run_at?: string | null;
}

export interface OrgTeam {
  id: Id;
  name: string;
  slug?: string | null;
  github_slug?: string | null;
  github_org?: string | null;
  source?: string;
  description?: string | null;
  member_count?: number;
  my_role?: Role | null;
  /** False for teams the caller is not in: no people or agents are sent. */
  details_visible?: boolean;
  people?: OrgPerson[];
  members?: OrgPerson[];
  agents?: OrgAgent[];
}

/** One node per GitHub installation, plus a "manual" node for teams without GitHub. */
export interface OrgUnit {
  type?: "github" | "manual" | string;
  installation_id?: Id;
  org: string | null;
  name?: string | null;
  status?: string;
  synced_at?: string | null;
  avatar_url?: string | null;
  teams: OrgTeam[];
}

export interface Team {
  id: Id;
  product_id: Id;
  name: string;
  description: string;
  created_at?: string;
  product?: { id: Id; key: string; name: string };
  member_count?: number;
  /** Only sent to members of the team and to admins. */
  members?: Member[];
  /** v2: where the team comes from. */
  source?: "github" | "manual" | string;
  github_org?: string | null;
  github_slug?: string | null;
  repos?: string[];
  join_requests?: JoinRequest[];
  my_role?: Role | null;
}

export interface Repo {
  full_name: string;
  private?: boolean;
  default_branch?: string;
  html_url?: string;
}

export interface GithubInstallation {
  id: Id;
  org: string;
  repos?: number | string[];
  teams?: number | string[];
  status?: string;
  synced_at?: string | null;
}

/** The GitHub App: configured on the server, or created by an admin through the platform. */
export interface GithubApp {
  source: "server" | "platform";
  name?: string;
  slug?: string | null;
  owner?: string;
  owner_type?: string;
  public?: boolean;
  html_url?: string | null;
}

export interface GithubIntegration {
  configured: boolean;
  user_auth?: boolean;
  install_url?: string | null;
  app?: GithubApp | null;
  can_create_app?: boolean;
  installations: GithubInstallation[];
}

/** A team's repository: from the team on GitHub, or linked in the platform. */
export interface TeamRepoLink {
  full_name: string;
  source: "github" | "manual";
}

export interface PullRequest {
  number: number;
  url: string;
  state: "open" | "closed" | "merged" | string;
  draft?: boolean;
  head_ref?: string;
  head_sha?: string;
}

export interface TeamInput {
  product_id: Id;
  name: string;
  description: string;
}

export interface ChecksSummary {
  pass: number;
  fail: number;
  pending: number;
}

export interface CardSummary {
  key: string;
  title: string;
  /** v2: repository full name (org/repo). */
  repo?: string | null;
  requester_person?: PersonView | null;
  stage: StageId | string;
  status_detail?: string | null;
  created_at?: string;
  product?: { id: Id; key: string; name: string } | null;
  team?: { id: Id; name: string } | null;
  requester: string;
  updated_at: string;
  pr_url?: string | null;
  checks_summary: ChecksSummary;
}

export type ArtifactKind = "spec" | "plan" | "dev_evidence";

export interface Artifact {
  id: Id;
  card_id?: Id;
  kind: ArtifactKind;
  version: number;
  content: unknown;
  author: string;
  created_at: string;
}

export type CheckStatus = "pending" | "pass" | "fail";

export interface Check {
  name: string;
  status: CheckStatus;
  url?: string | null;
  summary?: string | null;
  updated_at?: string;
  /** v2: checks from GitHub vs recorded by hand. */
  source?: "github" | "manual" | string;
}

export interface DevResult {
  criterion: string;
  status: "pass" | "fail";
  detail: string;
}

export interface DevEvidence {
  sha?: string | null;
  results: DevResult[];
}

export type RunKind = "refinement" | "execution" | "implementation" | "heartbeat" | "manual";
export type RunStatus = "queued" | "running" | "succeeded" | "failed";

export interface Run {
  id: Id;
  agent_id?: Id | null;
  card_key?: string | null;
  heartbeat_id?: Id | null;
  requested_by?: string;
  kind: RunKind | string;
  status: RunStatus | string;
  input?: string | null;
  output?: string | null;
  tokens_in?: number | null;
  tokens_out?: number | null;
  cost_cents?: number | null;
  error?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  /** ADR 0006: model and provider the run actually used (resolved at its start). */
  model?: string | null;
  provider_id?: Id | null;
  provider_name?: string | null;
}

export interface PlatformEvent {
  id: Id;
  card_id?: Id | null;
  actor: string;
  actor_person?: PersonView | null;
  type: string;
  data?: Record<string, unknown> | null;
  created_at: string;
}

export type CardAction =
  | "approve_spec"
  | "request_changes"
  | "run_execution"
  | "approve_plan"
  | "set_pr"
  | "record_check"
  | "record_dev_evidence"
  | "approve_release"
  | "reject"
  | "retry";

export interface SpecCriterion {
  id: string;
  /** The whole Markdown block of the item, as written in the spec. */
  text: string;
  verification: "unit" | "integração" | "dev" | string | null;
}

export interface Card extends CardSummary {
  requirement: string;
  /** v2: pull requests linked by branch or title. */
  prs?: PullRequest[];
  jira_key?: string | null;
  /** Latest version of each kind (null when absent). */
  artifacts?: Partial<Record<ArtifactKind, Artifact | null>>;
  /** Every version, newest first. */
  artifact_history?: Artifact[];
  /** Everyone on the card (requester, team, actors) keyed by subject. */
  people?: Record<string, PersonView>;
  /** Acceptance criteria parsed by the server from the latest spec. */
  criteria?: SpecCriterion[];
  checks?: Check[];
  runs?: Run[];
  events?: PlatformEvent[];
  allowed_actions?: (CardAction | string)[];
}

export interface NewCardInput {
  title: string;
  requirement: string;
  product_id?: Id;
  team_id?: Id;
}

export interface CardActionInput {
  action: CardAction;
  comment?: string;
  data?: Record<string, unknown>;
}

export interface Notification {
  id: Id;
  card_key?: string | null;
  /** Who caused it. */
  actor?: string | null;
  actor_person?: PersonView | null;
  title: string;
  body: string;
  read: boolean;
  created_at: string;
}

export interface Agent {
  id: Id;
  team_id: Id;
  name: string;
  purpose: string;
  stage: "refinamento" | "execucao" | null;
  instructions: string;
  model?: string | null;
  /** ADR 0006: provider of the chosen model (null = default resolution). */
  provider_id?: Id | null;
  provider_name?: string | null;
  connector_ids: Id[];
  monthly_budget_cents: number;
  enabled: boolean;
  created_by?: string;
  created_at?: string;
}

/** PATCH body: the team of an agent cannot change. */
export interface AgentFields {
  name?: string;
  purpose?: string;
  stage?: "refinamento" | "execucao" | null;
  instructions?: string;
  model?: string;
  provider_id?: Id | null;
  connector_ids?: Id[];
  monthly_budget_cents?: number;
  enabled?: boolean;
}

export interface AgentInput extends AgentFields {
  team_id: Id;
  name: string;
}

export type HeartbeatStatus = "ok" | "warn" | "crit" | "error";

export interface Heartbeat {
  id: Id;
  agent_id: Id;
  /** Team of the agent (joined by the server). */
  team_id?: Id;
  name: string;
  interval_minutes: number;
  prompt: string;
  enabled: boolean;
  last_run_at?: string | null;
  last_status?: HeartbeatStatus | null;
  next_run_at?: string | null;
  /** ADR 0006: model of the routine (null = the agent's, then the defaults). */
  model?: string | null;
  provider_id?: Id | null;
  created_by?: string;
  /** ADR 0017: how long the same open notice waits before it is sent again. */
  repeat_minutes?: number;
  /** The last notice sent to the creator ("ok" once it normalized). */
  notified_status?: HeartbeatStatus | null;
  notified_at?: string | null;
}

/** PATCH body: the agent of a heartbeat cannot change. */
export interface HeartbeatFields {
  name?: string;
  interval_minutes?: number;
  prompt?: string;
  enabled?: boolean;
  repeat_minutes?: number;
  model?: string | null;
  provider_id?: Id | null;
}

export interface HeartbeatInput extends HeartbeatFields {
  agent_id: Id;
  name: string;
  interval_minutes: number;
  prompt: string;
}

export type AuthScheme = "bearer" | "header" | "basic" | "none";
export type ConnectorKind = "openapi" | "mcp";

export interface OperationParameter {
  name: string;
  in: "path" | "query" | "body" | string;
  required?: boolean;
  type?: string | null;
  enum?: unknown[];
  description?: string;
}

export interface Operation {
  operation_id: string;
  method: string;
  path: string;
  summary?: string | null;
  parameters?: OperationParameter[];
  /** Whether the operation takes a JSON body. */
  body?: "none" | "optional" | "required";
  read_only?: boolean;
  input_schema?: Record<string, unknown>;
  annotations?: Record<string, boolean>;
}

export interface CredentialState {
  scope: "user" | "team";
  subject?: string | null;
  configured: boolean;
}

export interface McpMetadata {
  protocol_version?: string;
  server_info?: { name?: string; version?: string } | null;
  synced_at?: string | null;
}

export interface CatalogConnector {
  id: Id;
  kind?: ConnectorKind;
  name: string;
  base_url?: string;
  team_id?: Id | null;
  auth_scheme?: AuthScheme;
  docs?: string | null;
  my_key: boolean;
}

export interface Connector {
  id: Id;
  kind?: ConnectorKind;
  owner: string;
  team_id?: Id | null;
  name: string;
  base_url: string;
  spec?: string;
  docs?: string | null;
  auth_scheme: AuthScheme;
  auth_header?: string | null;
  created_at?: string;
  operations?: Operation[];
  credentials?: CredentialState[];
  mcp?: McpMetadata;
}

export interface ConnectorInput {
  name: string;
  kind?: ConnectorKind;
  base_url: string;
  spec?: string;
  docs?: string;
  auth_scheme: AuthScheme;
  auth_header?: string;
  team_id?: Id;
}

export type ConnectorCallStatus = "done" | "pending_approval" | "rejected" | "failed";

export interface ConnectorCall {
  id: Id;
  connector_id: Id;
  subject: string;
  operation_id: string;
  method: string;
  path: string;
  request?: unknown;
  status: ConnectorCallStatus | string;
  http_status?: number | null;
  response?: unknown;
  created_at: string;
}

export interface ConnectorCallInput {
  operation_id: string;
  path_params?: Record<string, string | number | boolean>;
  query?: Record<string, string | number | boolean>;
  body?: unknown;
  arguments?: Record<string, unknown>;
}
