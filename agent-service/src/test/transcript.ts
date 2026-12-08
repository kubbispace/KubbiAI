import test from "node:test";
import assert from "node:assert/strict";
import type { ConversationView, EntryRecord } from "@earendil-works/pi-durable";
import { Redactor, REDACTED } from "../redact.js";
import {
  NoticeStream,
  OUTPUT_BYTES,
  SUMMARY_NOTE,
  transcript,
} from "../transcript.js";
import { printed } from "./support/synthetic.js";

const SECRET = "s3cr3t-gateway-key-of-workspace-b";
const redactor = new Redactor(() => [SECRET]);

const entry = (kind: string, role: "user" | "assistant", text: string) =>
  ({
    id: kind + text,
    conversationId: "c",
    kind,
    model: [{ role, content: [{ type: "text", text }], timestamp: 0 }],
  }) as unknown as EntryRecord;

test("a compaction summary shows as a note, never as the user's message", () => {
  const summary =
    "The conversation history before this point was compacted into the following summary:\n\n<summary>\nx\n</summary>";
  const shown = transcript(
    [
      entry("pi.user", "user", "What are the NAT rules?"),
      entry("pi.compaction", "user", summary),
      entry("pi.assistant", "assistant", "Rules found."),
    ],
    redactor,
  ).messages;
  assert.deepEqual(shown, [
    { role: "user", text: "What are the NAT rules?" },
    { role: "note", text: SUMMARY_NOTE },
    { role: "assistant", text: "Rules found." },
  ]);
  assert.ok(!shown.some((m) => m.text.includes("<summary>")));
});

type Block =
  | { type: "text"; text: string }
  | { type: "toolCall"; id: string; name: string; arguments: object };
const user = {
  id: 1,
  kind: "pi.user",
  model: [{ role: "user", content: "x" }],
};
const answer = (id: number, content: Block[]) => ({
  id,
  conversationId: 1,
  kind: "pi.assistant",
  model: [{ role: "assistant", content, timestamp: 0 }],
});
const result = (
  id: number,
  task: number,
  callId: string,
  text: string,
  extra: object = {},
) => ({
  id,
  conversationId: 1,
  kind: "pi.tool-result",
  byTaskId: task,
  model: [
    {
      role: "toolResult",
      toolCallId: callId,
      toolName: "query",
      content: [{ type: "text", text }],
      isError: false,
      durationMs: 41.6,
      timestamp: 0,
      ...extra,
    },
  ],
});
const view = (entries: object[], live: object = {}) =>
  ({
    conversation: {},
    entries,
    docs: { "pi.live": live },
  }) as unknown as ConversationView;
const generating = (taskId: number, text: string, attempt = 1) => ({
  run: { taskId, inputs: [], turns: 0 },
  generation: {
    attempt,
    message: { role: "assistant", content: [{ type: "text", text }] },
  },
});
const slot = (callId: string, status: string, taskId?: number) => ({
  callId,
  name: "query",
  status,
  ...(taskId === undefined ? {} : { taskId }),
});
const call = (id: string, args: object = { tool: "elk.logs" }): Block => ({
  type: "toolCall",
  id,
  name: "query",
  arguments: args,
});

test("views become the notices the CLI and web read, in order", () => {
  const asked = answer(2, [call("c1")]);
  const stream = new NoticeStream(view([user]), redactor);
  assert.equal(stream.partial, "");
  const done = result(3, 11, "c1", '{"id":"j","status":"succeeded"}');
  const notices = [
    // The tool round's answer and its call, then the call running and its result.
    ...stream.next(view([user], generating(10, ""))),
    ...stream.next(view([user, asked], { tools: [slot("c1", "pending")] })),
    ...stream.next(view([user, asked], { tools: [slot("c1", "running", 11)] })),
    ...stream.next(
      view([user, asked, done], { tools: [slot("c1", "done", 11)] }),
    ),
    // The next generation streams and its answer is committed.
    ...stream.next(view([user, asked, done], generating(12, "Synthetic "))),
    ...stream.next(
      view([user, asked, done], generating(12, "Synthetic completed")),
    ),
    ...stream.next(
      view([
        user,
        asked,
        done,
        answer(4, [{ type: "text", text: "Synthetic completed evidence" }]),
      ]),
    ),
  ];
  assert.deepEqual(notices, [
    { type: "text_replace", text: "" },
    { type: "text_replace", text: "" },
    {
      type: "tool_start",
      id: "11",
      name: "query",
      tool: "elk.logs",
      args: { tool: "elk.logs" },
    },
    {
      type: "tool_end",
      id: "11",
      name: "query",
      status: "ok",
      duration_ms: 42,
      output: '{"id":"j","status":"succeeded"}',
    },
    { type: "text_replace", text: "Synthetic " },
    { type: "text_delta", text: "completed" },
    { type: "text_replace", text: "Synthetic completed evidence" },
  ]);
  assert.equal(printed(notices), "Synthetic completed evidence");
});

