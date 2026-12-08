// The HTTP and event contract the gateway (gateway_proxy.py), the web (static/pi.js,
// web/src/api/runtime.ts) and the CLI (cli/pi.go) consume. A Pi upgrade must keep it.
// Fields added with Pi 1.7 (step ids, arguments, outcomes, steps in snapshots, session
// times) are optional for older clients, which keep reading what they read before.
import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { PI_DURABLE_VERSION } from "../storage.js";
import {
  ANSWER,
  JOB_ID,
  type Notice,
  prepareService,
  printed,
  type Service,
  startSynthetic,
} from "./support/synthetic.js";

const NOTICES = new Set([
  "snapshot",
  "text_delta",
  "text_replace",
  "tool_start",
  "tool_end",
  "status",
]);
const ISO = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/;
// With KUBBI_PI_TEST_ENTRY the test runs against the previous release, whose
// contract it must also satisfy: the additions are checked only on this build.
const current = !process.env.KUBBI_PI_TEST_ENTRY;

/** Replays static/pi.js: the partial answer it renders. */
function rendered(events: Notice[]) {
  let partial = "";
  for (const e of events) {
    if (e.type === "snapshot") partial = e.partial ?? "";
    if (e.type === "text_delta") partial += e.text ?? "";
    if (e.type === "text_replace") partial = e.text ?? "";
  }
  return partial;
}

/** Runs one prompt on a new session of `ws`, watched from before it starts. */
async function run(service: Service, ws: string, text: string) {
  const session = String(
    (await service.api(ws, "/api/session", {})).body.data.id,
  );
  const watch = await service.watch(ws, session);
  assert.equal(
    (await service.api(ws, `/api/session/${session}/prompt`, { text })).status,
    200,
  );
  const done = await service.settle(ws, session);
  await watch.stop();
  return { session, events: watch.events, done: done.body.data };
}

