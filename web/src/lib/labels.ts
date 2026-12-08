import type { CardAction, CheckStatus, HeartbeatStatus, Role, Stage } from "../api/types";
import { tr } from "../i18n";

export type Tone = "blue" | "yellow" | "green" | "gray" | "critical";

/** Used when /pipeline has not loaded yet; the backend list wins when present. */
export const DEFAULT_STAGES: Stage[] = [
  { id: "requisito", get name() { return tr("Requirement", "Requisito"); }, kind: "humano", gate: "" },
  { id: "refinamento", get name() { return tr("AI Refinement", "Refinamento IA"); }, kind: "ia", gate: "" },
  { id: "revisao", get name() { return tr("Team Review", "Revisão do time"); }, kind: "humano", gate: "" },
  { id: "execucao", get name() { return tr("Team AI Execution", "Execução IA do time"); }, kind: "ia", gate: "" },
  { id: "quality_gate", name: "Quality gate", kind: "automatico", gate: "" },
  { id: "dev", get name() { return tr("Dev deploy & tests", "Deploy e testes em dev"); }, kind: "automatico", gate: "" },
  { id: "aprovacao", get name() { return tr("Approval", "Aprovação"); }, kind: "humano", gate: "" },
  { id: "concluido", get name() { return tr("Done", "Concluído"); }, kind: "terminal", gate: "" },
  { id: "cancelado", get name() { return tr("Cancelled", "Cancelado"); }, kind: "terminal", gate: "" },
];

/** Board columns that start collapsed into a narrow rail. */
export const COLD_STAGES = new Set(["concluido", "cancelado"]);

function stageFallbackName(id: string): string {
  switch (id) {
    case "requisito":
      return tr("Requirement", "Requisito");
    case "refinamento":
      return tr("AI Refinement", "Refinamento IA");
    case "revisao":
      return tr("Team Review", "Revisão do time");
    case "execucao":
      return tr("AI Execution", "Execução IA");
    case "quality_gate":
      return "Quality gate";
    case "dev":
      return "Dev";
    case "aprovacao":
      return tr("Approval", "Aprovação");
    case "concluido":
      return tr("Done", "Concluído");
    case "cancelado":
      return tr("Cancelled", "Cancelado");
    default:
      return id;
  }
}

const STAGE_TONES: Record<string, Tone> = {
  requisito: "gray",
  refinamento: "blue",
  revisao: "yellow",
  execucao: "blue",
  quality_gate: "yellow",
  dev: "blue",
  aprovacao: "yellow",
  concluido: "green",
  cancelado: "critical",
};

/** The six stages the home page counts. */
export const HOME_STAGES: { id: string; label: string }[] = [
  { id: "refinamento", get label() { return tr("Refinement", "Refinamento"); } },
  { id: "revisao", get label() { return tr("Team review", "Revisão do time"); } },
  { id: "execucao", get label() { return tr("Execution", "Execução"); } },
  { id: "quality_gate", label: "Quality gate" },
  { id: "dev", label: "Dev" },
  { id: "aprovacao", get label() { return tr("Approval", "Aprovação"); } },
];

export const AI_STAGES = new Set(["refinamento", "execucao"]);

// Same rule as PlatformStore.pending_count: reviewers act on review/approval,
// executors on execution, quality gate and dev.
const REVIEWER_STAGES = new Set(["revisao", "aprovacao"]);
const EXECUTOR_STAGES = new Set(["execucao", "quality_gate", "dev"]);

export function hasPendingAction(role: string | null, stage: string): boolean {
  if (role === "po" || role === "tech_lead") return REVIEWER_STAGES.has(stage);
  if (role === "dev" || role === "qa" || role === "secops") return EXECUTOR_STAGES.has(stage);
  return false;
}

export function stageName(id: string, stages?: Stage[]): string {
  return stages?.find((stage) => stage.id === id)?.name ?? stageFallbackName(id);
}

export function stageTone(id: string): Tone {
  return STAGE_TONES[id] ?? "gray";
}

export function isAiStage(id: string, stages?: Stage[]): boolean {
  const kind = stages?.find((stage) => stage.id === id)?.kind?.toLowerCase();
  if (kind) return kind === "ia" || kind === "ai";
  return AI_STAGES.has(id);
}

export const ROLE_LABELS: Record<Role, string> = {
  po: "PO",
  tech_lead: "Tech lead",
  dev: "Dev",
  qa: "QA",
  secops: "SecOps",
};

export const ROLES = Object.keys(ROLE_LABELS) as Role[];

export function roleLabel(role: string): string {
  return ROLE_LABELS[role as Role] ?? role;
}

export const ACTION_LABELS: Record<CardAction, string> = {
  get approve_spec() { return tr("Approve spec", "Aprovar spec"); },
  get request_changes() { return tr("Request changes", "Pedir ajustes"); },
  get run_execution() { return tr("Run with team AI", "Executar com a IA do time"); },
  get approve_plan() { return tr("Approve plan", "Aprovar plano"); },
  get set_pr() { return tr("Link PR", "Registrar PR"); },
  get record_check() { return tr("Record check", "Registrar check"); },
  get record_dev_evidence() { return tr("Record dev evidence", "Registrar evidência de dev"); },
  get approve_release() { return tr("Approve for production", "Aprovar para produção"); },
  get reject() { return tr("Reject", "Rejeitar"); },
  get retry() { return tr("Try again", "Tentar de novo"); },
};

