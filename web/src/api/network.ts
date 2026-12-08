// Task workspaces' network allowlist (docs/task-workspaces.md §6.1), under /kubbi/platform/api/network.
import { http, request } from "./client";
import type { Id } from "./types";

export type RuleScope = "organization" | "team" | "repository";
export type RulePhase = "prepare" | "agent" | "both";
export type RuleMethods = "read" | "all";
export type RuleDuration = "run" | "days" | "permanent";

export interface NetworkPolicy {
  preset: boolean;
  agent: "off" | "admin" | "teams";
  team_rules: "yes" | "approval" | "no";
  deny: string[];
  max_days: number;
  learning: boolean;
  version: number;
  preset_version?: string;
}

export interface NetworkRule {
  id: Id | string;
  scope: RuleScope | "preset";
  team_id?: Id | null;
  repo?: string | null;
  host: string;
  subdomains: boolean;
  path_prefix?: string | null;
  methods: RuleMethods;
  phase: RulePhase;
  reason: string;
  expires_at?: string | null;
  created_by?: string | null;
}

export interface RuleInput {
  scope: RuleScope;
  team_id?: number | null;
  repo?: string | null;
  host: string;
  subdomains?: boolean;
  path_prefix?: string | null;
  methods?: RuleMethods;
  phase?: RulePhase;
  duration?: RuleDuration;
  days?: number | null;
  reason: string;
}

export interface AccessRequest extends Omit<NetworkRule, "id" | "expires_at" | "created_by"> {
  id: Id;
  requested_by: string;
  duration: RuleDuration;
  days?: number | null;
  status: "pending" | "approved" | "denied" | "cancelled";
  decided_by?: string | null;
  note?: string | null;
  approver: "admin" | "tech_lead";
  created_at: string;
}

export interface Observed {
  id: Id;
  host: string;
  port: number;
  method: string;
  path?: string | null;
  phase: "prepare" | "agent";
  step?: string | null;
  count: number;
  first_seen: string;
  last_seen: string;
  suggestion: { host: string; subdomains: boolean; path_prefix: string | null; methods: RuleMethods };
}

export interface Page<T> {
  data: T[];
  total: number;
  page: number;
}

const base = "/network";

export const network = {
  policy: (signal?: AbortSignal) => http.get<NetworkPolicy>(`${base}/policy`, undefined, signal),
  putPolicy: (policy: Partial<Omit<NetworkPolicy, "version" | "preset_version">>, version?: number) =>
    request<NetworkPolicy>("PUT", `${base}/policy`, { body: policy, headers: version === undefined ? undefined : { "If-Match": `"${version}"` } }),
  rules: (params: { scope?: RuleScope; q?: string; page?: number }, signal?: AbortSignal) =>
    http.get<Page<NetworkRule>>(`${base}/rules`, { scope: params.scope, q: params.q || undefined, page: params.page || undefined }, signal),
  /** A rule that applies now, or (by policy) a request waiting for an admin. */
  addRule: (input: RuleInput) => http.post<{ rule: NetworkRule | null; request: AccessRequest | null }>(`${base}/rules`, input),
  removeRule: (id: Id | string) => http.del<void>(`${base}/rules/${encodeURIComponent(String(id))}`),
  effective: (teamId: Id, repo: string, signal?: AbortSignal) =>
    http.get<{ data: NetworkRule[]; policy: Pick<NetworkPolicy, "agent" | "team_rules" | "preset" | "learning" | "preset_version"> }>(`${base}/effective`, { team_id: teamId, repo }, signal),
  observed: (teamId: Id, repo: string, page = 0, signal?: AbortSignal) => http.get<Page<Observed>>(`${base}/observed`, { team_id: teamId, repo, page: page || undefined }, signal),
  request: (input: RuleInput) => http.post<AccessRequest>(`${base}/requests`, input),
  requests: (status?: AccessRequest["status"], page = 0, signal?: AbortSignal) => http.get<Page<AccessRequest>>(`${base}/requests`, { status, page: page || undefined }, signal),
  decide: (id: Id, input: { approve: boolean; note?: string; duration?: RuleDuration; days?: number }) => http.post<AccessRequest>(`${base}/requests/${encodeURIComponent(String(id))}/decision`, input),
};
