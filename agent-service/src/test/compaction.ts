// A long investigation against a model whose real window is the declared one: what
// the settings before this change did (Pi's compaction defaults on a 32k window),
// and what the context policy does with the same history.
import test from "node:test";
import assert from "node:assert/strict";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import {
  createModels,
  createProvider,
  type Model,
} from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import {
  CompactionEntry,
  createRegistry,
  defineExtension,
  defineTool,
  type EntryRecord,
  Harness,
  section,
} from "@earendil-works/pi-durable";
import { MemoryStorage } from "@earendil-works/pi-durable/storage/memory";
import { int, obj, opt, str, map, unknown } from "@earendil-works/pi-schema";
import {
  boundResult,
  compactionSettings,
  contextExtension,
  contextPolicy,
} from "../context.js";
import { Knowledge } from "../knowledge.js";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  ANSWER,
  pageJob,
  pageResult,
  prepareService,
  startSynthetic,
  type Synthetic,
} from "./support/synthetic.js";

const context = BACKGROUND_CONTEXT;

/** One investigation; `fixed` wires the context policy as server.ts does. */
async function investigate(synthetic: Synthetic, fixed: boolean) {
  const policy = contextPolicy({});
  const model: Model<"openai-completions"> = {
    id: "demo",
    name: "demo",
    provider: "kubbiai",
    api: "openai-completions",
    baseUrl: synthetic.url + "/v1",
    reasoning: false,
    input: ["text"],
    contextWindow: 32_000,
    maxTokens: 4096,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  };
  const models = createModels();
  models.setProvider(
    createProvider({
      id: "kubbiai",
      name: "kubbiai",
      baseUrl: synthetic.url + "/v1",
      models: [model],
      api: openAICompletionsApi(),
      auth: {
        apiKey: {
          name: "test",
          resolve: async () => ({ auth: { apiKey: "synthetic" } }),
        },
      },
    }),
  );
  const knowledge = new Knowledge();
  const query = defineTool({
    name: "query",
    description: "Paginated query.",
    parameters: obj({
      tool: str(),
      parameters: opt(map(unknown())),
      limit: opt(int()),
    }),
    replay: "safe",
    execute: async (args) => {
      const page = Number((args.parameters as { page?: number })?.page ?? 1);
      const text = pageResult(page, synthetic.pageChars);
      return {
        output: [
          {
            type: "text" as const,
            text: fixed ? boundResult("query", text, policy) : text,
          },
        ],
      };
    },
  });
  const registry = createRegistry();
  registry.install(
    defineExtension({
      name: "kubbiai",
      tools: [query],
      sections: [section("kubbi_context", () => knowledge.instructions("a"))],
    }),
  );
  if (fixed)
    registry.install(
      contextExtension({
        policy: () => policy,
        model: () => models.getModel("kubbiai", "demo"),
        exceeded: () => {},
      }),
    );
  const runtime = await Harness.open(
    new MemoryStorage(),
    {
      models,
      registry,
      settings: {
        retry: { maxRetries: 1 },
        toolExecution: "sequential",
        stream: { timeoutMs: 60_000 },
        ...(fixed ? { compaction: compactionSettings(policy) } : {}),
      },
    },
    context,
  );
  try {
    const root = await runtime.root(context, {
      agent: {
        model: { provider: "kubbiai", modelId: "demo" },
        thinkingLevel: "off",
      },
    });
    const submission = await root.submit(
      { type: "input", content: "Investigate the NAT rules" },
      context,
    );
    const settled = await submission.wait(context);
    const page = await root.entries({}, 500, undefined, context);
    const entries = [...page.items].reverse();
    return { settled, entries, compactions: perTurn(entries) };
  } finally {
    await runtime.close(context);
  }
}

/** Compactions placed in each turn: between one model answer and the next. */
function perTurn(entries: readonly EntryRecord[]) {
  const turns: number[] = [];
  let current = 0;
  for (const entry of entries) {
    if (CompactionEntry.is(entry)) current++;
    else if (entry.model?.some((m) => m.role === "assistant")) {
      turns.push(current);
      current = 0;
    }
  }
  return [...turns, current];
}

test(
  "before: Pi's defaults on a 32k window compact every turn and fail on a large round",
  { timeout: 60000 },
  async () => {
    const synthetic = await startSynthetic();
    try {
      synthetic.window = 32_000;
      // Six reads of 26k characters, one at a time.
      synthetic.rounds = 6;
      synthetic.pageChars = 26_000;
      const long = await investigate(synthetic, false);
      assert.equal(long.settled.status, "done");
      assert.ok(Math.max(...long.compactions) <= 1);
      // From the fourth turn on, every turn summarizes again: what stays (20k) is above
      // the threshold (32k - 16k reserve) as soon as one more result arrives.
      assert.ok(
        long.compactions.filter((n) => n > 0).length >= 4,
        String(long.compactions),
      );
      // Three large reads in one answer: compaction cannot split a round, the request
      // still overflows the model, and an overflow after a compaction is not retried.
      synthetic.rounds = 3;
      synthetic.parallel = 3;
      synthetic.pageChars = 60_000;
      const round = await investigate(synthetic, false);
      assert.ok(round.compactions.some((n) => n > 0));
      assert.equal(round.settled.status, "unanswered");
      assert.match(JSON.stringify(round.settled), /exceeds the context window/);
    } finally {
      await synthetic.close();
    }
  },
);

