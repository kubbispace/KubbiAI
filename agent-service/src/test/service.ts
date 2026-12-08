import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";
import {
  ANSWER,
  prepareService,
  printed,
  startSynthetic,
} from "./support/synthetic.js";

test(
  "real Pi service enforces ownership, capacity, idempotency and durable restart",
  { timeout: 45000 },
  async () => {
    const root = await mkdtemp(join(tmpdir(), "kubbiai-pi-test-"));
    const synthetic = await startSynthetic();
    const service = await prepareService(root, synthetic, {
      workspaces: ["a", "b"],
    });
    const { api } = service;
    let child = service.launch();
    try {
      await service.ready();
      assert.equal(
        (await fetch(`http://127.0.0.1:${service.port}/api/session`)).status,
        401,
      );
      const a = String((await api("a", "/api/session", {})).body.data.id);
      const b = String((await api("b", "/api/session", {})).body.data.id);
      assert.equal((await api("b", `/api/session/${a}/context`)).status, 404);
      const watch = await service.watch("a", a);
      assert.equal(
        (
          await api("a", `/api/session/${a}/prompt`, {
            text: "Investigate",
            id: "request-1",
          })
        ).status,
        200,
      );
      assert.equal(
        (
          await api("b", `/api/session/${b}/prompt`, {
            text: "Investigate",
            id: "request-b",
          })
        ).status,
        429,
      );
      const completed = await service.settle("a", a, 100);
      assert.match(
        JSON.stringify(completed.body),
        /Synthetic completed evidence/,
      );
      assert.equal(synthetic.toolCalls, 1);
      await watch.stop();
      // Replays the CLI: the streamed answer is printed once, whole.
      assert.ok(watch.events.some((e) => e.type === "text_delta"));
      assert.equal(printed(watch.events), ANSWER);
      assert.deepEqual(
        watch.events.filter((e) => e.type === "tool_start").map((e) => e.tool),
        ["elk.logs"],
      );
      assert.equal(
        (
          await api("a", `/api/session/${a}/prompt`, {
            text: "Investigate",
            id: "request-1",
          })
        ).body.data.deduplicated,
        true,
      );
      assert.equal(
        (
          await api("a", `/api/session/${a}/prompt`, {
            text: "Different",
            id: "request-1",
          })
        ).status,
        409,
      );
      const duplicate = service.launch();
      const [code] = await once(duplicate, "exit");
      assert.equal(code, 1);
      await service.stop(child);
      child = service.launch();
      await service.ready();
      assert.match(
        JSON.stringify((await api("a", `/api/session/${a}/context`)).body),
        /Synthetic completed evidence/,
      );
      assert.equal((await api("b", `/api/session/${a}/context`)).status, 404);
      assert.equal(
        (
          await api("b", `/api/session/${b}/prompt`, {
            text: "Recover this investigation",
            id: "recovery-1",
          })
        ).status,
        200,
      );
      for (let i = 0; i < 100 && synthetic.toolCalls < 2; i++) await delay(10);
      assert.equal(synthetic.toolCalls, 2);
      await delay(20);
      await service.kill(child);
      child = service.launch();
      await service.ready();
      assert.match(
        JSON.stringify((await service.settle("b", b, 100)).body),
        /Synthetic completed evidence/,
      );
      assert.equal(synthetic.toolCalls, 2);
      async function knowledgeRound(text: string) {
        const id = String((await api("a", "/api/session", {})).body.data.id);
        assert.equal(
          (await api("a", `/api/session/${id}/prompt`, { text })).status,
          200,
        );
        return service.settle("a", id);
      }
      assert.match(
        JSON.stringify(
          (await knowledgeRound("Inspect documented knowledge")).body,
        ),
        /Documented knowledge received/,
      );
      assert.equal(synthetic.contextCalls, 1);
      synthetic.contextAllowed = false;
      assert.match(
        JSON.stringify((await knowledgeRound("Inspect denied knowledge")).body),
        /Knowledge denied/,
      );
      assert.equal(synthetic.contextCalls, 2);
      synthetic.contextAllowed = true;
      await knowledgeRound("Repeat knowledge until limited");
      assert.equal(synthetic.contextCalls, 14);
      assert.equal(synthetic.toolCalls, 2);
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);
