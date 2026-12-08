import type { Message, ToolCall } from "@earendil-works/pi-ai";
import {
  CompactionEntry,
  type ConversationView,
  type EntryRecord,
  type LiveState,
  ResetEntry,
  type ToolSlot,
} from "@earendil-works/pi-durable";
import { bounded, cut, type Json, type Redactor } from "./redact.js";

export const SUMMARY_NOTE =
  "Earlier conversation history was summarized to fit the agent's context window.";
/** Entries the service writes to explain a run (a note in the transcript, unseen by the model). */
export const NOTICE_KIND = "kubbi.notice";
/** Bounds of what a step shows: the model still receives the whole result. */
export const ARGS_BYTES = 4096;
export const OUTPUT_BYTES = 16_384;

/** What the web (static/pi.js, web/src) and the CLI (cli/pi.go) read from /api/event. */
export type Notice = { type: string; [key: string]: unknown };

/** One tool call as the web shows it: what was asked and, once done, how it ended. */
export type Step = {
  /** The call's durable task: stable across reconnects, restarts and snapshots. */
  id: string;
  name: string;
  /** The catalog query a `query` call ran; the tool name otherwise. */
  tool: string;
  args: Json;
  args_truncated?: true;
  status: "running" | "ok" | "error" | "denied";
  duration_ms?: number;
  output?: string;
  output_truncated?: true;
  exit_code?: number;
  /** How many of the transcript's messages precede the call. */
  anchor: number;
};

type Content = string | readonly { type: string; text?: string }[];

export function textOf(message: { content: Content }): string {
  if (typeof message.content === "string") return message.content;
  return message.content
    .flatMap((b) => (b.type === "text" && b.text ? [b.text] : []))
    .join("");
}

const toolCalls = (message: Message) =>
  message.role === "assistant"
    ? message.content.filter((b): b is ToolCall => b.type === "toolCall")
    : [];

type ResultMessage = Extract<Message, { role: "toolResult" }>;

/** A step's request, redacted and bounded. */
function started(call: ToolCall, id: string, redactor: Redactor) {
  const args = bounded(redactor.json(call.arguments), ARGS_BYTES);
  return {
    id,
    name: call.name,
    tool:
      typeof call.arguments.tool === "string" ? call.arguments.tool : call.name,
    args: args.value,
    ...(args.truncated ? { args_truncated: true as const } : {}),
  };
}

/** How a step ended, from its result entry: redacted and bounded output. */
function ended(result: ResultMessage, redactor: Redactor) {
  const details = result.details as { outcome?: string } | undefined;
  const text = textOf(result);
  let output = redactor.output(text);
  let exitCode: number | undefined;
  if (result.toolName === "python" || result.toolName === "bash")
    try {
      // The sandbox's own stdout/stderr, as the gateway returned it to this workspace.
      const run = JSON.parse(text) as { output?: unknown; exit_code?: unknown };
      if (typeof run.output === "string") output = redactor.text(run.output);
      if (typeof run.exit_code === "number") exitCode = run.exit_code;
    } catch {}
  const shown = cut(output, OUTPUT_BYTES);
  return {
    status:
      details?.outcome === "denied"
        ? ("denied" as const)
        : result.isError
          ? ("error" as const)
          : ("ok" as const),
    ...(result.durationMs !== undefined
      ? { duration_ms: Math.round(result.durationMs) }
      : {}),
    output: shown.text,
    ...(shown.truncated ? { output_truncated: true as const } : {}),
    ...(exitCode !== undefined ? { exit_code: exitCode } : {}),
  };
}

const stepId = (entry: EntryRecord) => String(entry.byTaskId ?? entry.id);

/**
 * Messages the web transcript shows, in order, and the tool steps between them.
 * A call without a result is shown only while `live` holds it running.
 */
export function transcript(
  entries: readonly EntryRecord[],
  redactor: Redactor,
  live?: LiveState,
) {
  const messages: { role: string; text: string }[] = [];
  const steps: Step[] = [];
  const open = new Map<string, { call: ToolCall; anchor: number }>();
  for (const e of entries) {
    // Pi writes a compaction summary (or a reset handoff) as a user message for the model;
    // shown as such it reads as the analyst's own words, so the transcript gets a note instead.
    if (e.kind === NOTICE_KIND) {
      const text = (e.data as { text?: unknown } | undefined)?.text;
      if (typeof text === "string") messages.push({ role: "note", text });
      continue;
    }
    if (CompactionEntry.is(e) || ResetEntry.is(e)) {
      if (e.model?.length) messages.push({ role: "note", text: SUMMARY_NOTE });
      continue;
    }
    for (const m of e.model ?? []) {
      if (m.role === "user" || m.role === "assistant")
        messages.push({ role: m.role, text: textOf(m).slice(0, 100_000) });
      for (const call of toolCalls(m))
        open.set(call.id, { call, anchor: messages.length });
      if (m.role !== "toolResult") continue;
      const asked = open.get(m.toolCallId);
      if (!asked) continue;
      open.delete(m.toolCallId);
      steps.push({
        ...started(asked.call, stepId(e), redactor),
        ...ended(m, redactor),
        anchor: asked.anchor,
      });
    }
  }
  for (const slot of live?.tools ?? []) {
    const asked = open.get(slot.callId);
    if (asked && slot.taskId !== undefined && slot.status !== "done")
      steps.push({
        ...started(asked.call, String(slot.taskId), redactor),
        status: "running",
        anchor: asked.anchor,
      });
  }
  steps.sort((a, b) => a.anchor - b.anchor);
  return { messages, steps };
}