test(
  "the runtime keeps the HTTP and event contract of the gateway, web and CLI",
  { timeout: 60000 },
  async () => {
    const root = await mkdtemp(join(tmpdir(), "kubbiai-contract-"));
    const synthetic = await startSynthetic();
    const service = await prepareService(root, synthetic, {
      workspaces: ["a", "b"],
      maxActive: 2,
    });
    const { api, port } = service;
    const base = `http://127.0.0.1:${port}`;
    const auth = (ws: string) => ({
      "X-Kubbi-Workspace": ws,
      Authorization:
        "Basic " + Buffer.from("opencode:" + ws.repeat(40)).toString("base64"),
    });
    const child = service.launch();
    try {
      await service.ready();
      const health = await fetch(base + "/healthz");
      assert.equal(health.status, 200);
      assert.deepEqual(await health.json(), { status: "ready" });
      const refused: Record<string, string>[] = [
        {},
        { "X-Kubbi-Workspace": "a" },
        {
          "X-Kubbi-Workspace": "a",
          Authorization:
            "Basic " + Buffer.from("opencode:wrong").toString("base64"),
        },
        { ...auth("a"), "X-Kubbi-Workspace": "z" },
        { ...auth("a"), "X-Kubbi-Workspace": "b" },
      ];
      for (const headers of refused)
        assert.equal(
          (await fetch(base + "/api/info", { headers })).status,
          401,
        );
      const info = (await api("a", "/api/info")).body.data;
      assert.equal(info.engine, "pi");
      if (current) assert.equal(info.version, PI_DURABLE_VERSION);
      assert.equal(info.capacity, 2);
      assert.equal(info.active, 0);
      assert.equal((info.agent as { id: string }).id, "kubbiai-agent");

      const created = await api("a", "/api/session", {});
      assert.equal(created.status, 200);
      const session = String(created.body.data.id);
      assert.match(session, /^ses_[0-9a-f]{32}$/);
      const { created_at, updated_at, ...fresh } = created.body.data;
      assert.deepEqual(fresh, {
        id: session,
        title: "New session",
        status: "idle",
      });
      if (current) {
        assert.match(String(created_at), ISO);
        assert.equal(updated_at, created_at);
      }
      const listed = (await api("a", "/api/session")).body.data as unknown as {
        id: string;
        title: string;
        status: string;
        created_at?: string;
      }[];
      assert.deepEqual(
        listed.map(({ id, title, status }) => ({ id, title, status })),
        [{ id: session, title: "New session", status: "idle" }],
      );
      if (current) assert.equal(listed[0]?.created_at, created_at);
      for (const path of [
        `/api/session/${session}`,
        `/api/session/${session}/context`,
      ]) {
        const data = (await api("a", path)).body.data;
        assert.deepEqual(
          {
            id: data.id,
            title: data.title,
            status: data.status,
            messages: data.messages,
          },
          {
            id: session,
            title: "New session",
            status: "idle",
            messages: [],
          },
        );
        if (current) assert.deepEqual(data.steps, []);
      }
      for (const body of [
        { text: "" },
        { text: "x".repeat(8001) },
        { text: "Investigate", id: "bad id" },
      ])
        assert.equal(
          (await api("a", `/api/session/${session}/prompt`, body)).status,
          422,
        );
      assert.equal(
        (await api("a", "/api/session/ses_unknown/context")).status,
        404,
      );

      // The stream is server-sent events named "update", starting with a snapshot.
      const raw = await fetch(`${base}/api/event?session=${session}`, {
        headers: auth("a"),
      });
      assert.equal(raw.headers.get("content-type"), "text/event-stream");
      const reader = (raw.body as ReadableStream<Uint8Array>).getReader();
      const first = new TextDecoder().decode((await reader.read()).value);
      assert.match(first, /^event: update\ndata: \{"type":"snapshot",/);
      await reader.cancel();

      const watch = await service.watch("a", session);
      const accepted = await api("a", `/api/session/${session}/prompt`, {
        text: "Investigate",
        id: "contract-1",
      });
      assert.deepEqual(accepted.body.data, { id: session, accepted: true });
      // A client that attaches mid-answer gets what already streamed, then the rest.
      for (
        let i = 0;
        i < 200 && !watch.events.some((e) => e.type === "text_delta");
        i++
      )
        await delay(10);
      const late = await service.watch("a", session);
      const done = await service.settle("a", session);
      await watch.stop();
      await late.stop();

      const opening = watch.events[0];
      assert.deepEqual(
        {
          type: opening?.type,
          messages: opening?.messages,
          status: opening?.status,
          partial: opening?.partial,
        },
        { type: "snapshot", messages: [], status: "idle", partial: "" },
      );
      for (const e of [...watch.events, ...late.events])
        assert.ok(NOTICES.has(e.type), e.type);
      assert.deepEqual(
        watch.events.filter((e) => e.type === "status").map((e) => e.status),
        ["running", "idle"],
      );
      const tools = watch.events.filter((e) => e.type.startsWith("tool_"));
      assert.deepEqual(
        tools.map((e) => [e.type, e.name]),
        [
          ["tool_start", "query"],
          ["tool_end", "query"],
        ],
      );
      assert.equal(tools[0]?.tool, "elk.logs");
      assert.equal(printed(watch.events), ANSWER);
      assert.equal(rendered(watch.events), ANSWER);
      const snapshot = late.events[0];
      assert.equal(snapshot?.type, "snapshot");
      assert.equal(snapshot?.status, "running");
      assert.ok(snapshot?.partial && ANSWER.startsWith(snapshot.partial));
      assert.equal(printed(late.events), ANSWER);
      assert.equal(rendered(late.events), ANSWER);
      assert.deepEqual(
        {
          id: done.body.data.id,
          title: done.body.data.title,
          status: done.body.data.status,
          messages: done.body.data.messages,
        },
        {
          id: session,
          title: "Investigate",
          status: "idle",
          messages: [
            { role: "user", text: "Investigate" },
            { role: "assistant", text: "" },
            { role: "assistant", text: ANSWER },
          ],
        },
      );

      if (current) {
        // A step: a stable id from start to end, arguments, outcome and bounded output.
        const [start, end] = tools as (Notice & Record<string, unknown>)[];
        assert.match(String(start?.id), /^\d+$/);
        assert.deepEqual(start, {
          type: "tool_start",
          id: start?.id,
          name: "query",
          tool: "elk.logs",
          args: { tool: "elk.logs" },
        });
        assert.equal(end?.id, start?.id);
        assert.equal(end?.status, "ok");
        assert.ok(
          Number.isInteger(end?.duration_ms) && Number(end?.duration_ms) >= 0,
        );
        assert.equal(
          end?.output,
          JSON.stringify({
            id: JOB_ID,
            status: "succeeded",
            result: { records: [] },
          }),
        );
        // The persisted transcript keeps the steps; reopening the session returns them.
        const step = {
          id: start?.id,
          name: "query",
          tool: "elk.logs",
          args: { tool: "elk.logs" },
          status: "ok",
          duration_ms: end?.duration_ms,
          output: end?.output,
          anchor: 2,
        };
        assert.deepEqual(done.body.data.steps, [step]);
        const reopened = await service.watch("a", session);
        await delay(100);
        await reopened.stop();
        assert.deepEqual(reopened.events[0]?.steps, [step]);
        assert.deepEqual(reopened.events[0]?.messages, done.body.data.messages);
        assert.ok(
          String(done.body.data.updated_at) >=
            String(done.body.data.created_at),
        );

        // The sandbox step shows the owner's own stdout and exit code.
        const sandbox = await run(service, "a", "Run python");
        const ran = sandbox.events.find((e) => e.type === "tool_end");
        assert.deepEqual(
          [ran?.name, ran?.status, ran?.output, ran?.exit_code],
          ["python", "ok", "stdout of a's sandbox\n", 0],
        );
        assert.equal(
          (sandbox.done.steps as { output: string }[])[0]?.output,
          "stdout of a's sandbox\n",
        );

        // Credentials in a result never reach the web: neither this workspace's nor another's.
        const secrets = [
          "a".repeat(40),
          "b".repeat(40),
          "abcdefghijklmnopqrstuv",
          "value-of-a-token-field",
        ];
        synthetic.results.set(
          "a",
          JSON.stringify({
            id: JOB_ID,
            status: "succeeded",
            result: {
              records: [
                {
                  note: `keys ${secrets[0]} ${secrets[1]}`,
                  header: `Authorization: Bearer ${secrets[2]}`,
                  token: secrets[3],
                },
              ],
            },
          }),
        );
        const leaky = await run(service, "a", "Investigate leaks");
        const reread = await service.watch("a", leaky.session);
        await reread.stop();
        const shown = JSON.stringify([
          leaky.events,
          leaky.done,
          reread.events,
          (await api("a", "/api/session")).body,
        ]);
        for (const secret of secrets)
          assert.ok(!shown.includes(secret), secret);
        assert.match(shown, /keys \[redacted\] \[redacted\]/);

        // A refused call is "denied"; the other workspace sees none of a's steps.
        synthetic.refused.add("b");
        const refusedRun = await run(service, "b", "Investigate");
        const end2 = refusedRun.events.find((e) => e.type === "tool_end");
        assert.equal(end2?.status, "denied");
        assert.deepEqual(
          (refusedRun.done.steps as { status: string }[]).map((s) => s.status),
          ["denied"],
        );
        const bView = JSON.stringify([
          refusedRun,
          (await api("b", "/api/session")).body,
        ]);
        // Task ids are per workspace storage and may coincide; sessions and outputs may not.
        for (const leaked of [
          session,
          sandbox.session,
          leaky.session,
          "a's sandbox",
          "redacted",
        ])
          assert.ok(!bView.includes(leaked), leaked);
        assert.equal(
          (await api("b", `/api/session/${session}/context`)).status,
          404,
        );
        const foreign = await fetch(`${base}/api/event?session=${session}`, {
          headers: auth("b"),
        });
        assert.equal(foreign.status, 404);
      }

      // Interrupting a running message ends it; the session takes the next one.
      await api("a", `/api/session/${session}/prompt`, {
        text: "Stop this one",
        id: "contract-2",
      });
      assert.deepEqual(
        (await api("a", `/api/session/${session}/interrupt`, {})).body.data,
        { status: "interrupted" },
      );
      assert.notEqual(
        (await service.settle("a", session)).body.data.status,
        "running",
      );
      assert.equal(
        (
          await api("a", `/api/session/${session}/prompt`, {
            text: "Investigate after the stop",
            id: "contract-3",
          })
        ).status,
        200,
      );
      assert.equal(
        (await service.settle("a", session)).body.data.status,
        "idle",
      );
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);
