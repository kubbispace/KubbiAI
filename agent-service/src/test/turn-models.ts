// The gateway chooses each turn's model (ADR 0006): protocol, its proxy, a short
// ticket, and the model's window. The runtime uses them per turn and keeps the ticket
// out of its storage and logs.
import test from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { mkdtemp, readdir, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import {
  ANSWER,
  prepareService,
  type Service,
  startSynthetic,
  type Synthetic,
} from "./support/synthetic.js";

const ticket = (label: string) =>
  `tkt-${label}-${randomBytes(16).toString("hex")}`;

function model(
  synthetic: Synthetic,
  protocol: "openai" | "anthropic",
  name: string,
  issued: string,
  window = 128_000,
  output = 8192,
) {
  return {
    protocol,
    base_url: `${synthetic.url}/${protocol === "openai" ? "proxy/openai" : "anthropic"}`,
    model: name,
    ticket: issued,
    context_window: window,
    max_output: output,
  };
}

async function setup(workspaces = ["a"]) {
  const root = await mkdtemp(join(tmpdir(), "kubbiai-turns-"));
  const synthetic = await startSynthetic();
  const service = await prepareService(root, synthetic, {
    workspaces,
    maxActive: 2,
  });
  return { root, synthetic, service };
}

async function prompt(
  service: Service,
  session: string,
  text: string,
  chosen?: object,
) {
  const r = await service.api("a", `/api/session/${session}/prompt`, {
    text,
    ...(chosen ? { model: chosen } : {}),
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  return service.settle("a", session, 600);
}

/** No issued ticket in any file of the state directory (WAL included) or in the logs. */
async function assertNowhere(
  root: string,
  service: Service,
  secrets: string[],
) {
  const files = await readdir(join(root, "state"));
  assert.ok(files.some((f) => f.endsWith(".sqlite")));
  for (const file of files) {
    const bytes = await readFile(join(root, "state", file));
    for (const secret of secrets)
      assert.equal(bytes.includes(secret), false, `${secret} in ${file}`);
  }
  const logs = service.output.join("");
  for (const secret of secrets) assert.equal(logs.includes(secret), false);
}

test(
  "each turn uses the model the gateway chose; the ticket stays in memory",
  { timeout: 60000 },
  async () => {
    const { root, synthetic, service } = await setup();
    const openai = ticket("openai");
    const anthropic = ticket("anthropic");
    synthetic.tickets.add(openai).add(anthropic);
    let child = service.launch();
    try {
      await service.ready();
      const session = String(
        (await service.api("a", "/api/session", {})).body.data.id,
      );
      const first = await prompt(
        service,
        session,
        "Investigate",
        model(synthetic, "openai", "gpt-turn", openai),
      );
      assert.equal(first.body.data.status, "idle");
      const second = await prompt(
        service,
        session,
        "Investigate again",
        model(synthetic, "anthropic", "claude-turn", anthropic, 200_000),
      );
      assert.equal(second.body.data.status, "idle");
      // Without `model`, as the CLI and the old web send it: the pool's model.
      const third = await prompt(service, session, "And once more");
      assert.equal(third.body.data.status, "idle");
      const answers = (
        third.body.data.messages as { role: string; text: string }[]
      ).filter((m) => m.role === "assistant" && m.text);
      assert.deepEqual(
        answers.map((m) => m.text),
        [ANSWER, ANSWER, ANSWER],
      );
      const seen = (path: string) => [
        ...new Set(
          synthetic.requests
            .filter((r) => r.path.split("?")[0] === path)
            .map((r) => `${r.model} ${r.credential}`),
        ),
      ];
      assert.deepEqual(seen("/proxy/openai/chat/completions"), [
        `gpt-turn ${openai}`,
      ]);
      // pi-ai calls the Messages API as /v1/messages?beta=true under the base URL.
      assert.deepEqual(seen("/anthropic/v1/messages"), [
        `claude-turn ${anthropic}`,
      ]);
      assert.deepEqual(seen("/v1/chat/completions"), ["demo synthetic"]);

      // The gateway's choice is checked: its proxy only, a window that leaves room to work.
      const refused = async (chosen: object, code: string) => {
        const r = await service.api("a", `/api/session/${session}/prompt`, {
          text: "x",
          model: chosen,
        });
        assert.equal(r.status, 422);
        assert.deepEqual(r.body, { error: code });
      };
      const good = model(synthetic, "openai", "gpt-turn", openai);
      await refused(
        { ...good, base_url: "https://attacker.example/v1" },
        "model_base_url_invalid",
      );
      await refused(
        { ...good, context_window: 16_000 },
        "model_context_invalid",
      );
      await refused({ ...good, protocol: "gemini" }, "model_protocol_invalid");
      await refused({ ...good, headers: { a: "b" } }, "model_invalid");
      await refused({ ...good, ticket: "short" }, "model_ticket_invalid");

      await service.stop(child);
      child = service.launch();
      await service.ready();
      await service.stop(child);
      await assertNowhere(root, service, [openai, anthropic]);
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);

test(
  "compaction follows the window of the turn's model",
  { timeout: 90000 },
  async () => {
    const { root, synthetic, service } = await setup();
    const wide = ticket("wide");
    const narrow = ticket("narrow");
    synthetic.tickets.add(wide).add(narrow);
    synthetic.windows.set("wide", 200_000).set("narrow", 32_000);
    const child = service.launch();
    try {
      await service.ready();
      const session = String(
        (await service.api("a", "/api/session", {})).body.data.id,
      );
      synthetic.rounds = 6;
      synthetic.pageChars = 26_000;
      const notes = (r: { body: { data: Record<string, unknown> } }) =>
        (r.body.data.messages as { role: string }[]).filter(
          (m) => m.role === "note",
        ).length;
      // Six large reads fit a 200k model whole: nothing is summarized.
      const first = await prompt(
        service,
        session,
        "Investigate the NAT rules",
        model(synthetic, "openai", "wide", wide, 200_000),
      );
      assert.equal(first.body.data.status, "idle");
      assert.equal(notes(first), 0);
      assert.equal(synthetic.summaries.length, 0);
      // The same history on a 32k model passes its threshold: one summary, by that model.
      synthetic.rounds = 1;
      const second = await prompt(
        service,
        session,
        "Summarize what you found",
        model(synthetic, "openai", "narrow", narrow, 32_000, 4096),
      );
      assert.equal(second.body.data.status, "idle");
      assert.equal(notes(second), 1);
      const summarized = synthetic.requests.filter((r) => r.summary);
      assert.deepEqual(
        [...new Set(summarized.map((r) => `${r.model} ${r.credential}`))],
        [`narrow ${narrow}`],
      );
      assert.equal(synthetic.overflows, 0);
      await assertNowhere(root, service, [wide, narrow]);
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);

test(
  "a turn resumed after a restart asks the gateway for a new ticket",
  { timeout: 90000 },
  async () => {
    const { root, synthetic, service } = await setup();
    const before = ticket("before");
    const after = ticket("after");
    synthetic.tickets.add(before);
    let child = service.launch();
    try {
      await service.ready();
      const session = String(
        (await service.api("a", "/api/session", {})).body.data.id,
      );
      synthetic.held.add("a");
      const chosen = model(synthetic, "openai", "gpt-turn", before);
      assert.equal(
        (
          await service.api("a", `/api/session/${session}/prompt`, {
            text: "Investigate",
            model: chosen,
          })
        ).status,
        200,
      );
      for (let i = 0; i < 200 && synthetic.operations.length === 0; i++)
        await delay(25);
      assert.equal(synthetic.operations.length, 1);
      // The process dies mid-turn; its ticket dies with it and the proxy stops taking it.
      await service.kill(child);
      synthetic.tickets.clear();
      synthetic.tickets.add(after);
      const restarted = synthetic.requests.length;
      child = service.launch();
      await service.ready();
      let waiting: Record<string, unknown> = {};
      for (let i = 0; i < 200 && waiting.ticket_required !== true; i++) {
        waiting = (await service.api("a", `/api/session/${session}/context`))
          .body.data;
        await delay(25);
      }
      assert.equal(waiting.status, "running");
      assert.equal(waiting.ticket_required, true);
      const listed = (await service.api("a", "/api/session")).body
        .data as unknown as Record<string, unknown>[];
      assert.equal(listed[0]?.ticket_required, true);
      const watch = await service.watch("a", session);
      synthetic.release();
      await delay(300);
      // Only the same model may be renewed; then the turn goes on with the new ticket.
      assert.equal(
        (
          await service.api("a", `/api/session/${session}/ticket`, {
            model: { ...chosen, model: "other", ticket: after },
          })
        ).status,
        409,
      );
      assert.equal(
        (
          await service.api("a", `/api/session/${session}/ticket`, {
            model: { ...chosen, ticket: after },
          })
        ).status,
        200,
      );
      const done = await service.settle("a", session, 600);
      await watch.stop();
      assert.equal(done.body.data.status, "idle");
      assert.equal(done.body.data.ticket_required, undefined);
      assert.match(
        JSON.stringify(done.body.data.messages),
        /Synthetic completed evidence/,
      );
      assert.equal(watch.events[0]?.ticket_required, true);
      const resumed = synthetic.requests
        .slice(restarted)
        .filter((r) => r.path.startsWith("/proxy/"));
      assert.ok(resumed.length > 0);
      assert.ok(
        resumed.every((r) => r.credential === after),
        JSON.stringify(resumed.map((r) => r.credential.slice(0, 10))),
      );
      await service.stop(child);
      await assertNowhere(root, service, [before, after]);
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);
