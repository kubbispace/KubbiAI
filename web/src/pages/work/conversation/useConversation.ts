// The item's conversation, live (ADR 0008): the snapshot, then the feed from its sequence.
// Events already applied are dropped by sequence; on a dropped connection the snapshot is read again
// and the feed followed from its new sequence, so nothing is lost and nothing is applied twice.
import { useCallback, useEffect, useReducer, useRef } from "react";
import { type ConversationSnapshot, conversationApi, LIVE_EVENTS, type LiveEvent, type Turn } from "../../../api/conversation";
import { keys, queryClient } from "../../../lib/queries";

export type Connection = "connecting" | "open" | "reconnecting";

export interface ConversationState {
  snapshot: ConversationSnapshot | null;
  seq: number;
  connection: Connection;
  error: unknown;
}

type Action =
  | { type: "snapshot"; snapshot: ConversationSnapshot }
  | { type: "event"; seq: number; event: LiveEvent }
  | { type: "connection"; connection: Connection }
  | { type: "error"; error: unknown };

const blankTurn = (runId: number): Turn => ({
  type: "turn",
  run_id: runId,
  kind: "reply",
  status: "queued",
  note: "",
  error: null,
  stopped: false,
  document: null,
  draft_chars: 0,
  model: null,
  provider_name: null,
  requested_by: "",
  messages: [],
  steps: [],
  at: new Date().toISOString(),
  finished_at: null,
  live_note: "",
  live_document: "",
});

/** Applies one live event to the snapshot (pure: tested on its own). */
export function applyEvent(snapshot: ConversationSnapshot, event: LiveEvent): ConversationSnapshot {
  const active = snapshot.active;
  const onActive = (runId: number, change: (turn: Turn) => Turn): ConversationSnapshot =>
    active && active.run_id === runId ? { ...snapshot, active: change(active) } : snapshot;
  switch (event.type) {
    case "message.created": {
      const { data } = event;
      if (data.status === "queued") {
        if (snapshot.queue.some((m) => m.id === data.id)) return snapshot;
        return { ...snapshot, queue: [...snapshot.queue, { id: data.id, author: data.author, author_person: data.author_person, body: data.body, at: data.at, mine: false }] };
      }
      if (snapshot.timeline.some((item) => item.type === "message" && item.id === data.id)) return snapshot;
      return { ...snapshot, timeline: [...snapshot.timeline, { type: "message", ...data }] };
    }
    case "message.updated": {
      const queued = snapshot.queue.find((m) => m.id === event.data.id);
      const queue = snapshot.queue.filter((m) => m.id !== event.data.id);
      if (event.data.status !== "sent" || !queued) return { ...snapshot, queue };
      // Handed to the next turn: it joins the thread where the turn will answer it.
      return { ...snapshot, queue, timeline: [...snapshot.timeline, { type: "message", id: queued.id, author: queued.author, author_person: queued.author_person, body: queued.body, status: "sent", at: queued.at }] };
    }
    case "turn.queued":
      if (active?.run_id === event.data.run_id) return snapshot;
      return { ...snapshot, active: { ...blankTurn(event.data.run_id), kind: event.data.kind, requested_by: event.data.requested_by, messages: event.data.messages } };
    case "turn.started":
      return {
        ...snapshot,
        active: {
          ...(active?.run_id === event.data.run_id ? active : blankTurn(event.data.run_id)),
          status: "running",
          kind: event.data.kind,
          model: event.data.model,
          document_kind: event.data.document,
          requested_by: event.data.requested_by,
        },
      };
    case "text.delta":
      return onActive(event.data.run_id, (t) => ({ ...t, live_note: (t.live_note ?? "") + event.data.text }));
    case "document.delta":
      return onActive(event.data.run_id, (t) => ({ ...t, live_document: (t.live_document ?? "") + event.data.text }));
    case "document.reset":
      return onActive(event.data.run_id, (t) => ({ ...t, live_document: "" }));
    case "step.started":
    case "step.finished": {
      const { run_id: _run, ...step } = event.data;
      return onActive(event.data.run_id, (t) => ({
        ...t,
        steps: [...t.steps.filter((s) => s.step_id !== step.step_id), { ...step, status: event.type === "step.started" ? "running" : step.status }],
      }));
    }
    case "turn.finished": {
      const base = active?.run_id === event.data.run_id ? active : blankTurn(event.data.run_id);
      const finished: Turn = {
        ...base,
        status: event.data.status,
        error: event.data.error,
        note: event.data.note || base.live_note || "",
        stopped: event.data.status === "cancelled",
        draft_chars: event.data.has_document ? (base.live_document ?? "").length : 0,
        finished_at: new Date().toISOString(),
      };
      if (snapshot.timeline.some((item) => item.type === "turn" && item.run_id === finished.run_id)) return { ...snapshot, active: null };
      return { ...snapshot, active: active?.run_id === finished.run_id ? null : active, timeline: [...snapshot.timeline, finished] };
    }
    case "turn.applied":
      return {
        ...snapshot,
        timeline: snapshot.timeline.map((item) =>
          item.type === "turn" && item.run_id === event.data.run_id ? { ...item, document: { kind: event.data.kind, version: event.data.version }, draft_chars: 0 } : item,
        ),
      };
    case "turn.discarded":
      return {
        ...snapshot,
        timeline: snapshot.timeline.map((item) => (item.type === "turn" && item.run_id === event.data.run_id ? { ...item, discarded: event.data.reason } : item)),
      };
    case "card.updated":
      return { ...snapshot, stage: event.data.stage };
    default:
      return snapshot;
  }
}