export const ACTION_ORDER: CardAction[] = [
  "approve_spec",
  "approve_plan",
  "run_execution",
  "set_pr",
  "record_check",
  "record_dev_evidence",
  "approve_release",
  "retry",
  "request_changes",
  "reject",
];

export const CHECK_LABELS: Record<CheckStatus, string> = {
  get pending() { return tr("Pending", "Pendente"); },
  get pass() { return tr("Passed", "Aprovado"); },
  get fail() { return tr("Failed", "Falhou"); },
};
export const CHECK_TONES: Record<CheckStatus, Tone> = { pending: "gray", pass: "green", fail: "critical" };
export const REQUIRED_CHECKS = ["tests", "sast", "review"];
export const CHECK_NAMES: Record<string, string> = {
  get tests() { return tr("Tests", "Testes"); },
  sast: "SAST",
  get review() { return tr("Code review", "Revisão de código"); },
};

export const HEARTBEAT_LABELS: Record<HeartbeatStatus, string> = {
  ok: "OK",
  get warn() { return tr("Warning", "Atenção"); },
  get crit() { return tr("Critical", "Crítico"); },
  get error() { return tr("Error", "Erro"); },
};
export const HEARTBEAT_TONES: Record<HeartbeatStatus, Tone> = { ok: "green", warn: "yellow", crit: "critical", error: "gray" };

export function runStatus(status: string): [string, Tone] {
  switch (status) {
    case "queued":
      return [tr("Queued", "Na fila"), "gray"];
    case "running":
      return [tr("Running", "Em execução"), "blue"];
    case "succeeded":
      return [tr("Succeeded", "Concluído"), "green"];
    case "failed":
      return [tr("Failed", "Falhou"), "critical"];
    default:
      return [status, "gray"];
  }
}

export function runKind(kind: string): string {
  switch (kind) {
    case "refinement":
      return tr("Refinement", "Refinamento");
    case "execution":
      return tr("Execution", "Execução");
    case "implementation":
      return tr("Code", "Código");
    case "heartbeat":
      return "Heartbeat";
    case "manual":
      return "Manual";
    default:
      return kind;
  }
}

export function callStatus(status: string): [string, Tone] {
  switch (status) {
    case "done":
      return [tr("Done", "Concluída"), "green"];
    case "pending_approval":
      return [tr("Awaiting approval", "Aguardando aprovação"), "yellow"];
    case "rejected":
      return [tr("Rejected", "Recusada"), "gray"];
    case "failed":
      return [tr("Failed", "Falhou"), "critical"];
    default:
      return [status, "gray"];
  }
}

export function eventLabel(type: string): string {
  switch (type) {
    case "card_created":
    case "created":
      return tr("created the item", "criou o card");
    case "artifact_added":
      return tr("published an artifact", "publicou um artefato");
    case "dev_failed":
      return tr("recorded evidence with open dev criteria", "registrou evidência com critérios de dev em aberto");
    case "run_discarded":
      return tr("discarded a previous run", "descartou uma execução antiga");
    case "agent_run":
      return tr("ran an agent", "executou um agente");
    case "heartbeat_run":
      return tr("ran a heartbeat", "executou um heartbeat");
    case "stage_changed":
      return tr("changed the stage", "mudou a etapa");
    case "refinement_started":
      return tr("started refinement", "iniciou o refinamento");
    case "refinement_done":
      return tr("finished refinement", "concluiu o refinamento");
    case "assigned":
      return tr("assigned product and team", "atribuiu produto e time");
    case "spec_approved":
    case "approve_spec":
      return tr("approved the spec", "aprovou a spec");
    case "changes_requested":
    case "request_changes":
      return tr("requested changes", "pediu ajustes");
    case "run_execution":
      return tr("requested team AI execution", "pediu a execução com a IA do time");
    case "plan_approved":
    case "approve_plan":
      return tr("approved the plan for the AI to code", "aprovou o plano para a IA programar");
    case "code_pushed":
      return tr("pushed the AI's code to the draft PR", "enviou o código da IA ao PR em rascunho");
    case "run_started":
      return tr("started a run", "iniciou uma execução");
    case "run_queued":
      return tr("queued a run", "colocou uma execução na fila");
    case "run_succeeded":
      return tr("finished a run", "concluiu uma execução");
    case "run_failed":
      return tr("had a failed run", "teve uma execução com falha");
    case "pr_set":
    case "set_pr":
      return tr("linked the PR", "registrou o PR");
    case "check_recorded":
    case "record_check":
      return tr("recorded a check", "registrou um check");
    case "ci_failed":
      return tr("quality gate failed", "falha no quality gate");
    case "dev_evidence_recorded":
    case "record_dev_evidence":
      return tr("recorded dev evidence", "registrou evidência de dev");
    case "release_approved":
    case "approve_release":
      return tr("approved for production", "aprovou para produção");
    case "rejected":
    case "reject":
      return tr("rejected the item", "rejeitou o card");
    case "retry":
      return tr("retried the AI stage", "pediu nova tentativa da etapa de IA");
    case "comment":
    case "commented":
      return tr("commented", "comentou");
    default:
      return type.replace(/_/g, " ");
  }
}

export const AUTH_SCHEMES: Record<string, string> = {
  bearer: "Bearer token",
  get header() { return tr("Custom header", "Cabeçalho próprio"); },
  get basic() { return tr("Basic (username:password)", "Basic (usuário:senha)"); },
  get none() { return tr("None (no auth)", "Nenhuma (sem auth)"); },
};
