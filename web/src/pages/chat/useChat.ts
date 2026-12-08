import { useCallback, useEffect, useRef, useState } from "react";
import { chat } from "../../api/chat";
import type { CodePlacement } from "../../api/code";
import type { ModelChoice } from "../../api/models";
import type { OutputFile, RuntimeEvent, SessionStatus, ToolRecord, ToolStatus, TranscriptMessage } from "../../api/runtime";
import { getLocale, t, tr } from "../../i18n";
import { queryClient } from "../../lib/queries";

export interface ToolStep {
  key: string;
  /** Runtime call id (extended contract); absent on the original event contract. */
  callId?: string;
  name: string;
  tool: string;
  args?: Record<string, unknown> | null;
  status: "running" | ToolStatus;
  startedAt?: number;
  durationMs?: number;
  /** Real stdout/stderr of python/bash when the runtime sends it. */
  output?: string | null;
  /** Live steps: transcript length when they started (they render after that message). */
  anchor?: number;
  /** ADR 0016: files the code produced. */
  files?: OutputFile[];
  /** The change this step asked for, waiting for approval. */
  approvalId?: number | null;
  persisted: boolean;
}

/** A thread row: a message, or a tool step persisted in the transcript. */
export type ThreadItem = { kind: "message"; message: TranscriptMessage } | { kind: "step"; step: ToolStep };

export interface ChatState {
  items: ThreadItem[];
  messageCount: number;
  partial: string;
  status: SessionStatus;
  /** Steps seen live on this page (not yet in the transcript). */
  steps: ToolStep[];
  /** Terminal text of this session's tool executions (start/end lines and outputs). */
  log: string;
  connection: "connecting" | "open" | "reconnecting";
  error: unknown;
}

const ESC = "\u001b";
const clock = (ms: number) => new Date(ms).toLocaleTimeString(getLocale(), { hour12: false });

export const isSandbox = (name: string) => name === "python" || name === "bash";

/** The step's name on screen: the tool's label (action · connection) the platform sends. */
export function stepLabel(step: { name: string; tool: string }): string {
  if (step.tool && step.tool !== step.name) return step.tool;
  if (step.name === "python") return "Python";
  if (step.name === "bash") return "Bash";
  if (step.name === "read_skill" || step.name === "ler_skill") return t("chat.step_read_skill");
  if (step.name === "knowledge_search") return t("chat.step_knowledge_search");
  return step.name;
}

const toolOf = (record: ToolRecord, fallback: string): string =>
  record.tool ?? (typeof record.args?.tool === "string" ? record.args.tool : undefined) ?? fallback;

function persistedStep(record: ToolRecord, key: string): ToolStep {
  return {
    key,
    callId: record.id,
    name: record.name,
    tool: toolOf(record, record.name),
    args: record.args,
    status: record.status ?? "ok",
    startedAt: record.started_at ? Date.parse(record.started_at) : undefined,
    durationMs: record.duration_ms ?? undefined,
    output: record.output,
    files: record.files,
    approvalId: record.approval_id,
    persisted: true,
  };
}

/**
 * The transcript as thread rows. The runtime returns persisted tool steps in `steps[]`,
 * each placed after `anchor` messages (docs/pi.md). Older runtimes may still embed them as
 * role "tool" items or as `tools` on a turn; the original contract has text only.
 */
