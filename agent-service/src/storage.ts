import {
  closeSync,
  existsSync,
  fsyncSync,
  openSync,
  readFileSync,
  renameSync,
  rmSync,
} from "node:fs";
import { dirname } from "node:path";
import { backup, DatabaseSync } from "node:sqlite";

/** The Pi Durable release this build runs. */
export const PI_DURABLE_VERSION: string = JSON.parse(
  readFileSync(
    new URL(import.meta.resolve("@earendil-works/pi-durable/package.json")),
    "utf8",
  ),
).version;

/** Storages that predate the record were written by 1.1.0, the only release shipped before it. */
export const UNRECORDED_VERSION = "1.1.0";

function compare(a: string, b: string) {
  const [x, y] = [a, b].map((v) => v.split(".").map((n) => Number(n)));
  for (let i = 0; i < 3; i++) {
    const d = (x?.[i] ?? 0) - (y?.[i] ?? 0);
    if (d) return Math.sign(d);
  }
  return 0;
}

function sync(path: string) {
  const fd = openSync(path, "r");
  try {
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
}

/**
 * Copies a SQLite database once to `<file>.pi-durable-<written>.bak`, atomically: the
 * copy is written aside, flushed and renamed into place, so a crash leaves either no
 * copy or a whole one, and a later call that finds it leaves it.
 */
export async function preserve(file: string, written: string) {
  const target = `${file}.pi-durable-${written}.bak`;
  if (existsSync(target)) return target;
  const partial = target + ".partial";
  rmSync(partial, { force: true });
  // The online backup reads through a WAL left by a process that was killed.
  const source = new DatabaseSync(file);
  try {
    await backup(source, partial);
  } finally {
    source.close();
  }
  sync(partial);
  renameSync(partial, target);
  sync(dirname(target));
  return target;
}

/**
 * Which Pi Durable release last opened each workspace storage. Pi migrates a storage
 * when a newer release first opens it, and older releases cannot open the result
 * (1.4 rebuilt the SQLite schema, 1.6 raised the task versions), so the first open
 * by a new release is preceded by a copy an operator can roll back to.
 */
export class StorageVersions {
  private readonly preparing = new Map<string, Promise<string | undefined>>();

  constructor(
    private readonly db: DatabaseSync,
    private readonly current = PI_DURABLE_VERSION,
  ) {
    db.exec(
      "CREATE TABLE IF NOT EXISTS storage_versions(workspace TEXT PRIMARY KEY, version TEXT NOT NULL);",
    );
  }

  /** The release that wrote the storage, or undefined when it does not exist yet. */
  written(workspace: string, file: string): string | undefined {
    const row = this.db
      .prepare("SELECT version FROM storage_versions WHERE workspace=?")
      .get(workspace);
    if (row) return String(row.version);
    return existsSync(file) ? UNRECORDED_VERSION : undefined;
  }

  /**
   * Before this release first opens a storage an older one wrote, copies it once to
   * `<file>.pi-durable-<older>.bak`, atomically: the copy is written aside, flushed and
   * renamed into place, so a crash leaves either no copy or a whole one, and a later
   * start that finds it leaves it. A storage a newer release wrote is refused: this one
   * could misread it. Returns the copy's path when one exists for this upgrade.
   */
  prepare(workspace: string, file: string): Promise<string | undefined> {
    // One copy at a time per workspace: startup and a lazy open may ask together.
    const pending = this.preparing.get(workspace) ?? this.copy(workspace, file);
    this.preparing.set(workspace, pending);
    return pending.finally(() => this.preparing.delete(workspace));
  }

  private async copy(workspace: string, file: string) {
    const written = this.written(workspace, file);
    if (written === undefined || written === this.current) return undefined;
    if (compare(written, this.current) > 0)
      throw new Error("storage_written_by_newer_runtime");
    return preserve(file, written);
  }

  /**
   * The upgrade this start makes, if any: the oldest release among the storages of
   * `workspaces` (file per workspace id). Refuses storages a newer release wrote.
   */
  upgradingFrom(workspaces: [string, string][]): string | undefined {
    let oldest: string | undefined;
    for (const [workspace, file] of workspaces) {
      const written = this.written(workspace, file);
      if (written === undefined || written === this.current) continue;
      if (compare(written, this.current) > 0)
        throw new Error("storage_written_by_newer_runtime");
      if (!oldest || compare(written, oldest) < 0) oldest = written;
    }
    return oldest;
  }

  /** Records that this release opened the storage. */
  opened(workspace: string) {
    this.db
      .prepare(
        "INSERT INTO storage_versions VALUES(?,?) ON CONFLICT(workspace) DO UPDATE SET version=excluded.version",
      )
      .run(workspace, this.current);
  }
}
