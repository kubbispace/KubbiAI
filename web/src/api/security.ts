// Native Security Surface & Dual-Graph Engine API client (Asset Graph, Evidence Store, Findings, Investigations, Target Scopes).
import { http } from "./client";
import type { Id } from "./types";

export type AssetType = "root_domain" | "subdomain" | "host" | "ip" | "port" | "url" | "service" | "repo";
export type ScopeKind = "domain" | "cidr" | "host" | "url_prefix";
export type ScopeEffect = "allow" | "deny";
export type FindingSeverity = "critical" | "high" | "medium" | "low" | "info";
export type FindingStatus = "open" | "confirmed" | "in_progress" | "mitigated" | "verified_fixed" | "false_positive" | "risk_accepted";
export type InvestigationKind = "soc_incident" | "host_triage" | "appsec_review" | "redteam_assessment";
export type NodeKind = "goal" | "hypothesis" | "check" | "fact" | "finding" | "counterevidence" | "side_question" | "mitigation";

export interface SecuritySummary {
  assets_total: number;
  assets_by_type: Record<string, number>;
  findings_total: number;
  findings_open: number;
  findings_by_severity: Record<string, number>;
  investigations_total: number;
  investigations_active: number;
  pending_verifications: number;
  open_questions: number;
  scopes_total: number;
  artex_connected: boolean;
}

export interface TargetScope {
  id: number;
  team_id: number;
  edge: string | null;
  kind: ScopeKind;
  pattern: string;
  effect: ScopeEffect;
  notes: string | null;
  created_by: string;
  created_at: string | null;
}

export interface ScopeCheckResult {
  target: string;
  allowed: boolean;
  reason: string;
  matched_scope_id: number | null;
  matched_pattern: string | null;
}

export interface SecurityAsset {
  id: number;
  team_id: number;
  edge: string | null;
  type: AssetType;
  value: string;
  fingerprint: string;
  source: string;
  attrs: Record<string, unknown>;
  risk_score: number;
  findings_count: number;
  first_seen_at: string | null;
  last_seen_at: string | null;
}

export interface SecurityAssetEdge {
  id: number;
  team_id: number;
  src_asset_id: number;
  dst_asset_id: number;
  kind: string;
  attrs: Record<string, unknown>;
  created_at: string | null;
}

export interface EvidenceReceipt {
  id: number;
  team_id: number;
  asset_id: number | null;
  investigation_id: number | null;
  finding_id: number | null;
  kind: string;
  title: string;
  summary: string | null;
  payload: Record<string, unknown>;
  content_sha256: string;
  created_by: string;
  created_at: string | null;
}

export interface FindingVerification {
  id: number;
  team_id: number;
  finding_id: number;
  requested_by: string;
  by_agent: boolean;
  status: "pending_approval" | "running" | "verified_fixed" | "still_exposed" | "rejected";
  approved_by: string | null;
  notes: string | null;
  evidence_id: number | null;
  artex_call_id: number | null;
  created_at: string | null;
  decided_at: string | null;
}

export interface SecurityFinding {
  id: number;
  team_id: number;
  asset_id: number | null;
  asset?: { id: number; type: string; value: string; edge: string | null } | null;
  investigation_id: number | null;
  work_item_key: string | null;
  external_source: string | null;
  external_id: string | null;
  title: string;
  vuln_class: string | null;
  severity: FindingSeverity;
  status: FindingStatus;
  poe_level: number;
  summary: string;
  counterevidence: string | null;
  remediation_md: string | null;
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
  verifications?: FindingVerification[];
  evidence?: EvidenceReceipt[];
}

export interface CoverageLedger {
  nodes_total: number;
  goals_total: number;
  goals_done: number;
  hypotheses_total: number;
  hypotheses_resolved: number;
  checks_total: number;
  facts_count: number;
  findings_count: number;
  counterevidence_count: number;
  mitigations_count: number;
  open_questions: number;
  coverage_pct: number;
}

export interface InvestigationNode {
  id: number;
  investigation_id: number;
  kind: NodeKind;
  status: string;
  title: string;
  detail: string | null;
  asset_id: number | null;
  evidence_id: number | null;
  answer: string | null;
  answered_by: string | null;
  answered_at: string | null;
  created_by: string;
  created_at: string | null;
}

export interface InvestigationEdge {
  id: number;
  investigation_id: number;
  src_node_id: number;
  dst_node_id: number;
  kind: string;
  created_at: string | null;
}