function threadOf(
  messages: TranscriptMessage[],
  steps: ToolRecord[] = [],
): { items: ThreadItem[]; messageCount: number; callIds: Set<string>; hasTools: boolean } {
  const items: ThreadItem[] = [];
  const callIds = new Set<string>();
  const placed = [...steps]
    .map((record, i) => ({ record, i, at: Math.max(0, Math.min(record.anchor ?? messages.length, messages.length)) }))
    .sort((a, b) => a.at - b.at || a.i - b.i);
  let next = 0;
  const flushUntil = (position: number) => {
    while (next < placed.length && placed[next].at <= position) {
      const { record, i } = placed[next++];
      const step = persistedStep(record, `s${i}`);
      if (step.callId) callIds.add(step.callId);
      items.push({ kind: "step", step });
    }
  };
  let messageCount = 0;
  messages.forEach((message, index) => {
    flushUntil(index);
    if (message.role === "tool" && message.name) {
      const step = persistedStep(message as ToolRecord & { name: string }, `p${index}`);
      if (step.callId) callIds.add(step.callId);
      items.push({ kind: "step", step });
      return;
    }
    (message.tools ?? []).forEach((record, i) => {
      const step = persistedStep(record, `p${index}.${i}`);
      if (step.callId) callIds.add(step.callId);
      items.push({ kind: "step", step });
    });
    items.push({ kind: "message", message });
    messageCount++;
  });
  flushUntil(Number.POSITIVE_INFINITY);
  return { items, messageCount, callIds, hasTools: items.some((item) => item.kind === "step") };
}

/** Live steps the transcript now holds are dropped; without call ids, finished ones are. */
function reconcile(steps: ToolStep[], thread: ReturnType<typeof threadOf>): ToolStep[] {
  if (!thread.hasTools) return steps;
  return steps.filter((step) => (step.callId ? !thread.callIds.has(step.callId) : step.status === "running"));
}

const endLine = (name: string, status: ToolStatus | undefined, seconds: string) => {
  const color = status === "error" ? "31" : status === "denied" ? "33" : "32";
  const mark = status === "error" ? "✖" : status === "denied" ? "⊘" : "✔";
  const word = status === "error" ? tr("failed", "falhou") : status === "denied" ? t("status.denied") : t("status.done");
  return `${ESC}[${color}m${mark} ${name} ${word} ${tr("in", "em")} ${seconds} s${ESC}[0m\n`;
};

/**
 * One conversation: context load, then the SSE stream (snapshot, text_delta, text_replace,
 * tool_start, tool_end, status). Uses the extended fields (call ids, sanitized args, status,
 * duration, output, persisted steps) when the runtime sends them, and keeps the original
 * behaviour otherwise: live-only steps and a log without the sandbox output.
 */
