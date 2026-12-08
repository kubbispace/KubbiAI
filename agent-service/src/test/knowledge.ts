import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp, mkdir, writeFile, symlink, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import type { ToolExecutionApi } from "@earendil-works/pi-durable";
import { Knowledge, knowledgeTools } from "../knowledge.js";

test("packaged references are searchable, paginated and distinct from live evidence", () => {
  const knowledge = new Knowledge();
  const hit = knowledge.search("tool-executor").matches[0];
  assert.ok(hit);
  const reference = knowledge.read(hit.id, hit.line);
  assert.match(reference.content, /tool-executor/);
  assert.equal(reference.status, "documented_not_live_validated");
  assert.ok(reference.sources.length);
  let start: number | null = 1;
  let lines = 0;
  while (start !== null) {
    const page = knowledge.read("kubbi/tool-gateway", start, 20);
    assert.ok(page.content.length < 11_000);
    assert.ok(page.end_line >= start);
    lines += page.end_line - start + 1;
    start = page.next_line;
  }
  assert.equal(lines, knowledge.read("kubbi/tool-gateway").total_lines);
  assert.throws(() => knowledge.read("../../model-key"));
  assert.throws(() => knowledge.read("kubbi/tool-gateway", 0));
  assert.throws(() => knowledge.read("kubbi/tool-gateway", 1, 1000));
  assert.throws(() => knowledge.search("x".repeat(201)));
  assert.deepEqual(knowledge.search("zzneverknownzz").matches, []);
});

test("knowledge tools recheck authorization on every read and preserve limits", async () => {
  let permitted = true;
  let calls = 0;
  const knowledge = new Knowledge();
  const tools = knowledgeTools(knowledge, async () => {
    calls++;
    if (!permitted) throw new Error("synthetic expired session");
    return undefined;
  });
  const read = tools[1];
  assert.ok(read);
  const api = {} as ToolExecutionApi;
  const result = await read.execute(
    { id: "kubbi/tool-gateway" },
    api,
    BACKGROUND_CONTEXT,
  );
  assert.match(JSON.stringify(result), /tool-executor/);
  permitted = false;
  const denied = await read.execute(
    { id: "kubbi/tool-gateway" },
    api,
    BACKGROUND_CONTEXT,
  );
  assert.equal(denied.isError, true);
  assert.doesNotMatch(
    JSON.stringify(denied),
    /tool-executor|synthetic expired/,
  );
  assert.equal(calls, 2);
  const limited = knowledgeTools(knowledge, async () => ({
    content: [],
    isError: true,
    control: { terminate: true },
  }))[0];
  assert.ok(limited);
  assert.equal(
    (await limited.execute({ query: "executor" }, api, BACKGROUND_CONTEXT))
      .control?.terminate,
    true,
  );
});

test("a packaged resource cannot escape its directory through a symlink", async () => {
  const temp = await mkdtemp(join(tmpdir(), "kubbiai-knowledge-"));
  const root = join(temp, "bundle");
  try {
    await mkdir(join(root, "skills/test/references"), { recursive: true });
    await writeFile(join(root, "agent.md"), "Synthetic profile");
    await writeFile(
      join(temp, "outside.md"),
      "Synthetic unregistered private content",
    );
    await symlink(
      join(temp, "outside.md"),
      join(root, "skills/test/references/escape.md"),
    );
    await writeFile(
      join(root, "manifest.json"),
      JSON.stringify({
        agent: "test",
        version: "1",
        resources: [
          {
            id: "test/escape",
            path: "skills/test/references/escape.md",
            kind: "reference",
            title: "Escape",
            description: "Synthetic fixture",
            sources: [],
          },
        ],
      }),
    );
    assert.throws(() => new Knowledge(root), /invalid_knowledge_resource/);
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
});
