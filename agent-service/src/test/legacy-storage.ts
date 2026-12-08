import test from "node:test";
import assert from "node:assert/strict";
import {
  copyFile,
  mkdir,
  mkdtemp,
  readFile,
  readdir,
  rm,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { PI_DURABLE_VERSION } from "../storage.js";
import {
  ANSWER,
  prepareService,
  printed,
  startSynthetic,
} from "./support/synthetic.js";

// test-fixtures/pi-durable-1.1.0: a state directory the service wrote with Pi Durable 1.1.0
// (see support/legacy-fixture.ts): one answered conversation and one killed mid-query.
const fixture = resolve(
  import.meta.dirname,
  "../../test-fixtures/pi-durable-1.1.0",
);

test(
  "a storage written by Pi Durable 1.1.0 is preserved, migrated and recovered",
  { timeout: 60000 },
  async () => {
    const meta = JSON.parse(
      await readFile(join(fixture, "fixture.json"), "utf8"),
    );
    assert.equal(meta.piDurable, "1.1.0");
    const root = await mkdtemp(join(tmpdir(), "kubbiai-legacy-"));
    const state = join(root, "state");
    await mkdir(state);
    for (const name of ["sessions.sqlite", "a.sqlite", "b.sqlite"])
      await copyFile(join(fixture, name), join(state, name));
    const synthetic = await startSynthetic();
    const service = await prepareService(root, synthetic, {
      workspaces: ["a", "b"],
      maxActive: 2,
    });
    const { api } = service;
    const { answered, interrupted } = meta;
    let child = service.launch();
    try {
      await service.ready();
      // Copied before the first open, named after the release that wrote them.
      const backups = (await readdir(state)).filter((f) => f.endsWith(".bak"));
      assert.deepEqual(backups.sort(), [
        "a.sqlite.pi-durable-1.1.0.bak",
        "b.sqlite.pi-durable-1.1.0.bak",
        "sessions.sqlite.pi-durable-1.1.0.bak",
      ]);
      // The session index of the same moment: restored with them, a rollback is consistent.
      const index = new DatabaseSync(
        join(state, "sessions.sqlite.pi-durable-1.1.0.bak"),
        {
          readOnly: true,
        },
      );
      const legacy = new DatabaseSync(join(fixture, "sessions.sqlite"), {
        readOnly: true,
      });
      for (const table of [
        "sessions",
        "requests",
        "tool_calls",
        "store_namespaces",
      ])
        assert.deepEqual(
          index.prepare(`SELECT * FROM ${table} ORDER BY 1, 2`).all(),
          legacy.prepare(`SELECT * FROM ${table} ORDER BY 1, 2`).all(),
        );
      assert.deepEqual(
        index.prepare("SELECT * FROM storage_versions").all(),
        [],
      );
      index.close();
      legacy.close();
      for (const ws of ["a", "b"]) {
        const copy = new DatabaseSync(
          join(state, `${ws}.sqlite.pi-durable-1.1.0.bak`),
          {
            readOnly: true,
          },
        );
        const original = new DatabaseSync(join(fixture, `${ws}.sqlite`), {
          readOnly: true,
        });
        for (const table of ["durable_schema", "entries", "tasks"])
          assert.deepEqual(
            copy.prepare(`SELECT * FROM ${table} ORDER BY 1`).all(),
            original.prepare(`SELECT * FROM ${table} ORDER BY 1`).all(),
          );
        copy.close();
        original.close();
      }
      // The run killed while its query waited resumes with the same idempotency key:
      // the gateway finds the job it already accepted instead of submitting another.
      const recovered = await service.settle(
        interrupted.workspace,
        interrupted.session,
      );
      assert.equal(recovered.body.data.status, "idle");
      assert.match(
        JSON.stringify(recovered.body),
        /Synthetic completed evidence/,
      );
      assert.deepEqual(synthetic.operations, [interrupted.operation]);
      const before = await api(
        answered.workspace,
        `/api/session/${answered.session}/context`,
      );
      assert.equal(before.body.data.status, "idle");
      assert.deepEqual(
        (before.body.data.messages as { role: string; text: string }[]).map(
          (m) => [m.role, m.text],
        ),
        [
          ["user", "Investigate"],
          ["assistant", ""],
          ["assistant", ANSWER],
        ],
      );
      // Steps are read from the entries 1.1.0 wrote, without a migration of our own.
      assert.deepEqual(
        (
          before.body.data.steps as {
            name: string;
            status: string;
            anchor: number;
          }[]
        ).map((step) => [step.name, step.status, step.anchor]),
        [["query", "ok", 2]],
      );
      assert.equal(
        (
          await api(
            answered.workspace,
            `/api/session/${answered.session}/prompt`,
            {
              text: "Investigate",
              id: answered.request,
            },
          )
        ).body.data.deduplicated,
        true,
      );
      // The migrated conversation takes new work, streamed to a new watcher.
      const watch = await service.watch(answered.workspace, answered.session);
      assert.equal(
        (
          await api(
            answered.workspace,
            `/api/session/${answered.session}/prompt`,
            {
              text: "Investigate again",
              id: "after-upgrade",
            },
          )
        ).status,
        200,
      );
      const after = await service.settle(answered.workspace, answered.session);
      await watch.stop();
      // The history already holds the query's result, so the model answers at once.
      assert.equal(
        (after.body.data.messages as unknown[]).length,
        (before.body.data.messages as unknown[]).length + 2,
      );
      assert.equal(printed(watch.events), ANSWER);
      const info = await api("a", "/api/info");
      assert.equal(info.body.data.version, PI_DURABLE_VERSION);
      // A restart neither copies again nor loses the migrated state.
      await service.stop(child);
      child = service.launch();
      await service.ready();
      assert.deepEqual(
        (await readdir(state)).filter((f) => f.endsWith(".bak")).sort(),
        backups.sort(),
      );
      const sessions = new DatabaseSync(join(state, "sessions.sqlite"), {
        readOnly: true,
      });
      assert.deepEqual(
        sessions
          .prepare("SELECT workspace, version FROM storage_versions ORDER BY 1")
          .all()
          .map((r) => [r.workspace, r.version]),
        [
          ["a", PI_DURABLE_VERSION],
          ["b", PI_DURABLE_VERSION],
        ],
      );
      sessions.close();
      // Pi rewrote the schema on open (1.4 migrated SQLite storages to schema 2); the copy keeps 1.
      const schema = (file: string) => {
        const db = new DatabaseSync(file, { readOnly: true });
        const row = db.prepare("SELECT version FROM durable_schema").get();
        db.close();
        return Number(row?.version);
      };
      assert.equal(schema(join(state, "a.sqlite.pi-durable-1.1.0.bak")), 1);
      assert.ok(schema(join(state, "a.sqlite")) > 1);
      assert.match(
        JSON.stringify(
          (
            await api(
              answered.workspace,
              `/api/session/${answered.session}/context`,
            )
          ).body,
        ),
        /Investigate again/,
      );
    } finally {
      await service.stop(child);
      await synthetic.close();
      await rm(root, { recursive: true, force: true });
    }
  },
);