test(
  "after: the context policy compacts rarely, once a turn at most, and answers",
  { timeout: 60000 },
  async () => {
    const synthetic = await startSynthetic();
    try {
      synthetic.window = 32_000;
      synthetic.rounds = 6;
      synthetic.pageChars = 26_000;
      const long = await investigate(synthetic, true);
      assert.equal(long.settled.status, "done");
      assert.ok(Math.max(...long.compactions) <= 1);
      assert.ok(
        long.compactions.reduce((a, b) => a + b) <= 1,
        String(long.compactions),
      );
      // The summary was asked with the origin-labelled source, not Pi's [User]: transcript.
      assert.ok(synthetic.summaries.length <= 1);
      for (const request of synthetic.summaries) {
        const source =
          /<conversation>[\s\S]*<\/conversation>/.exec(
            JSON.parse(request)[0].content[0].text,
          )?.[0] ?? "";
        assert.match(
          source,
          /^<conversation>\n<user>\nInvestigate the NAT rules\n<\/user>/,
        );
        assert.doesNotMatch(source, /\[(User|Tool result)\]:/);
      }
      synthetic.rounds = 3;
      synthetic.parallel = 3;
      synthetic.pageChars = 60_000;
      synthetic.overflows = 0;
      const round = await investigate(synthetic, true);
      assert.equal(round.settled.status, "done");
      assert.equal(synthetic.overflows, 0);
      assert.ok(Math.max(...round.compactions) <= 1);
    } finally {
      await synthetic.close();
    }
  },
);

test(
  "a summary that the model cannot make is built without it, still labelled",
  { timeout: 60000 },
  async () => {
    const synthetic = await startSynthetic();
    try {
      synthetic.window = 32_000;
      synthetic.rounds = 7;
      synthetic.pageChars = 26_000;
      synthetic.summaryFails = true;
      const long = await investigate(synthetic, true);
      assert.equal(long.settled.status, "done");
      const summary = long.entries.find((e) => CompactionEntry.is(e));
      const text = JSON.stringify(summary?.model);
      assert.match(
        text,
        /Automatic runtime summary, not written by the user/,
      );
      assert.match(text, /Model summarization failed/);
      assert.match(text, new RegExp(pageJob(1)));
    } finally {
      await synthetic.close();
    }
  },
);

test(
  "through the service: a long investigation answers, and one that cannot fit says so",
  { timeout: 90000 },
  async () => {
    const root = await mkdtemp(join(tmpdir(), "kubbiai-context-"));
    const synthetic = await startSynthetic();
    synthetic.window = 32_000;
    const service = await prepareService(root, synthetic, {
      workspaces: ["a"],
      config: { contextWindow: 32_000, maxOutputTokens: 4096 },
    });
    const child = service.launch();
    try {
      await service.ready();
      synthetic.rounds = 6;
      synthetic.pageChars = 26_000;
      const long = String(
        (await service.api("a", "/api/session", {})).body.data.id,
      );
      await service.api("a", `/api/session/${long}/prompt`, {
        text: "Investigate the NAT rules",
      });
      const done = (await service.settle("a", long, 600)).body.data as {
        status: string;
        messages: { role: string; text: string }[];
        steps: { output: string }[];
      };
      assert.equal(done.status, "idle");
      assert.equal(done.messages.at(-1)?.text, ANSWER);
      assert.ok(done.messages.filter((m) => m.role === "note").length <= 1);
      assert.equal(done.steps.length, 6);
      // The web shows each step's output bounded too (the model's copy ends with the job reference).
      assert.ok(
        done.steps.every((step) => Buffer.byteLength(step.output) <= 16_384),
      );

      // Six huge calls in one answer: compaction cannot split it, so the run ends with an explanation.
      synthetic.rounds = 1;
      synthetic.hugeCalls = 6;
      const huge = String(
        (await service.api("a", "/api/session", {})).body.data.id,
      );
      const watch = await service.watch("a", huge);
      await service.api("a", `/api/session/${huge}/prompt`, {
        text: "Run huge python",
      });
      const failed = (await service.settle("a", huge, 600)).body.data as {
        status: string;
        messages: { role: string; text: string }[];
      };
      await watch.stop();
      assert.equal(failed.status, "error");
      const explained = /exceeded the model's 32000-token context window/;
      assert.ok(
        failed.messages.some(
          (m) => m.role === "note" && explained.test(m.text),
        ),
      );
      const status = watch.events.find(
        (e) => e.type === "status" && e.status === "error",
      );
      assert.equal(status?.reason, "context_exceeded");
      assert.match(String(status?.message), explained);
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);
