// Contract of the investigation runtime as the gateway exposes it on the workspace origin
// (docs/pi.md, ADR 0005): /api/session, /prompt, /interrupt, /api/event (SSE), /api/info,
// plus the gateway's /kubbi/approvals, /kubbi/dashboards and /kubbi/workspaces.
import { tr } from "../i18n";
import { ApiError } from "../lib/errors";
import { request } from "./client";
import { type ModelChoice, toChoice } from "./models";

export type SessionStatus = "idle" | "running" | "error" | string;

export interface RuntimeSession {
  id: string;
  title: string;
  status: SessionStatus;
  /** Extended contract (when present): ISO dates of the session. */
  created_at?: string | null;
  updated_at?: string | null;
  /** ADR 0006 (when present): model and provider the session runs on, and its cost so far. */
  /** ADR 0006: the model of the person's last turn (measured use or newest ticket), for the picker. */
  platform_model?: { provider_id: number | string; provider_name?: string | null; model: string } | null;
  model?: string | null;
  provider?: string | null;
  provider_id?: string | number | null;
  cost_cents?: number | null;
  /** ADR 0016 (the Chat): where the AI's code runs for this conversation. */
  code_placement?: "auto" | "cluster" | "local";
}

export type ToolStatus = "ok" | "error" | "denied" | string;

/** A persisted tool call (extended contract). */
export interface ToolRecord {
  id?: string;
  name: string;
  tool?: string;
  /** Arguments as sanitized by the runtime. */
  args?: Record<string, unknown> | null;
  status?: ToolStatus;
  duration_ms?: number | null;
  /** Truncated stdout/stderr of python/bash. */
  output?: string | null;
  started_at?: string | null;
  /** Number of transcript messages before the call (docs/pi.md, `steps[]`). */
  anchor?: number;
  exit_code?: number | null;
  /** ADR 0016: files the code left in ./saida. */
  files?: OutputFile[];
  /** A change this step asked for (the gateway call waiting for approval). */
  approval_id?: number | null;
}

export interface OutputFile {
  id: number;
  name: string;
  size: number;
  media_type: string;
}

export interface TranscriptMessage {
  role: "user" | "assistant" | "note" | "tool" | string;
  text: string;
  /** Extended contract: tool calls of this turn, or the fields of a role "tool" item. */
  tools?: ToolRecord[];
  id?: string;
  name?: string;
  tool?: string;
  args?: Record<string, unknown> | null;
  status?: ToolStatus;
  duration_ms?: number | null;
  output?: string | null;
  started_at?: string | null;
}

export interface SessionContext extends RuntimeSession {
  messages: TranscriptMessage[];
  /** Persisted tool steps, positioned by `anchor` (extended contract). */
  steps?: ToolRecord[];
}

/** Events of /api/event (SSE "update"). */
export type RuntimeEvent =
  | { type: "snapshot"; messages: TranscriptMessage[]; status: SessionStatus; partial?: string; steps?: ToolRecord[] }
  | { type: "text_delta"; text: string }
  | { type: "text_replace"; text: string }
  | { type: "tool_start"; name: string; tool?: string; id?: string; args?: Record<string, unknown> | null }
  | { type: "tool_end"; name: string; id?: string; status?: ToolStatus; duration_ms?: number; output?: string; files?: OutputFile[]; approval_id?: number }
  | { type: "status"; status: SessionStatus; recovered?: boolean };

export interface ApprovalJob {
  id: string;
  asset_id?: string;
  request: { parameters?: { module?: string; function?: string; parameters?: unknown } };
  created_at?: string | number;
}

export interface Dashboard {
  id: string;
  title: string;
  created_at?: number;
}

export interface Workspace {
  id: string;
  asset_id: string;
  tenant?: string;
  edge?: string;
  url: string;
}

const ROOT = "";

/** Runtime answers without {"detail"}; give the statuses it uses a localized message. */
function runtimeError(error: unknown): never {
  if (error instanceof ApiError) {
    const messages: Record<number, string> = {
      403: tr("The investigation runtime is not available on this origin.", "O runtime de investigação não está disponível nesta origem."),
      404: tr("Investigation not found.", "Investigação não encontrada."),
      409: tr("A message is already running in this investigation.", "Já existe uma mensagem em execução nesta investigação."),
      422: tr("Invalid message (empty or over 8,000 characters).", "Mensagem inválida (vazia ou com mais de 8.000 caracteres)."),
      429: tr("Capacity is busy. Try again shortly.", "Capacidade ocupada. Tente novamente em instantes."),
      503: tr("The runtime is restarting. Try again shortly.", "O runtime está reiniciando. Tente novamente em instantes."),
    };
    const message = messages[error.status];
    if (message && !error.code) throw new ApiError(error.status, null, message);
  }
  throw error;
}

const call = async <T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> => {
  try {
    return await request<T>(method, path, { base: ROOT, body: method === "POST" ? (body ?? {}) : undefined });
  } catch (error) {
    runtimeError(error);
  }
};

export const runtime = {
  sessions: async () => (await call<{ data: RuntimeSession[] }>("GET", "/api/session")).data,
  create: async () => (await call<{ data: RuntimeSession }>("POST", "/api/session", {})).data,
  context: async (id: string) => (await call<{ data: SessionContext }>("GET", `/api/session/${encodeURIComponent(id)}/context`)).data,
  /** The id makes a retry idempotent on the runtime side. */
  /** `model_choice` (ADR 0006) goes with each prompt; the gateway resolves it in the SOC area and injects a run ticket. */
  prompt: (id: string, text: string, requestId: string, choice?: ModelChoice | null) =>
    call<unknown>("POST", `/api/session/${encodeURIComponent(id)}/prompt`, { text, id: requestId, ...(choice ? { model_choice: toChoice(choice) } : {}) }),
  interrupt: (id: string) => call<unknown>("POST", `/api/session/${encodeURIComponent(id)}/interrupt`, {}),
  info: () => call<Record<string, unknown>>("GET", "/api/info"),
  eventsUrl: (id: string) => `/api/event?session=${encodeURIComponent(id)}`,
  approvals: async () => (await call<{ data: ApprovalJob[] }>("GET", "/kubbi/approvals")).data,
  decide: (jobId: string, decision: "approve" | "reject") => call<unknown>("POST", `/kubbi/approvals/${encodeURIComponent(jobId)}`, { decision }),
  dashboards: async () => (await call<{ data: Dashboard[] }>("GET", "/kubbi/dashboards")).data,
  dashboardUrl: (id: string) => `/kubbi/dashboards/${encodeURIComponent(id)}`,
  workspaces: async () => (await call<{ workspaces: Workspace[] }>("GET", "/kubbi/workspaces")).workspaces,
};