function reducer(state: ConversationState, action: Action): ConversationState {
  switch (action.type) {
    case "snapshot":
      return { ...state, snapshot: action.snapshot, seq: action.snapshot.seq, error: null };
    case "event":
      // A reconnection may repeat what was already applied.
      if (!state.snapshot || action.seq <= state.seq) return state;
      return { ...state, snapshot: applyEvent(state.snapshot, action.event), seq: action.seq };
    case "connection":
      return { ...state, connection: action.connection };
    case "error":
      return { ...state, error: action.error };
  }
}

const RECONNECT_MS = [500, 1500, 3000, 6000, 10000];

export function useConversation(key: string | null, enabled = true) {
  const [state, dispatch] = useReducer(reducer, { snapshot: null, seq: 0, connection: "connecting", error: null });
  const seqRef = useRef(0);
  seqRef.current = state.seq;

  const reload = useCallback(async () => {
    if (!key) return null;
    try {
      const snapshot = await conversationApi.snapshot(key);
      dispatch({ type: "snapshot", snapshot });
      return snapshot;
    } catch (error) {
      dispatch({ type: "error", error });
      return null;
    }
  }, [key]);

  useEffect(() => {
    if (!key || !enabled) return;
    let closed = false;
    let source: EventSource | null = null;
    let retry = 0;
    let timer: number | undefined;

    const refreshItem = () => {
      void queryClient.invalidateQueries({ queryKey: keys.card(key) });
      void queryClient.invalidateQueries({ queryKey: ["items"] });
    };

    const connect = async () => {
      const snapshot = await reload();
      if (closed) return;
      if (!snapshot) {
        timer = window.setTimeout(() => void connect(), RECONNECT_MS[Math.min(retry++, RECONNECT_MS.length - 1)]);
        return;
      }
      source = new EventSource(conversationApi.eventsUrl(key, snapshot.seq));
      source.onopen = () => {
        retry = 0;
        dispatch({ type: "connection", connection: "open" });
      };
      source.onerror = () => {
        // The server closes the stream every few minutes; the browser would resume by Last-Event-ID,
        // but a fresh snapshot also brings back anything pruned meanwhile.
        source?.close();
        if (closed) return;
        dispatch({ type: "connection", connection: "reconnecting" });
        timer = window.setTimeout(() => void connect(), RECONNECT_MS[Math.min(retry++, RECONNECT_MS.length - 1)]);
      };
      for (const type of LIVE_EVENTS) {
        source.addEventListener(type, (message) => {
          const raw = message as MessageEvent<string>;
          let data: unknown;
          try {
            data = JSON.parse(raw.data);
          } catch {
            return;
          }
          const seq = Number(raw.lastEventId);
          dispatch({ type: "event", seq, event: { type, data } as LiveEvent });
          // What changes the item outside the conversation: documents, stage, status line and the
          // actions (no approving while the AI rewrites the spec).
          if (type === "turn.started" || type === "turn.finished" || type === "turn.applied" || type === "card.updated") refreshItem();
        });
      }
    };

    dispatch({ type: "connection", connection: "connecting" });
    void connect();
    return () => {
      closed = true;
      if (timer !== undefined) window.clearTimeout(timer);
      source?.close();
    };
  }, [key, enabled, reload]);

  return { ...state, reload };
}
