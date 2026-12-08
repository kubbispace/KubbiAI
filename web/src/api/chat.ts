// The platform's Chat (ADR 0015): the same contract the investigation runtime had (sessions, prompt,
// interrupt, SSE "update" events), served by the platform for everyone. The tools are the person's
// through the tool gateway; a change waits for their approval in /integrations/tools/calls.
import { tr } from "../i18n";
import { ApiError } from "../lib/errors";
import { API_BASE, request } from "./client";
import type { CodePlacement } from "./code";
import { type ModelChoice, toChoice } from "./models";
import type { RuntimeSession, SessionContext } from "./runtime";

export interface ToolApproval {
  id: number;
  source?: "tool" | "connector";
  connector_id?: number;
  kind: string;
  connector: string;
  action: string;
  label: string;
  description: string | null;
  params: Record<string, unknown>;
  by_agent: boolean;
  connection: string | null;
  subject: string;
  created_at: string;
}

const BASE = "/chat";

/** Statuses without a platform code get a localized message. */
function chatError(error: unknown): never {
  if (error instanceof ApiError && !error.code) {
    const messages: Record<number, string> = {
      404: tr("Conversation not found.", "Conversa não encontrada."),
      429: tr("Capacity is busy. Try again shortly.", "Capacidade ocupada. Tente novamente em instantes."),
    };
    if (messages[error.status]) throw new ApiError(error.status, null, messages[error.status]);
  }
  throw error;
}

const call = async <T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> => {
  try {
    return await request<T>(method, path, { body: method === "POST" ? (body ?? {}) : undefined });
  } catch (error) {
    chatError(error);
  }
};

const session = (id: string) => `${BASE}/sessions/${encodeURIComponent(id)}`;

export const chat = {
  sessions: async () => (await call<{ data: RuntimeSession[] }>("GET", `${BASE}/sessions`)).data,
  create: async () => (await call<{ data: RuntimeSession }>("POST", `${BASE}/sessions`, {})).data,
  context: async (id: string) => (await call<{ data: SessionContext }>("GET", `${session(id)}/context`)).data,
  /** The id makes a retry idempotent; the platform resolves the model choice per turn. */
  prompt: (id: string, text: string, requestId: string, choice?: ModelChoice | null, placement?: CodePlacement | null) =>
    call<unknown>("POST", `${session(id)}/prompt`, {
      text,
      id: requestId,
      ...(choice ? { model_choice: toChoice(choice) } : {}),
      ...(placement ? { codigo_em: placement } : {}),
    }),
  interrupt: (id: string) => call<unknown>("POST", `${session(id)}/interrupt`, {}),
  eventsUrl: (id: string) => `${API_BASE}${BASE}/events?session=${encodeURIComponent(id)}`,
  /** Changes waiting for a decision that the person asked for (gateway tools + MCP/OpenAPI connectors). */
  approvals: async (subject: string) => {
    const [tools, connectors] = await Promise.all([
      call<{ data: ToolApproval[] }>("GET", "/integrations/tools/calls/pending").then((r) =>
        r.data.filter((c) => c.subject === subject).map((c) => ({ ...c, source: "tool" as const })),
      ),
      call<{ data: ToolApproval[] }>("GET", "/connector-calls/pending")
        .then((r) =>
          r.data.filter((c) => c.subject === subject).map((c) => ({ ...c, source: "connector" as const })),
        )
        .catch(() => [] as ToolApproval[]),
    ]);
    return [...tools, ...connectors].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  },
  decide: (callId: number, decision: "approve" | "reject", source: "tool" | "connector" = "tool") =>
    call<unknown>(
      "POST",
      source === "connector" ? `/connector-calls/${callId}/${decision}` : `/integrations/tools/calls/${callId}/${decision}`,
      {},
    ),
};