export function useChat(sessionId: string | null) {
  const empty: ChatState = { items: [], messageCount: 0, partial: "", status: "idle", steps: [], log: "", connection: "connecting", error: null };
  const [state, setState] = useState<ChatState>(empty);
  const counter = useRef(0);

  const applyTranscript = useCallback(
    (s: ChatState, messages: TranscriptMessage[], steps: ToolRecord[] = []): ChatState => {
      // Finished steps sit in the thread; a call still running stays live until its tool_end.
      const thread = threadOf(
        messages,
        steps.filter((record) => record.status && record.status !== "running"),
      );
      const live = reconcile(s.steps, thread);
      const running = steps
        .filter((record) => (!record.status || record.status === "running") && !live.some((step) => step.callId === record.id))
        .map((record, i): ToolStep => ({ ...persistedStep(record, `r${i}`), status: "running", anchor: record.anchor, persisted: false }));
      return { ...s, items: thread.items, messageCount: thread.messageCount, steps: [...live, ...running] };
    },
    [],
  );

  const refreshContext = useCallback(async () => {
    if (!sessionId) return;
    try {
      const context = await chat.context(sessionId);
      setState((s) => ({ ...applyTranscript(s, context.messages, context.steps), status: context.status, partial: context.status === "running" ? s.partial : "", error: null }));
    } catch (error) {
      setState((s) => ({ ...s, error }));
    }
  }, [sessionId, applyTranscript]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: reset only when the session changes.
  useEffect(() => {
    setState(empty);
    if (!sessionId) return;
    let closed = false;
    void refreshContext();
    const source = new EventSource(chat.eventsUrl(sessionId));
    source.onopen = () => setState((s) => ({ ...s, connection: "open" }));
    source.onerror = () => {
      if (!closed) setState((s) => ({ ...s, connection: "reconnecting" }));
    };
    source.addEventListener("update", (message) => {
      let event: RuntimeEvent;
      try {
        event = JSON.parse((message as MessageEvent<string>).data) as RuntimeEvent;
      } catch {
        return;
      }
      const now = Date.now();
      setState((s) => {
        switch (event.type) {
          case "snapshot":
            return { ...applyTranscript(s, event.messages, event.steps), partial: event.partial ?? "", status: event.status, connection: "open" };
          case "text_delta":
            return { ...s, partial: s.partial + event.text };
          case "text_replace":
            return { ...s, partial: event.text };
          case "tool_start": {
            // A reconnect may repeat a start the page already has.
            if (event.id && s.steps.some((step) => step.callId === event.id)) return s;
            const step: ToolStep = {
              key: `l${++counter.current}`,
              callId: event.id,
              name: event.name,
              tool: event.tool ?? (typeof event.args?.tool === "string" ? event.args.tool : event.name),
              args: event.args,
              status: "running",
              startedAt: now,
              anchor: s.messageCount,
              persisted: false,
            };
            const line = `${ESC}[2m${clock(now)}${ESC}[0m ${ESC}[36m▶ ${stepLabel(step)}${ESC}[0m\n`;
            return { ...s, steps: [...s.steps, step], log: s.log + line };
          }
          case "tool_end": {
            const target = event.id
              ? s.steps.find((step) => step.callId === event.id)
              : [...s.steps].reverse().find((step) => step.name === event.name && step.status === "running");
            if (!target) return s;
            const durationMs = event.duration_ms ?? (target.startedAt ? now - target.startedAt : undefined);
            const done: ToolStep = { ...target, status: event.status ?? "ok", durationMs, output: event.output ?? target.output, files: event.files ?? target.files, approvalId: event.approval_id ?? target.approvalId };
            const seconds = durationMs === undefined ? "?" : (durationMs / 1000).toLocaleString(getLocale(), { maximumFractionDigits: 1 });
            const output = event.output ? `${event.output.replace(/\n?$/, "\n")}` : "";
            const line = `${output}${ESC}[2m${clock(now)}${ESC}[0m ${endLine(event.name, event.status, seconds)}`;
            return { ...s, steps: s.steps.map((step) => (step.key === target.key ? done : step)), log: s.log + line };
          }
          case "status":
            return { ...s, status: event.status };
          default:
            return s;
        }
      });
      if (event.type === "tool_end") {
        // A tool may have asked for a change that now waits for an approval.
        void queryClient.invalidateQueries({ queryKey: ["chat", "approvals"] });
      }
      if (event.type === "status" && event.status !== "running") {
        void refreshContext();
        void queryClient.invalidateQueries({ queryKey: ["chat", "sessions"] });
        void queryClient.invalidateQueries({ queryKey: ["chat", "approvals"] });
      }
    });
    return () => {
      closed = true;
      source.close();
    };
  }, [sessionId, refreshContext, applyTranscript]);

  /** Optimistic user message, then the idempotent prompt. */
  const send = useCallback(async (text: string, targetId: string, choice?: ModelChoice | null, placement?: CodePlacement | null) => {
    setState((s) => ({
      ...s,
      status: "running",
      partial: "",
      items: [...s.items, { kind: "message", message: { role: "user", text } }],
      messageCount: s.messageCount + 1,
      error: null,
    }));
    try {
      await chat.prompt(targetId, text, crypto.randomUUID(), choice, placement);
      void queryClient.invalidateQueries({ queryKey: ["chat", "sessions"] });
    } catch (error) {
      setState((s) => ({ ...s, status: "idle", items: s.items.slice(0, -1), messageCount: s.messageCount - 1, error }));
      throw error;
    }
  }, []);

  return { ...state, send, refreshContext };
}
