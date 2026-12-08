import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readdir, rm, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import {
  PI_DURABLE_VERSION,
  StorageVersions,
  UNRECORDED_VERSION,
} from "../storage.js";

test("an older storage is copied once, whole, before the new release opens it", async () => {
  const dir = await mkdtemp(join(tmpdir(), "kubbiai-storage-"));
  try {
    const versions = new StorageVersions(
      new DatabaseSync(join(dir, "sessions.sqlite")),
    );
    const file = join(dir, "a.sqlite");
    assert.equal(versions.written("a", file), undefined);
    assert.equal(await versions.prepare("a", file), undefined);
    // A writer that is still open (or was killed) keeps its last commits in the WAL.
    const writer = new DatabaseSync(file);
    writer.exec(
      "PRAGMA journal_mode=WAL; CREATE TABLE t(v TEXT); INSERT INTO t VALUES('committed');",
    );
    assert.equal(versions.written("a", file), UNRECORDED_VERSION);
    const [first, second] = await Promise.all([
      versions.prepare("a", file),
      versions.prepare("a", file),
    ]);
    writer.close();
    const copy = `${file}.pi-durable-${UNRECORDED_VERSION}.bak`;
    assert.equal(first, copy);
    assert.equal(second, copy);
    const saved = new DatabaseSync(copy, { readOnly: true });
    assert.deepEqual(
      saved
        .prepare("SELECT v FROM t")
        .all()
        .map((r) => r.v),
      ["committed"],
    );
    saved.close();
    assert.deepEqual(
      (await readdir(dir)).filter((f) => f.endsWith(".partial")),
      [],
    );
    const made = (await stat(copy)).mtimeMs;
    assert.equal(await versions.prepare("a", file), copy);
    assert.equal((await stat(copy)).mtimeMs, made);
    versions.opened("a");
    assert.equal(versions.written("a", file), PI_DURABLE_VERSION);
    assert.equal(await versions.prepare("a", file), undefined);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("a storage a newer release wrote is refused", async () => {
  const dir = await mkdtemp(join(tmpdir(), "kubbiai-storage-"));
  try {
    const db = new DatabaseSync(join(dir, "sessions.sqlite"));
    new StorageVersions(db, "99.0.0").opened("a");
    const file = join(dir, "a.sqlite");
    new DatabaseSync(file).close();
    await assert.rejects(
      new StorageVersions(db).prepare("a", file),
      /storage_written_by_newer_runtime/,
    );
    assert.deepEqual(
      (await readdir(dir)).filter((f) => f.includes(".bak")),
      [],
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
