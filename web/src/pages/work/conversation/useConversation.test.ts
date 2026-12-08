import { describe, expect, it } from "vitest";
import type { ConversationSnapshot, LiveEvent } from "../../../api/conversation";
import { applyEvent } from "./useConversation";

const snapshot = (): ConversationSnapshot => ({
  key: "HAR-1",
  stage: "revisao",
  seq: 10,
  requirement: { author: "po", body: "Show the country.", at: null },
  timeline: [],
  active: null,
  queue: [],
  document: "spec",
  can_send: true,
  failed: false,
});

const run = (events: LiveEvent[], start = snapshot()) => events.reduce(applyEvent, start);

describe("conversation live events (ADR 0008)", () => {
  it("builds a turn as it streams and moves it to the thread when it ends", () => {
    const live = run([
      { type: "message.created", data: { id: 1, author: "po", body: "Include the country.", status: "sent", at: null } },
      { type: "turn.queued", data: { run_id: 7, kind: "refinement", card_stage: "revisao", requested_by: "po", messages: [1] } },
      { type: "turn.started", data: { run_id: 7, kind: "refinement", document: "spec", model: "demo", requested_by: "po" } },
      { type: "text.delta", data: { run_id: 7, text: "Included " } },
      { type: "text.delta", data: { run_id: 7, text: "the country." } },
      { type: "document.delta", data: { run_id: 7, text: "# Spec\n" } },
      { type: "step.started", data: { run_id: 7, step_id: 1, name: "validation", label: "Spec validation", status: "running" } },
    ]);
    expect(live.timeline).toHaveLength(1);
    expect(live.active?.live_note).toBe("Included the country.");
    expect(live.active?.live_document).toBe("# Spec\n");
    expect(live.active?.steps).toEqual([{ step_id: 1, name: "validation", label: "Spec validation", status: "running" }]);

    const done = run(
      [
        { type: "step.finished", data: { run_id: 7, step_id: 1, name: "validation", label: "Spec validation", status: "ok", duration_ms: 3 } },
        { type: "turn.finished", data: { run_id: 7, status: "succeeded", error: null, note: "Included the country.", has_document: true, cancel: null } },
        { type: "turn.applied", data: { run_id: 7, kind: "spec", version: 2 } },
      ],
      live,
    );
    expect(done.active).toBeNull();
    const turn = done.timeline[1];
    expect(turn?.type === "turn" && turn.document).toEqual({ kind: "spec", version: 2 });
    expect(turn?.type === "turn" && turn.steps[0]?.status).toBe("ok");
  });

  it("restarts the document on a rewrite and keeps a stopped turn's text out of the documents", () => {
    const state = run([
      { type: "turn.started", data: { run_id: 3, kind: "refinement", document: "spec", model: null, requested_by: "po" } },
      { type: "document.delta", data: { run_id: 3, text: "bad draft" } },
      { type: "document.reset", data: { run_id: 3 } },
      { type: "document.delta", data: { run_id: 3, text: "# Spec" } },
      { type: "turn.finished", data: { run_id: 3, status: "cancelled", error: "stopped", note: "Started.", has_document: true, cancel: "stop" } },
    ]);
    const turn = state.timeline[0];
    expect(turn?.type === "turn" && [turn.stopped, turn.document, turn.draft_chars]).toEqual([true, null, 6]);
  });

  it("moves a queued message into the thread when a turn takes it, and drops a withdrawn one", () => {
    const state = run([
      { type: "message.created", data: { id: 4, author: "dev", body: "IPv6 too", status: "queued", at: null } },
      { type: "message.created", data: { id: 5, author: "dev", body: "without ASN", status: "queued", at: null } },
      // A reconnection may repeat an event: nothing is duplicated.
      { type: "message.created", data: { id: 5, author: "dev", body: "without ASN", status: "queued", at: null } },
      { type: "message.updated", data: { id: 5, status: "cancelled" } },
      { type: "message.updated", data: { id: 4, status: "sent" } },
    ]);
    expect(state.queue).toEqual([]);
    expect(state.timeline.map((item) => item.type === "message" && item.body)).toEqual(["IPv6 too"]);
  });

  it("ignores pieces of a turn that is not the active one", () => {
    const state = run([{ type: "text.delta", data: { run_id: 99, text: "stale" } }]);
    expect(state).toEqual(snapshot());
  });
});
