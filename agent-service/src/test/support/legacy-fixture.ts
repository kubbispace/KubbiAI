// Generates test-fixtures/pi-durable-<version>: the state directory of a service
// built with an older Pi Durable, holding one answered conversation and one killed
// while its query was running. Run it from a build of that older version:
//   node dist/test/support/legacy-fixture.js <out-dir> [server.js]
// The fixture test (dist/test/legacy-storage.js) then opens it with the current build.
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { backup, DatabaseSync } from "node:sqlite";
import { setTimeout as delay } from "node:timers/promises";
import { prepareService, startSynthetic } from "./synthetic.js";

const [out, entry] = process.argv.slice(2);
if (!out) throw new Error("usage: legacy-fixture.js <out-dir> [server.js]");
const service = resolve(import.meta.dirname, "../../..");
const pkg = JSON.parse(
  await readFile(
    join(service, "node_modules/@earendil-works/pi-durable/package.json"),
    "utf8",
  ),
);
const root = await mkdtemp(join(tmpdir(), "kubbiai-legacy-fixture-"));
const synthetic = await startSynthetic();
const runtime = await prepareService(root, synthetic, {
  workspaces: ["a", "b"],
  maxActive: 2,
  ...(entry ? { entry: resolve(entry) } : {}),
});
const child = runtime.launch();
try {
  await runtime.ready();
  const answered = String(
    (await runtime.api("a", "/api/session", {})).body.data.id,
  );
  await runtime.api("a", `/api/session/${answered}/prompt`, {
    text: "Investigate",
    id: "legacy-a-1",
  });
  const done = await runtime.settle("a", answered);
  if (!JSON.stringify(done.body).includes("Synthetic completed evidence"))
    throw new Error("answered conversation did not complete");
  const interrupted = String(
    (await runtime.api("b", "/api/session", {})).body.data.id,
  );
  synthetic.held.add("b");
  await runtime.api("b", `/api/session/${interrupted}/prompt`, {
    text: "Recover this investigation",
    id: "legacy-b-1",
  });
  const before = synthetic.operations.length;
  for (let i = 0; i < 200 && synthetic.operations.length === before; i++)
    await delay(25);
  const operation = synthetic.operations.at(-1);
  if (synthetic.operations.length === before || !operation)
    throw new Error("query did not start");
  // Killed while the query waits for its result: the tool task stays running.
  await runtime.kill(child);
  await mkdir(out, { recursive: true });
  for (const name of ["sessions.sqlite", "a.sqlite", "b.sqlite"]) {
    // The online backup reads through the WAL a killed process left behind.
    const db = new DatabaseSync(join(root, "state", name));
    await backup(db, join(out, name));
    db.close();
  }
  await writeFile(
    join(out, "fixture.json"),
    JSON.stringify(
      {
        piDurable: pkg.version,
        answered: { workspace: "a", session: answered, request: "legacy-a-1" },
        interrupted: {
          workspace: "b",
          session: interrupted,
          request: "legacy-b-1",
          operation,
        },
      },
      null,
      2,
    ) + "\n",
  );
  console.log("fixture written to", out);
} finally {
  if (child.exitCode === null && child.signalCode === null)
    await runtime.kill(child);
  await synthetic.close();
  await rm(root, { recursive: true, force: true });
}