test("folded views keep tool calls paired and committed text first", () => {
  const asked = answer(2, [call("c1", {}), call("c2", {})]);
  const stream = new NoticeStream(view([], generating(10, "Part")), redactor);
  assert.equal(stream.partial, "Part");
  // c1 started and finished between two callbacks; c2 is running.
  const notices = stream.next(
    view([asked, result(3, 11, "c1", "one")], {
      tools: [slot("c1", "done", 11), slot("c2", "running", 12)],
    }),
  );
  assert.deepEqual(
    notices.map((n) => [n.type, n.id]),
    [
      ["text_replace", undefined],
      ["tool_start", "11"],
      ["tool_end", "11"],
      ["tool_start", "12"],
    ],
  );
  // c2's task faulted: its slot leaves without a result entry, and it still ends once.
  const next = answer(4, [{ type: "text", text: "Done" }]);
  assert.deepEqual(
    stream.next(
      view([asked, result(3, 11, "c1", "one"), next], generating(13, "More")),
    ),
    [
      { type: "text_replace", text: "Done" },
      { type: "tool_end", id: "12", name: "query", status: "error" },
      { type: "text_replace", text: "More" },
    ],
  );
  // A retried request streams a new message: it replaces the partial.
  assert.deepEqual(stream.next(view([asked, next], generating(13, "Mo", 2))), [
    { type: "text_replace", text: "Mo" },
  ]);
});

test("steps show bounded, redacted arguments and output, and how each call ended", () => {
  const code = `print("${SECRET}")\n` + "x = 1\n".repeat(2000);
  const sandbox = {
    output: `KUBBI_TOKEN=abcdefghijklmnop\nAuthorization: Bearer abcdefghijklmnop\n${SECRET}\n${"y".repeat(20_000)}`,
    exit_code: 0,
    timed_out: false,
  };
  const entries = [
    user,
    answer(2, [
      { type: "text", text: "Checking now." },
      {
        type: "toolCall",
        id: "c1",
        name: "python",
        arguments: { code, jobs: [], password: "hunter2-hunter2" },
      },
      call("c2", {
        tool: "elk.logs",
        parameters: { headers: { cookie: "x" } },
      }),
      call("c3"),
    ]),
    result(3, 11, "c1", JSON.stringify(sandbox), { toolName: "python" }),
    result(
      4,
      12,
      "c2",
      JSON.stringify({
        status: "succeeded",
        result: { token: "abc", rows: 1 },
      }),
      { isError: true },
    ),
    result(5, 13, "c3", "Limit of 12 tool calls reached.", {
      isError: true,
      details: { outcome: "denied" },
    }),
    answer(6, [call("c4")]),
  ];
  const { messages, steps } = transcript(entries as never, redactor, {
    tools: [slot("c4", "running", 14)],
  } as never);
  assert.deepEqual(
    messages.map((m) => m.text),
    ["x", "Checking now.", ""],
  );
  const [python, query, limited, running] = steps;
  assert.equal(steps.length, 4);
  assert.deepEqual(
    steps.map((s) => [s.id, s.status, s.anchor]),
    [
      ["11", "ok", 2],
      ["12", "error", 2],
      ["13", "denied", 2],
      ["14", "running", 3],
    ],
  );
  const shown = JSON.stringify(steps);
  for (const leaked of [
    SECRET,
    "hunter2",
    "abcdefghijklmnop",
    '"cookie"',
    '"token"',
  ])
    assert.ok(!shown.includes(leaked), leaked);
  assert.equal(python?.exit_code, 0);
  assert.equal(python?.output_truncated, true);
  assert.ok(Buffer.byteLength(python?.output ?? "") <= OUTPUT_BYTES);
  assert.ok(
    /^KUBBI_TOKEN=\[redacted\]\nAuthorization: [^\n]*\[redacted\]\n\[redacted\]\ny/.test(
      python?.output ?? "",
    ),
  );
  assert.equal(python?.args_truncated, true);
  assert.ok(Buffer.byteLength(JSON.stringify(python?.args)) <= 4096);
  assert.match(
    JSON.stringify(python?.args),
    new RegExp(`print\\(\\\\"\\${REDACTED}`),
  );
  assert.deepEqual(query?.args, {
    tool: "elk.logs",
    parameters: { headers: {} },
  });
  assert.equal(query?.output, '{"status":"succeeded","result":{"rows":1}}');
  assert.equal(limited?.output, "Limit of 12 tool calls reached.");
  assert.equal(running?.output, undefined);
  // Without the live document a call without result is not shown: /context omits it.
  assert.equal(transcript(entries as never, redactor).steps.length, 3);
});
