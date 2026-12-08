import { readFileSync, realpathSync, statSync } from "node:fs";
import { isAbsolute, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import {
  defineTool,
  type ToolExecutionApi,
  type ToolExecutionResult,
} from "@earendil-works/pi-durable";
import { int, obj, opt, str } from "@earendil-works/pi-schema";

type Resource = {
  id: string;
  path: string;
  title: string;
  description: string;
  kind: "skill" | "reference";
  sources: string[];
};
type Document = Resource & { lines: string[] };
type Manifest = {
  agent: string;
  version: string;
  resources: Resource[];
};

const normalize = (value: string) =>
  value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

/** Only the versioned, packaged resources are addressable by the model. */
export class Knowledge {
  readonly agent: string;
  readonly version: string;
  readonly profile: string;
  private readonly documents = new Map<string, Document>();

  constructor(
    directory = fileURLToPath(new URL("../knowledge/", import.meta.url)),
  ) {
    const root = realpathSync(directory);
    let totalBytes = 0;
    const read = (path: string) => {
      const target = realpathSync(resolve(root, path));
      const local = relative(root, target);
      const stat = statSync(target);
      if (
        isAbsolute(path) ||
        isAbsolute(local) ||
        local === ".." ||
        local.startsWith(".." + sep) ||
        !stat.isFile() ||
        stat.size > 128_000
      )
        throw new Error("invalid_knowledge_resource");
      totalBytes += stat.size;
      if (totalBytes > 1_000_000) throw new Error("knowledge_bundle_too_large");
      return readFileSync(target, "utf8");
    };
    const manifest: Manifest = JSON.parse(read("manifest.json"));
    if (
      typeof manifest.agent !== "string" ||
      typeof manifest.version !== "string" ||
      !/^[a-z0-9-]{1,64}$/.test(manifest.agent) ||
      !/^[a-zA-Z0-9.-]{1,32}$/.test(manifest.version) ||
      !Array.isArray(manifest.resources) ||
      manifest.resources.length > 128
    )
      throw new Error("invalid_knowledge_manifest");
    this.agent = manifest.agent;
    this.version = manifest.version;
    this.profile = read("agent.md");
    if (this.profile.length > 12_000)
      throw new Error("agent_profile_too_large");
    for (const resource of manifest.resources) {
      if (
        !/^[a-z0-9][a-z0-9/_-]{0,127}$/.test(resource.id) ||
        !/^skills\/[a-z0-9-]+\/(?:references\/[a-z0-9-]+\.md|SKILL\.md)$/.test(
          resource.path,
        ) ||
        !["skill", "reference"].includes(resource.kind) ||
        typeof resource.title !== "string" ||
        resource.title.length > 150 ||
        typeof resource.description !== "string" ||
        resource.description.length > 500 ||
        !Array.isArray(resource.sources) ||
        resource.sources.length > 10 ||
        resource.sources.some((s) => typeof s !== "string" || s.length > 500) ||
        this.documents.has(resource.id)
      )
        throw new Error("invalid_knowledge_resource");
      const content = read(resource.path);
      if (content.split("\n").some((line) => line.length > 2000))
        throw new Error("knowledge_line_too_large");
      this.documents.set(resource.id, {
        ...resource,
        lines: content.split("\n"),
      });
    }
  }

  info() {
    return {
      id: this.agent,
      version: this.version,
      skills: [...this.documents.values()]
        .filter((d) => d.kind === "skill")
        .map(({ id, title, description }) => ({ id, title, description })),
    };
  }

  instructions(assetId: string) {
    return [
      this.profile,
      `Profile: ${this.agent}; version: ${this.version}.`,
      `Workspace asset: ${assetId}. It does not filter query results on its own; inspect available tools via context and verify coverage in each result's executed query.`,
      "Available skills (use knowledge_read with the relevant id):",
      ...this.info().skills.map((s) => `${s.id}: ${s.description}`),
    ].join("\n\n");
  }

  read(id: string, startLine = 1, maxLines = 60) {
    const doc = this.documents.get(id);
    if (!doc) throw new Error("unknown_knowledge_resource");
    if (
      !Number.isInteger(startLine) ||
      startLine < 1 ||
      startLine > doc.lines.length ||
      !Number.isInteger(maxLines) ||
      maxLines < 1 ||
      maxLines > 80
    )
      throw new Error("invalid_knowledge_range");
    const selected: string[] = [];
    let size = 0;
    for (const line of doc.lines.slice(
      startLine - 1,
      startLine - 1 + maxLines,
    )) {
      size += line.length + 1;
      if (size > 10_000) break;
      selected.push(line);
    }
    const endLine = startLine + selected.length - 1;
    return {
      id: doc.id,
      title: doc.title,
      version: this.version,
      sources: doc.sources,
      status: "documented_not_live_validated",
      start_line: startLine,
      end_line: endLine,
      total_lines: doc.lines.length,
      next_line: endLine < doc.lines.length ? endLine + 1 : null,
      content: selected
        .map((line, i) => `${startLine + i}: ${line}`)
        .join("\n"),
    };
  }

  search(query: string) {
    if (typeof query !== "string" || !query.trim() || query.length > 200)
      throw new Error("invalid_knowledge_query");
    const terms = [
      ...new Set(normalize(query).match(/[a-z0-9_.*-]{2,}/g) ?? []),
    ].slice(0, 12);
    const hits: {
      id: string;
      title: string;
      line: number;
      excerpt: string;
      score: number;
    }[] = [];
    for (const doc of this.documents.values()) {
      let best = { score: 0, index: 0 };
      for (let i = 0; i < doc.lines.length; i++) {
        const text = normalize(doc.lines[i] ?? "");
        const score = terms.filter((term) => text.includes(term)).length;
        if (score > best.score) best = { score, index: i };
      }
      if (best.score)
        hits.push({
          id: doc.id,
          title: doc.title,
          line: best.index + 1,
          excerpt: doc.lines
            .slice(Math.max(0, best.index - 1), best.index + 2)
            .join("\n")
            .slice(0, 1000),
          score: best.score,
        });
    }
    hits.sort((a, b) => b.score - a.score || a.id.localeCompare(b.id));
    return {
      version: this.version,
      status: "documented_not_live_validated",
      matches: hits.slice(0, 5).map(({ score: _, ...hit }) => hit),
      more_matches: hits.length > 5,
    };
  }
}

export function knowledgeTools(
  knowledge: Knowledge,
  authorize: (api: ToolExecutionApi) => Promise<ToolExecutionResult | undefined>,
) {
  const unavailable = (refused: boolean) => ({
    isError: true,
    output: [
      {
        type: "text" as const,
        text: "Knowledge unavailable. Check session, resource id, and line range; do not invent content.",
      },
    ],
    // For the web's step status; the model reads the same text either way.
    ...(refused ? { details: { outcome: "denied" } } : {}),
  });
  const execute = async (operation: () => unknown, api: ToolExecutionApi) => {
    let rejected: ToolExecutionResult | undefined;
    try {
      // Recheck the human session even when reading local packaged references.
      rejected = await authorize(api);
    } catch (error) {
      return unavailable((error as { denied?: boolean }).denied === true);
    }
    if (rejected) return rejected;
    try {
      return {
        output: [{ type: "text" as const, text: JSON.stringify(operation()) }],
      };
    } catch {
      return unavailable(false);
    }
  };
  return [
    defineTool({
      name: "knowledge_search",
      description:
        "Search packaged KubbiAI operational knowledge. Does not query live systems or grant additional permissions.",
      parameters: obj({ query: str({ minLength: 1, maxLength: 200 }) }),
      replay: "safe",
      execute: (args, api) => execute(() => knowledge.search(args.query), api),
    }),
    defineTool({
      name: "knowledge_read",
      description:
        "Read a packaged skill or reference by the id returned in the catalog or search. Use next_line to continue; cite id and version.",
      parameters: obj({
        id: str({ minLength: 1, maxLength: 128 }),
        start_line: opt(int({ minimum: 1 })),
        max_lines: opt(int({ minimum: 1, maximum: 80 })),
      }),
      replay: "safe",
      execute: (args, api) =>
        execute(
          () => knowledge.read(args.id, args.start_line, args.max_lines),
          api,
        ),
    }),
  ] as const;
}