export interface SecurityInvestigation {
  id: number;
  team_id: number;
  work_item_key: string | null;
  kind: InvestigationKind;
  title: string;
  goal: string;
  status: string;
  coverage: CoverageLedger;
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
  nodes?: InvestigationNode[];
  edges?: InvestigationEdge[];
  evidence?: EvidenceReceipt[];
  findings?: SecurityFinding[];
}

const base = "/security";

export const securityApi = {
  summary: (teamId?: Id, signal?: AbortSignal) =>
    http.get<SecuritySummary>(`${base}/summary`, teamId ? { team_id: String(teamId) } : undefined, signal),
  scopes: (teamId?: Id, signal?: AbortSignal) =>
    http.get<{ data: TargetScope[] }>(`${base}/scopes`, teamId ? { team_id: String(teamId) } : undefined, signal),
  createScope: (body: { team_id: number; edge?: string; kind: ScopeKind; pattern: string; effect: ScopeEffect; notes?: string }) =>
    http.post<TargetScope>(`${base}/scopes`, body),
  deleteScope: (id: number) => http.del<void>(`${base}/scopes/${id}`),
  checkScope: (body: { team_id?: number; target: string }) => http.post<ScopeCheckResult>(`${base}/scopes/check`, body),

  assets: (params?: { team_id?: string; type?: string; edge?: string; q?: string }, signal?: AbortSignal) =>
    http.get<{ data: SecurityAsset[] }>(`${base}/assets`, params, signal),
  assetGraph: (teamId?: Id, signal?: AbortSignal) =>
    http.get<{ nodes: SecurityAsset[]; edges: SecurityAssetEdge[] }>(`${base}/assets/graph`, teamId ? { team_id: String(teamId) } : undefined, signal),
  createAsset: (body: { team_id: number; edge?: string; type: AssetType; value: string; parent_asset_id?: number; edge_kind?: string }) =>
    http.post<SecurityAsset>(`${base}/assets`, body),
  enrichAsset: (id: number) =>
    http.post<{ asset: SecurityAsset; evidence: EvidenceReceipt; edges_created: number }>(`${base}/assets/${id}/enrich`),

  findings: (params?: { team_id?: string; severity?: string; status?: string; q?: string }, signal?: AbortSignal) =>
    http.get<{ data: SecurityFinding[] }>(`${base}/findings`, params, signal),
  finding: (id: number, signal?: AbortSignal) => http.get<SecurityFinding>(`${base}/findings/${id}`, undefined, signal),
  createFinding: (body: { team_id: number; asset_id?: number; title: string; vuln_class?: string; severity: FindingSeverity; summary: string; poe_level?: number; work_item_key?: string }) =>
    http.post<SecurityFinding>(`${base}/findings`, body),
  patchFinding: (id: number, body: { status?: FindingStatus; severity?: FindingSeverity; counterevidence?: string; work_item_key?: string }) =>
    http.patch<SecurityFinding>(`${base}/findings/${id}`, body),

  requestVerification: (findingId: number, notes: string) =>
    http.post<FindingVerification>(`${base}/findings/${findingId}/verifications`, { notes }),
  approveVerification: (verificationId: number, outcome?: "verified_fixed" | "still_exposed") =>
    http.post<FindingVerification>(`${base}/verifications/${verificationId}/approve`, outcome ? { outcome } : {}),
  rejectVerification: (verificationId: number) =>
    http.post<FindingVerification>(`${base}/verifications/${verificationId}/reject`),

  investigations: (teamId?: Id, signal?: AbortSignal) =>
    http.get<{ data: SecurityInvestigation[] }>(`${base}/investigations`, teamId ? { team_id: String(teamId) } : undefined, signal),
  investigation: (id: number, signal?: AbortSignal) =>
    http.get<SecurityInvestigation>(`${base}/investigations/${id}`, undefined, signal),
  createInvestigation: (body: { team_id: number; work_item_key?: string; kind: InvestigationKind; title: string; goal: string }) =>
    http.post<SecurityInvestigation>(`${base}/investigations`, body),
  addNode: (investigationId: number, body: { kind: NodeKind; status?: string; title: string; detail?: string; parent_node_id?: number; edge_kind?: string }) =>
    http.post<InvestigationNode>(`${base}/investigations/${investigationId}/nodes`, body),
  answerSideQuestion: (investigationId: number, nodeId: number, answer: string) =>
    http.post<InvestigationNode>(`${base}/investigations/${investigationId}/nodes/${nodeId}/answer`, { answer }),

  syncArtex: (teamId: number) =>
    http.post<{ ok: boolean; assets_synced: number; findings_synced: number }>(`${base}/artex/sync`, { team_id: teamId }),
};