const liveOf = (view: ConversationView) =>
  view.docs["pi.live"] as LiveState | undefined;

/** The streamed message's identity: its run's generation task and attempt. */
function streaming(view: ConversationView) {
  const state = liveOf(view);
  const message = state?.generation?.message;
  if (!state?.run || !state.generation || !message) return undefined;
  return {
    key: state.run.taskId + ":" + state.generation.attempt,
    text: textOf(message as Message & { content: Content }),
  };
}

/** The newest call with this ID in the view, at or before entry `index`. */
function callIn(
  view: ConversationView,
  callId: string,
  index = view.entries.length - 1,
) {
  for (let i = index; i >= 0; i--)
    for (const m of view.entries[i]?.model ?? [])
      for (const call of toolCalls(m)) if (call.id === callId) return call;
  return undefined;
}

/**
 * Turns successive views of one conversation into the notices Pi 1.1's agent events
 * produced, so the web and CLI keep their contract: `text_replace` when an answer
 * starts or is committed, `text_delta` while it streams, and `tool_start`/`tool_end`
 * around each tool call, now with the step's id, arguments and outcome. Watches fold
 * commits that land while a callback runs, so a delta may be skipped; the committed
 * answer still arrives as `text_replace`, and every call still starts and ends.
 */
export class NoticeStream {
  private generation: string | undefined;
  private shown = "";
  private entries: Set<string>;
  /** Steps announced to this client, by id; `ended` once their tool_end was sent. */
  private readonly steps = new Map<string, { name: string; ended: boolean }>();

  constructor(
    first: ConversationView,
    private readonly redactor: Redactor,
  ) {
    this.entries = new Set(first.entries.map((e) => String(e.id)));
    const current = streaming(first);
    this.generation = current?.key;
    this.shown = current?.text ?? "";
    for (const slot of liveOf(first)?.tools ?? [])
      if (slot.taskId !== undefined && slot.status !== "pending")
        this.steps.set(String(slot.taskId), {
          name: slot.name,
          ended: slot.status === "done",
        });
  }

  /** The text being streamed when the stream attached. */
  get partial() {
    return this.shown;
  }

  next(view: ConversationView): Notice[] {
    const out: Notice[] = [];
    const announce = (call: ToolCall | undefined, id: string, name: string) => {
      if (this.steps.has(id)) return;
      this.steps.set(id, { name, ended: false });
      out.push(
        call
          ? { type: "tool_start", ...started(call, id, this.redactor) }
          : { type: "tool_start", id, name, tool: name, args: {} },
      );
    };
    const finish = (id: string, fields: object) => {
      const step = this.steps.get(id);
      if (!step || step.ended) return;
      step.ended = true;
      out.push({ type: "tool_end", id, name: step.name, ...fields });
    };
    // What a previous step committed comes first: answers and results, in order.
    view.entries.forEach((entry, index) => {
      if (this.entries.has(String(entry.id))) return;
      const answer = entry.model?.find((m) => m.role === "assistant");
      if (answer) out.push({ type: "text_replace", text: textOf(answer) });
      for (const m of entry.model ?? [])
        if (m.role === "toolResult") {
          const id = stepId(entry);
          announce(callIn(view, m.toolCallId, index), id, m.toolName);
          finish(id, ended(m, this.redactor));
        }
    });
    this.entries = new Set(view.entries.map((e) => String(e.id)));
    const slots: readonly ToolSlot[] = liveOf(view)?.tools ?? [];
    // A call whose task faulted leaves no result: it still ends, once.
    for (const [id, step] of this.steps) {
      const slot = slots.find((s) => String(s.taskId) === id);
      if (!slot || (slot.status === "done" && slot.entry === undefined))
        finish(id, { status: "error" });
      if (!slot && step.ended) this.steps.delete(id);
    }
    const current = streaming(view);
    if (current && current.key !== this.generation) {
      this.generation = current.key;
      out.push({ type: "text_replace", text: current.text });
      this.shown = current.text;
    } else if (current && current.text !== this.shown) {
      out.push(
        current.text.startsWith(this.shown)
          ? { type: "text_delta", text: current.text.slice(this.shown.length) }
          : { type: "text_replace", text: current.text },
      );
      this.shown = current.text;
    }
    for (const slot of slots)
      if (slot.taskId !== undefined && slot.status !== "pending")
        announce(callIn(view, slot.callId), String(slot.taskId), slot.name);
    return out;
  }
}
