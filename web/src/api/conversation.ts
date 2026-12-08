// An item's conversation with its AI (ADR 0008): the snapshot, the live feed (SSE) and the actions.
import { API_BASE, http } from "./client";
import type { ModelChoice } from "./models";
import type { PersonView } from "./types";

const seg = (value: string | number) => encodeURIComponent(String(value));

export type TurnKind = "refinement" | "execution" | "reply" | "implementation";
export type TurnStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type DocumentKind = "spec" | "plan";

export interface TurnStep {
  step_id: number;
  name: string;
  label: string;
  status: "running" | "ok" | "error" | string;
  detail?: string;
  duration_ms?: number;
  /** A code step (docs/task-workspaces.md): the tool, what it acted on, and in which repository. */
  tool?: string;
  target?: string;
  repo?: string;
}

export interface ConversationMessage {
  type: "message";
  id: number;
  author: string;
  author_person?: PersonView | null;
  body: string;
  status: "sent" | "queued" | "cancelled";
  at: string | null;
}

export interface Turn {
  type: "turn";
  run_id: number;
  kind: TurnKind;
  status: TurnStatus;
  note: string;
  error: string | null;
  stopped: boolean;
  /** The version this turn wrote and that was applied. */
  document: { kind: DocumentKind; version: number } | null;
  /** Characters of a document written but not applied (stopped, failed or overtaken). */
  draft_chars: number;
  model: string | null;
  provider_name: string | null;
  requested_by: string;
  requested_by_person?: PersonView | null;
  messages: number[];
  steps: TurnStep[];
  at: string | null;
  finished_at: string | null;
  tokens?: number;
  cost_cents?: number;
  /** Set by the live feed while the turn works (the snapshot rebuilds them for a turn in progress). */
  live_note?: string;
  live_document?: string;
  document_kind?: DocumentKind | null;
  discarded?: string | null;
}

export interface QueuedMessage {
  id: number;
  author: string;
  author_person?: PersonView | null;
  body: string;
  at: string | null;
  mine: boolean;
}

export interface ConversationSnapshot {
  key: string;
  stage: string;
  /** Last sequence of the item's live feed included here: follow from it. */
  seq: number;
  requirement: { author: string; author_person?: PersonView | null; body: string; at: string | null };
  timeline: Array<ConversationMessage | Turn>;
  active: Turn | null;
  queue: QueuedMessage[];
  /** The document a turn may write in the current stage (null: answers only). */
  document: DocumentKind | null;
  can_send: boolean;
  failed: boolean;
}

/** Events of `…/conversation/events` (each SSE event's `id` is its sequence). */
export type LiveEvent =
  | { type: "message.created"; data: Omit<ConversationMessage, "type"> }
  | { type: "message.updated"; data: { id: number; status: ConversationMessage["status"] } }
  | { type: "turn.queued"; data: { run_id: number; kind: TurnKind; card_stage: string | null; requested_by: string; messages: number[] } }
  | { type: "turn.started"; data: { run_id: number; kind: TurnKind; document: DocumentKind | null; model: string | null; requested_by: string } }
  | { type: "text.delta"; data: { run_id: number; text: string } }
  | { type: "document.delta"; data: { run_id: number; text: string } }
  | { type: "document.reset"; data: { run_id: number } }
  | { type: "step.started"; data: TurnStep & { run_id: number } }
  | { type: "step.finished"; data: TurnStep & { run_id: number } }
  | { type: "turn.finished"; data: { run_id: number; status: TurnStatus; error: string | null; note: string; has_document: boolean; cancel: string | null } }
  | { type: "turn.applied"; data: { run_id: number; kind: DocumentKind; version: number } }
  | { type: "turn.discarded"; data: { run_id: number; reason: string } }
  | { type: "card.updated"; data: { stage: string; status_detail: string | null } };

export const LIVE_EVENTS: LiveEvent["type"][] = [
  "message.created",
  "message.updated",
  "turn.queued",
  "turn.started",
  "text.delta",
  "document.delta",
  "document.reset",
  "step.started",
  "step.finished",
  "turn.finished",
  "turn.applied",
  "turn.discarded",
  "card.updated",
];

const base = (key: string) => `/cards/${seg(key)}/conversation`;

/** One item's conversation in the chat's history (latest activity first). */
export interface RecentConversation {
  key: string;
  title: string;
  team_id: number | null;
  stage: string;
  status_detail: string;
  messages: number;
  at: string | null;
  last: { author: string; author_person?: PersonView | null; body: string } | null;
}

export const conversationApi = {
  recent: (mine: boolean, signal?: AbortSignal) => http.get<{ data: RecentConversation[] }>("/conversations", mine ? { mine: "true" } : undefined, signal),
  snapshot: (key: string, signal?: AbortSignal) => http.get<ConversationSnapshot>(base(key), undefined, signal),
  eventsUrl: (key: string, after: number) => `${API_BASE}${base(key)}/events?after=${after}`,
  send: (key: string, body: string, mode: "queue" | "interrupt", model?: ModelChoice | null) =>
    http.post<{ id: number; status: ConversationMessage["status"] }>(`${base(key)}/messages`, { body, mode, ...(model ? { model } : {}) }),
  cancel: (key: string, id: number) => http.del<void>(`${base(key)}/messages/${seg(id)}`),
  stop: (key: string, runId: number) => http.post<{ run_id: number }>(`${base(key)}/stop`, { run_id: runId }),
  resume: (key: string, model?: ModelChoice | null) => http.post<{ messages: number[] }>(`${base(key)}/resume`, model ? { model } : {}),
  draft: (key: string, runId: number) => http.get<{ run_id: number; kind: TurnKind; content: string }>(`${base(key)}/turns/${seg(runId)}/draft`),
};
