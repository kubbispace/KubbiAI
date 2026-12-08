import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { fstatSync, readFileSync, mkdirSync, existsSync } from "node:fs";
import {
  createServer,
  type IncomingMessage,
  type ServerResponse,
} from "node:http";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import {
  createModels,
  createProvider,
  type AssistantMessage,
  type Model,
  type MutableModels,
} from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import { isContextOverflow } from "@earendil-works/pi-ai/utils/overflow";
import {
  createRegistry,
  defineExtension,
  defineTool,
  Harness,
  section,
  type Conversation,
  type ConversationId,
  type LiveState,
  type ToolExecutionApi,
} from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "@earendil-works/pi-durable/storage/sqlite/node";
import {
  arr,
  int,
  map,
  obj,
  opt,
  str,
  unknown,
  unsafe,
} from "@earendil-works/pi-schema";
import {
  boundResult,
  compactionSettings,
  type ContextConfig,
  type ContextPolicy,
  contextExtension,
  contextPolicy,
} from "./context.js";
import { Knowledge, knowledgeTools } from "./knowledge.js";
import {
  parseTurnModel,
  providerId,
  type TurnModel,
  TurnModelError,
  Tickets,
  turnProvider,
} from "./models.js";
import { PI_DURABLE_VERSION, preserve, StorageVersions } from "./storage.js";
import { Redactor } from "./redact.js";
import {
  NOTICE_KIND,
  type Notice,
  NoticeStream,
  transcript,
} from "./transcript.js";

type Workspace = {
  id: string;
  assetId: string;
  passwordFile: string;
  mcpKeyFile: string;
  mcpUrl: string;
};
type Config = ContextConfig & {
  host: string;
  port: number;
  stateDir: string;
  modelUrl: string;
  model: string;
  modelKeyFile: string;
  maxActive: number;
  maxPerWorkspace: number;
  workspaces: Workspace[];
};
type SessionRow = {
  id: string;
  workspace: string;
  conversation: ConversationId;
  title: string;
  status: string;
  request_id: string | null;
};
const context = BACKGROUND_CONTEXT;
const configPath = process.env.KUBBI_PI_CONFIG;
if (!configPath) throw new Error("runtime_configuration_required");
const config: Config = JSON.parse(readFileSync(configPath, "utf8"));
const knowledge = new Knowledge();
const modelSeparator = config.model.indexOf("/");
const provider = config.model.slice(0, modelSeparator);
const modelId = config.model.slice(modelSeparator + 1);
if (modelSeparator < 1 || !modelId) throw new Error("invalid_model");
// The approved model's window, answer reserve and compaction threshold and target
// (context.ts); an inconsistent configuration stops the service here.
const policy = contextPolicy(config);
/** `<workspace>:<conversation>` whose last request did not fit even after compaction and references. */
const exceeded = new Set<string>();
/** A resumed turn waits this long for the gateway's new ticket before it gives up. */
const TICKET_WAIT_MS = 10 * 60_000;
const tickets = new Tickets({
  timeoutMs: TICKET_WAIT_MS,
  required: (session) =>
    emit(session, { type: "status", status: "running", ticket: "required" }),
});
/** Per workspace: its models, and the model and policy each conversation's turn uses. */
type Turns = {
  models: MutableModels;
  /** By conversation id; absent: the pool's model and policy. */
  chosen: Map<string, { provider: string; modelId: string; policy: ContextPolicy }>;
};
const turns = new Map<string, Turns>();
// The launcher holds an inherited advisory lock for this process's lifetime.
// A second owner of the same persistent volume must fail before opening SQLite.
if (!process.env.KUBBI_PI_LOCK_FD)
  throw new Error("exclusive_state_lock_required");
fstatSync(Number(process.env.KUBBI_PI_LOCK_FD));
mkdirSync(config.stateDir, { recursive: true, mode: 0o700 });
const db = new DatabaseSync(join(config.stateDir, "sessions.sqlite"));
db.exec(
  "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, workspace TEXT NOT NULL, conversation INTEGER NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, request_id TEXT); CREATE INDEX IF NOT EXISTS sessions_workspace ON sessions(workspace); CREATE TABLE IF NOT EXISTS requests(workspace TEXT NOT NULL, session TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL, accepted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(workspace, id));",
);
const active = new Set<string>();
db.exec(
  "CREATE TABLE IF NOT EXISTS tool_calls(workspace TEXT NOT NULL, operation TEXT NOT NULL, request TEXT NOT NULL, PRIMARY KEY(workspace, operation));",
);
db.exec(
  "CREATE TABLE IF NOT EXISTS store_namespaces(workspace TEXT PRIMARY KEY, id TEXT NOT NULL);",
);
// Times of each session, kept beside the table the previous release also reads; the
// triggers keep them for every insert and status or title change, recovery included.
db.exec(
  "CREATE TABLE IF NOT EXISTS session_times(id TEXT PRIMARY KEY, created_at TEXT, updated_at TEXT NOT NULL);" +
    "CREATE TRIGGER IF NOT EXISTS session_created AFTER INSERT ON sessions BEGIN INSERT OR REPLACE INTO session_times VALUES(NEW.id, strftime('%Y-%m-%dT%H:%M:%fZ','now'), strftime('%Y-%m-%dT%H:%M:%fZ','now')); END;" +
    "CREATE TRIGGER IF NOT EXISTS session_updated AFTER UPDATE OF title, status ON sessions BEGIN INSERT INTO session_times VALUES(NEW.id, NULL, strftime('%Y-%m-%dT%H:%M:%fZ','now')) ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at; END;",
);
// The model a session's turns use when the gateway chose one (ADR 0006): what is needed
// to resume after a restart. Never the ticket.
db.exec(
  "CREATE TABLE IF NOT EXISTS session_models(id TEXT PRIMARY KEY, protocol TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL, context_window INTEGER NOT NULL, max_output INTEGER NOT NULL);",
);
const versions = new StorageVersions(db);
// Credentials this process holds, re-read at most once a second (files rotate).
let held = { at: 0, values: [] as string[] };
const redactor = new Redactor(() => {
  if (Date.now() - held.at > 1000) {
    const values: string[] = [];
    for (const file of [
      config.modelKeyFile,
      ...config.workspaces.flatMap((w) => [w.passwordFile, w.mcpKeyFile]),
    ])
      try {
        values.push(readFileSync(file, "utf8").trim());
      } catch {}
    held = { at: Date.now(), values };
  }
  return held.values;
});
const subscribers = new Map<string, Set<(notice: Notice) => void>>();
const opening = new Map<string, Promise<Harness>>();
let peakActive = 0;
let stopping = false;

function emit(id: string, notice: Notice) {
  for (const send of subscribers.get(id) ?? []) send(notice);
}
function json(res: ServerResponse, status: number, value: unknown) {
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
  });
  res.end(JSON.stringify(value));
}
function fail(status: number, code = "operation_unavailable"): never {
  throw Object.assign(new Error("request_rejected"), { status, code });
}
function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) fail(422);
  return value as Record<string, unknown>;
}
async function body(req: IncomingMessage) {
  let size = 0;
  const parts: Buffer[] = [];
  for await (const chunk of req) {
    size += chunk.length;
    if (size > 32768) fail(413);
    parts.push(chunk);
  }
  return object(JSON.parse(Buffer.concat(parts).toString() || "{}"));
}
function row(id: string, ws: Workspace): SessionRow {
  const item = db
    .prepare("SELECT * FROM sessions WHERE id=? AND workspace=?")
    .get(id, ws.id) as SessionRow | undefined;
  if (!item) fail(404);
  return item;
}
function toolLimit() {
  return {
    isError: true,
    output: [
      {
        type: "text" as const,
        text: "Limit of 12 tool calls per message reached.",
      },
    ],
    // For the web's step status; the model reads only the output.
    details: { outcome: "denied" },
    control: { terminate: true as const },
  };
}
/** The gateway refused this workspace's key or session (HTTP 401/403). */
const denied = (message: string) =>
  Object.assign(new Error(message), { denied: true as const });
function reserveToolCall(
  ws: Workspace,
  namespace: string,
  api: ToolExecutionApi,
) {
  const operation = createHash("sha256")
    .update(ws.id + ":" + namespace + ":" + api.taskId)
    .digest("hex");
  const owner = db
    .prepare(
      "SELECT request_id FROM sessions WHERE workspace=? AND conversation=?",
    )
    .get(ws.id, api.conversationId);
  if (!owner?.request_id) throw new Error("missing_run_owner");
  const recorded = db
    .prepare("SELECT 1 FROM tool_calls WHERE workspace=? AND operation=?")
    .get(ws.id, operation);
  if (!recorded) {
    const count = db
      .prepare(
        "SELECT COUNT(*) AS n FROM tool_calls WHERE workspace=? AND request=?",
      )
      .get(ws.id, owner.request_id);
    if (!count) fail(500);
    if (Number(count.n) >= 12) return null;
    db.prepare("INSERT INTO tool_calls VALUES(?,?,?)").run(
      ws.id,
      operation,
      owner.request_id,
    );
  }
  return operation;
}
async function rpc(
  ws: Workspace,
  name: string,
  args: unknown,
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  const response = await fetch(ws.mcpUrl, {
    method: "POST",
    signal: AbortSignal.any([
      AbortSignal.timeout(310_000),
      ...(signal ? [signal] : []),
    ]),
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + readFileSync(ws.mcpKeyFile, "utf8").trim(),
    },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: randomUUID(),
      method: name,
      params: name === "tools/call" ? args : {},
    }),
  });
  if (response.status === 401 || response.status === 403)
    throw denied("tool_gateway_rejected");
  if (!response.ok) throw new Error("tool_gateway_unavailable");
  const raw = await response.text();
  if (Buffer.byteLength(raw) > 256_000)
    throw new Error("tool_result_too_large");
  const responseBody = object(JSON.parse(raw));
  if (responseBody.error) throw new Error("tool_gateway_rejected");
  return object(responseBody.result);
}
function storageFile(ws: Workspace) {
  return join(config.stateDir, ws.id + ".sqlite");
}
/** Calls a gateway MCP tool; its result is the tool result the model reads. */
async function callGateway(
  ws: Workspace,
  params: Record<string, unknown>,
  bound: ContextPolicy,
  signal?: AbortSignal,
) {
  try {
    const result = await rpc(ws, "tools/call", params, signal);
    // A result larger than the model should take keeps its head and a pointer to the job.
    const tool = String(params.name);
    return {
      output: (result.content as { type: "text"; text: string }[]).map((b) =>
        b.type === "text" ? { ...b, text: boundResult(tool, b.text, bound) } : b,
      ),
      isError: result.isError === true,
    };
  } catch (error) {
    if (!(error as { denied?: boolean }).denied) throw error;
    return {
      isError: true,
      output: [
        {
          type: "text" as const,
          text: "The gateway rejected the call: workspace session or access is not authorized.",
        },
      ],
      details: { outcome: "denied" },
    };
  }
}
async function open(ws: Workspace): Promise<Harness> {
  const existing = opening.get(ws.id);
  if (existing) return existing;
  const promise = (async () => {
    const file = storageFile(ws);
    const chosen: Turns["chosen"] = new Map();
    const policyOf = (conversation: unknown) =>
      chosen.get(String(conversation))?.policy ?? policy;
    if (
      !existsSync(file) &&
      db.prepare("SELECT 1 FROM sessions WHERE workspace=? LIMIT 1").get(ws.id)
    )
      throw new Error("missing_runtime_state");
    db.prepare("INSERT OR IGNORE INTO store_namespaces VALUES(?,?)").run(
      ws.id,
      randomUUID(),
    );
    const namespaceRow = db
      .prepare("SELECT id FROM store_namespaces WHERE workspace=?")
      .get(ws.id);
    if (!namespaceRow) fail(500);
    const namespace = String(namespaceRow.id);
    const catalogue = await rpc(ws, "tools/list", {});
    const tools = catalogue.tools as {
      name: string;
      inputSchema: { properties?: { tool?: { enum?: string[] } } };
    }[];
    const names =
      tools.find((t) => t.name === "query")?.inputSchema.properties?.tool
        ?.enum ?? [];
    if (!names.length) throw new Error("empty_tool_catalogue");
    const registry = createRegistry();
    const query = defineTool({
      name: "query",
      description:
        "Run an authorized read query through the KubbiAI Tool Gateway. Cite the returned job ID.",
      parameters: obj({
        // A string schema with the enum, as offered before: some OpenAI-compatible
        // gateways reject an enum without "type".
        tool: unsafe<string>({ type: "string", enum: names }),
        parameters: opt(
          map(unknown(), {
            description:
              "Only fields defined in the tool's parameters_schema (see context); do not include limit or cursor here.",
          }),
        ),
        limit: opt(
          int({
            minimum: 1,
            maximum: 100,
            description:
              "Maximum number of records; also caps size in search queries. Passed outside parameters.",
          }),
        ),
        cursor: opt(str({ maxLength: 2048 })),
      }),
      replay: "safe",
      execute: async (args, api, callContext) => {
        const operation_id = reserveToolCall(ws, namespace, api);
        if (!operation_id) return toolLimit();
        return callGateway(
          ws,
          { name: "query", arguments: args, _meta: { operation_id } },
          policyOf(api.conversationId),
          callContext.abortSignal,
        );
      },
    });
    const sandboxNote =
      "Runs in the workspace owner's isolated sandbox with working directory /tmp: files persist for 7 days " +
      "from last modification and are visible only to the owner. Each ID in jobs writes jobs/<id>.json (the " +
      "job result) and, when exported, jobs/<id>.parquet. To chain queries from scripts, use the kubbi Python " +
      "SDK and CLI (read skill/kubbi-sandbox-sdk). pip install writes to /tmp; outbound access reaches only " +
      "operator-approved domains. Print only what you need to inspect; output is truncated.";
    const sandboxTool = (name: "python" | "bash", field: "code" | "command", summary: string) =>
      defineTool({
        name,
        description: summary + " " + sandboxNote,
        parameters: obj({
          [field]: str({ minLength: 1, maxLength: 20_000 }),
          jobs: opt(arr(str({ maxLength: 64 }), { maxItems: 5 })),
          timeout: opt(
            int({ minimum: 1, maximum: 300, description: "Seconds; default 60." }),
          ),
        }),
        replay: "safe",
        execute: async (args, api, callContext) => {
          if (!reserveToolCall(ws, namespace, api)) return toolLimit();
          return callGateway(
            ws,
            { name, arguments: args },
            policyOf(api.conversationId),
            callContext.abortSignal,
          );
        },
      });
    const python = sandboxTool(
      "python",
      "code",
      "Execute Python 3 with pandas, pyarrow, duckdb, numpy, and httpx.",
    );
    const bash = sandboxTool(
      "bash",
      "command",
      "Execute a bash script with jq, rg, curl, unzip, and python.",
    );
    const job = defineTool({
      name: "job",
      description:
        "Track an existing job by ID and return its result once finished. Use after an operator " +
        "approves a write action instead of resubmitting the call.",
      parameters: obj({ id: str({ pattern: "^[0-9a-f-]{36}$" }) }),
      replay: "safe",
      execute: async (args, api, callContext) => {
        if (!reserveToolCall(ws, namespace, api)) return toolLimit();
        return callGateway(
          ws,
          { name: "job", arguments: args },
          policyOf(api.conversationId),
          callContext.abortSignal,
        );
      },
    });
    // Platform connector actions through the KubbiAI Tool Gateway (fair queue, admin limits);
    // write actions wait for human approval in the platform, never in a model path.
    const action = defineTool({
      name: "ferramenta",
      description:
        "Call a KubbiAI Tool Gateway connector action (e.g. Elasticsearch, firewall, ITSM). " +
        "Read actions return results immediately; write actions pause for human approval. " +
        "Available actions, parameters, and connections are listed in context.",
      parameters: obj({
        conector: str({ pattern: "^[a-z][a-z0-9_-]{0,23}$" }),
        acao: str({ pattern: "^[a-z][a-z0-9_]{0,59}$" }),
        conexao: opt(int({ minimum: 1 })),
        // Fan out the same read query to one, several, or all authorized zones (empty = all).
        edges: opt(
          arr(str({ pattern: "^[a-z0-9][a-z0-9_-]{0,39}$" }), {
            maxItems: 20,
            description: "Target zones to query (for example zone-a, zone-b); empty queries all authorized zones.",
          }),
        ),
        parametros: opt(
          map(unknown(), {
            description: "Action parameters as described in context (time window required for searches).",
          }),
        ),
      }),
      replay: "safe",
      execute: async (args, api, callContext) => {
        if (!reserveToolCall(ws, namespace, api)) return toolLimit();
        return callGateway(
          ws,
          { name: "ferramenta", arguments: args },
          policyOf(api.conversationId),
          callContext.abortSignal,
        );
      },
    });
    const contextTool = defineTool({
      name: "context",
      description:
        "Workspace asset and schemas of available tools and connector actions.",
      parameters: obj({}),
      replay: "safe",
      execute: async (_args, api) => {
        if (!reserveToolCall(ws, namespace, api)) return toolLimit();
        return callGateway(
          ws,
          { name: "context", arguments: {} },
          policyOf(api.conversationId),
        );
      },
    });
    registry.install(
      defineExtension({
        name: "kubbiai",
        tools: [
          query,
          job,
          contextTool,
          ...(tools.some((t) => t.name === "ferramenta") ? [action] : []),
          ...(tools.some((t) => t.name === "python") ? [python] : []),
          ...(tools.some((t) => t.name === "bash") ? [bash] : []),
          ...knowledgeTools(knowledge, async (api) => {
            if (!reserveToolCall(ws, namespace, api)) return toolLimit();
            const result = await rpc(ws, "tools/call", {
              name: "context",
              arguments: {},
            });
            if (result.isError === true) throw denied("session_unavailable");
            return undefined;
          }),
        ],
        sections: [
          section("kubbi_context", () => knowledge.instructions(ws.assetId)),
        ],
      }),
    );
    const model: Model<"openai-completions"> = {
      id: modelId,
      name: modelId,
      provider: provider,
      api: "openai-completions",
      baseUrl: config.modelUrl,
      reasoning: false,
      input: ["text"],
      contextWindow: policy.contextWindow,
      maxTokens: policy.maxOutputTokens,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    };
    const models = createModels();
    models.setProvider(
      createProvider({
        id: provider,
        name: provider,
        baseUrl: config.modelUrl,
        models: [model],
        api: openAICompletionsApi(),
        auth: {
          apiKey: {
            name: "approved",
            resolve: async () => ({
              auth: {
                apiKey: readFileSync(config.modelKeyFile, "utf8").trim(),
              },
            }),
          },
        },
      }),
    );
    await versions.prepare(ws.id, file);
    registry.install(
      contextExtension({
        policy: policyOf,
        model: (conversation) => {
          const turn = chosen.get(conversation);
          return turn
            ? models.getModel(turn.provider, turn.modelId)
            : models.getModel(provider, modelId);
        },
        // Conversation ids repeat across workspace storages: key by both.
        exceeded: (conversationId) => exceeded.add(`${ws.id}:${conversationId}`),
      }),
    );
    const harness = await Harness.open(
      await openNodeSqliteStorage(file),
      {
        models,
        registry,
        settings: {
          contextRetentionMs: 30_000,
          compaction: compactionSettings(policy),
          progress: { partialIntervalMs: 100, outputIntervalMs: 100 },
          retry: { maxRetries: 1 },
          toolExecution: "sequential",
          stream: { timeoutMs: 300_000 },
        },
        onReport: () => {
          /* Provider diagnostics can contain credentials or evidence; expose only status. */
        },
      },
      context,
    );
    versions.opened(ws.id);
    // Recovery has the same admission bound as new work. Each store has one process owner.
    const interrupted = db
      .prepare("SELECT * FROM sessions WHERE workspace=? AND status='running'")
      .all(ws.id) as SessionRow[];
    if (active.size + interrupted.length > config.maxActive) {
      await harness.close(context);
      fail(503);
    }
    for (const item of interrupted) active.add(item.id);
    peakActive = Math.max(peakActive, active.size);
    turns.set(ws.id, { models, chosen });
    // A turn on a gateway model resumes with its provider, but the ticket it had died
    // with the process: its next request waits for a new one (tickets.wait).
    for (const item of interrupted) {
      const turn = sessionModel(item.id);
      if (!turn) continue;
      choose(ws, item, turn);
      tickets.require(item.id);
    }
    harness.resume();
    for (const item of interrupted) {
      void harness
        .conversation(item.conversation, context)
        .then(async (chat) => {
          if (chat) await chat.waitForIdle(context);
          active.delete(item.id);
          // No ticket came in time: the turn ended without answering.
          const lapsed = tickets.expired(item.id);
          endTurn(ws, item);
          const status = lapsed ? "error" : "idle";
          db.prepare("UPDATE sessions SET status=? WHERE id=?").run(
            status,
            item.id,
          );
          emit(item.id, {
            type: "status",
            status,
            recovered: true,
            ...(lapsed ? { reason: "ticket_required" } : {}),
          });
        })
        .catch(() => {
          active.delete(item.id);
          emit(item.id, { type: "status", status: "error" });
        });
    }
    return harness;
  })();
  opening.set(ws.id, promise);
  promise.catch(() => opening.delete(ws.id));
  return promise;
}
/** The `model` of a body, validated, or undefined when absent. */
function turnModel(value: unknown, ws: Workspace) {
  if (value === undefined) return undefined;
  try {
    return parseTurnModel(value, gatewayOf(ws));
  } catch (error) {
    if (error instanceof TurnModelError) fail(422, error.message);
    throw error;
  }
}
function sessionModel(session: string): TurnModel | undefined {
  return db
    .prepare(
      "SELECT protocol, base_url, model, context_window, max_output FROM session_models WHERE id=?",
    )
    .get(session) as TurnModel | undefined;
}
/** The gateway's proxy must be the gateway this workspace's tools already use. */
const gatewayOf = (ws: Workspace) => new URL(ws.mcpUrl).origin;
/** Registers the session's turn model; its requests ask `tickets` for the credential. */
function choose(ws: Workspace, item: SessionRow, turn: TurnModel) {
  const runtime = turns.get(ws.id);
  if (!runtime) fail(503);
  runtime.models.setProvider(
    turnProvider(item.id, turn, (signal) => tickets.wait(item.id, signal)),
  );
  const chosen = {
    provider: providerId(item.id),
    modelId: turn.model,
    policy: contextPolicy({
      contextWindow: turn.context_window,
      maxOutputTokens: turn.max_output,
    }),
  };
  runtime.chosen.set(String(item.conversation), chosen);
  return chosen;
}
/** A turn ended: its ticket and the provider holding it go. */
function endTurn(ws: Workspace, item: SessionRow) {
  tickets.delete(item.id);
  turns.get(ws.id)?.models.deleteProvider(providerId(item.id));
}
async function conversation(
  ws: Workspace,
  item: SessionRow,
): Promise<Conversation> {
  const chat = await (await open(ws)).conversation(item.conversation, context);
  if (!chat) fail(404);
  return chat;
}
/**
 * A run that ended because the investigation no longer fits the model gets a note in
 * its transcript saying so, instead of only an error status.
 */
async function explain(
  chat: Conversation,
  key: string,
  result: { status: "unanswered"; reason: string; detail?: unknown },
) {
  const detail =
    typeof result.detail === "string"
      ? result.detail
      : JSON.stringify(result.detail ?? "");
  const overflow =
    exceeded.delete(key) ||
    detail.startsWith("Compaction failed") ||
    isContextOverflow({
      stopReason: "error",
      errorMessage: detail,
    } as AssistantMessage);
  if (!overflow) return undefined;
  const text =
    `The session exceeded the model's ${policy.contextWindow}-token context window even ` +
    "after summarizing history and replacing large results with job references. " +
    "Start a new session citing the relevant job IDs, or ask the operator to review contextWindow.";
  try {
    await chat.submit(
      { type: "write", entry: { kind: NOTICE_KIND, data: { text } } },
      context,
    );
  } catch {
    /* the status event still carries the message */
  }
  return text;
}
/** The newest 100 entries as messages and the tool steps between them. */
async function contextView(chat: Conversation) {
  const page = await chat.entries({}, 100, undefined, context);
  return transcript([...page.items].reverse(), redactor);
}
type Listed = {
  id: string;
  title: string;
  status: string;
  created_at: string | null;
  updated_at: string | null;
};
/** Sessions with their times, when recorded: sessions 1.1.0 created have none until they change. */
function sessions(ws: Workspace, id?: string) {
  const rows = db
    .prepare(
      "SELECT s.id, s.title, s.status, t.created_at, t.updated_at FROM sessions s LEFT JOIN session_times t ON t.id = s.id WHERE s.workspace=? AND (? IS NULL OR s.id=?) ORDER BY s.rowid DESC LIMIT 200",
    )
    .all(ws.id, id ?? null, id ?? null) as Listed[];
  return rows.map(({ created_at, updated_at, ...session }) => ({
    ...session,
    ...(created_at ? { created_at } : {}),
    ...(updated_at ? { updated_at } : {}),
    // The gateway's cue to send a new ticket (POST /api/session/{id}/ticket).
    ...(tickets.required(session.id) ? { ticket_required: true } : {}),
  }));
}
function authenticate(req: IncomingMessage): Workspace {
  const name =
    req.headers["x-kubbi-workspace"] ?? req.headers["x-harness-workspace"];
  const ws = config.workspaces.find((w) => w.id === name);
  if (!ws) fail(401);
  const expected = Buffer.from(
    "Basic " +
      Buffer.from(
        "opencode:" + readFileSync(ws.passwordFile, "utf8").trim(),
      ).toString("base64"),
  );
  const actual = Buffer.from(req.headers.authorization ?? "");
  if (expected.length !== actual.length || !timingSafeEqual(expected, actual))
    fail(401);
  return ws;
}
async function handle(req: IncomingMessage, res: ServerResponse) {
  if (!req.url) fail(400);
  const url = new URL(req.url, "http://localhost");
  if (url.pathname === "/healthz") {
    json(res, 200, { status: stopping ? "draining" : "ready" });
    return;
  }
  const ws = authenticate(req);
  if (req.method === "GET" && url.pathname === "/api/info") {
    json(res, 200, {
      data: {
        engine: "pi",
        version: PI_DURABLE_VERSION,
        active: active.size,
        peakActive,
        capacity: config.maxActive,
        agent: knowledge.info(),
      },
    });
    return;
  }
  if (url.pathname === "/api/session" && req.method === "GET") {
    json(res, 200, {
      data: sessions(ws),
    });
    return;
  }
  if (url.pathname === "/api/session" && req.method === "POST") {
    if (stopping) fail(503);
    const harness = await open(ws);
    const chat = await harness.createConversation(
      {
        ownership: { kind: "ownerless" },
        agent: {
          model: { provider: provider, modelId },
          thinkingLevel: "off",
        },
      },
      context,
    );
    const id = "ses_" + randomUUID().replaceAll("-", "");
    db.prepare("INSERT INTO sessions VALUES(?,?,?,?,'idle',NULL)").run(
      id,
      ws.id,
      chat.id,
      "New session",
    );
    json(res, 200, { data: sessions(ws, id)[0] });
    return;
  }
  if (url.pathname === "/api/event" && req.method === "GET") {
    const item = row(url.searchParams.get("session") ?? "", ws);
    // The same 100 entries as /context, so a reconnecting client keeps its transcript.
    const watch = await (await conversation(ws, item)).watch(context, {
      min: 100,
    });
    const notices = new NoticeStream(watch.value, redactor);
    const shown = transcript(
      watch.value.entries,
      redactor,
      watch.value.docs["pi.live"] as LiveState | undefined,
    );
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-store",
      "X-Accel-Buffering": "no",
    });
    const send = (notice: Notice) => {
      if (res.destroyed) return;
      if (res.writableLength > 256_000) {
        res.destroy();
        return;
      }
      res.write("event: update\ndata: " + JSON.stringify(notice) + "\n\n");
    };
    send({
      type: "snapshot",
      messages: shown.messages,
      steps: shown.steps,
      status: row(item.id, ws).status,
      partial: notices.partial,
      ...(tickets.required(item.id) ? { ticket_required: true } : {}),
    });
    const listeners = subscribers.get(item.id) ?? new Set();
    listeners.add(send);
    subscribers.set(item.id, listeners);
    watch.start(async (call) => {
      if (call.kind === "value") for (const n of notices.next(call.value)) send(n);
    });
    // The watch ends with the Harness (shutdown or a storage failure): let the client reconnect.
    void watch.closed.then(() => res.end());
    const heartbeat = setInterval(() => {
      if (!res.destroyed) res.write(": heartbeat\n\n");
    }, 10000);
    res.on("close", () => {
      clearInterval(heartbeat);
      listeners.delete(send);
      if (!listeners.size) subscribers.delete(item.id);
      void watch.stop();
    });
    return;
  }
  const match =
    /^\/api\/session\/([A-Za-z0-9_-]{1,160})(?:\/(context|prompt|interrupt|ticket))?$/.exec(
      url.pathname,
    );
  if (!match?.[1]) fail(404);
  const item = row(match[1], ws);
  const chat = await conversation(ws, item);
  if (req.method === "GET") {
    json(res, 200, {
      data: { ...sessions(ws, item.id)[0], ...(await contextView(chat)) },
    });
    return;
  }
  if (req.method === "POST" && match[2] === "interrupt") {
    await chat.abort(context);
    json(res, 200, { data: { status: "interrupted" } });
    return;
  }
  // The gateway renews the ticket of a session's model, as when a turn resumed after
  // a restart asks for one (ticket_required). Only the same model may be renewed.
  if (req.method === "POST" && match[2] === "ticket") {
    const renewed = turnModel((await body(req)).model, ws);
    const current = sessionModel(item.id);
    if (
      !renewed ||
      !current ||
      (["protocol", "base_url", "model"] as const).some(
        (k) => current[k] !== renewed.turn[k],
      )
    )
      fail(409, "model_mismatch");
    tickets.set(item.id, renewed.ticket);
    json(res, 200, { data: { accepted: true } });
    return;
  }
  if (req.method !== "POST" || match[2] !== "prompt") fail(403);
  if (stopping) fail(503);
  const input = await body(req);
  const content = input.text;
  if (typeof content !== "string" || !content.trim() || content.length > 8000)
    fail(422);
  const requestId = typeof input.id === "string" ? input.id : randomUUID();
  if (!/^[a-zA-Z0-9_-]{1,128}$/.test(requestId)) fail(422);
  // The gateway's choice of model for this turn; absent, the pool's model (older clients).
  const turn = turnModel(input.model, ws);
  const fingerprint = createHash("sha256").update(content).digest("hex");
  const prior = db
    .prepare(
      "SELECT session,fingerprint,accepted FROM requests WHERE workspace=? AND id=?",
    )
    .get(ws.id, requestId);
  if (prior) {
    if (prior.session !== item.id || prior.fingerprint !== fingerprint)
      fail(409);
    if (prior.accepted) {
      json(res, 200, {
        data: { id: item.id, accepted: true, deduplicated: true },
      });
      return;
    }
  }
  const inWorkspace = db
    .prepare(
      "SELECT COUNT(*) AS n FROM sessions WHERE workspace=? AND status='running'",
    )
    .get(ws.id);
  if (!inWorkspace) fail(500);
  if (active.has(item.id)) fail(409);
  if (
    active.size >= config.maxActive ||
    Number(inWorkspace.n) >= config.maxPerWorkspace
  )
    fail(429);
  active.add(item.id);
  peakActive = Math.max(peakActive, active.size);
  if (!prior)
    db.prepare("INSERT INTO requests VALUES(?,?,?,?,0)").run(
      ws.id,
      item.id,
      requestId,
      fingerprint,
    );
  db.prepare(
    "UPDATE sessions SET title=?,status='running',request_id=? WHERE id=?",
  ).run(content.slice(0, 80), requestId, item.id);
  emit(item.id, { type: "status", status: "running" });
  exceeded.delete(`${ws.id}:${item.conversation}`);
  try {
    if (turn) {
      db.prepare(
        "INSERT OR REPLACE INTO session_models VALUES(?,?,?,?,?,?)",
      ).run(
        item.id,
        turn.turn.protocol,
        turn.turn.base_url,
        turn.turn.model,
        turn.turn.context_window,
        turn.turn.max_output,
      );
      const chosen = choose(ws, item, turn.turn);
      tickets.set(item.id, turn.ticket);
      await chat.configure(
        {
          model: { provider: chosen.provider, modelId: chosen.modelId },
          compaction: compactionSettings(chosen.policy),
        },
        context,
      );
    } else if (sessionModel(item.id)) {
      db.prepare("DELETE FROM session_models WHERE id=?").run(item.id);
      turns.get(ws.id)?.chosen.delete(String(item.conversation));
      endTurn(ws, item);
      await chat.configure(
        { model: { provider, modelId }, compaction: null },
        context,
      );
    }
    const submission = await chat.submit(
      { type: "input", content, requestId },
      context,
    );
    db.prepare("UPDATE requests SET accepted=1 WHERE workspace=? AND id=?").run(
      ws.id,
      requestId,
    );
    void submission
      .wait(context)
      .then(async (result) => {
        const status = result.status === "done" ? "idle" : "error";
        const lapsed = tickets.expired(item.id);
        endTurn(ws, item);
        const explained =
          result.status === "done" || lapsed
            ? undefined
            : await explain(chat, `${ws.id}:${item.conversation}`, result);
        const history = (await contextView(chat)).messages;
        const last = history.findLast((m) => m.role === "assistant" && m.text);
        // A slow event consumer may have received a replacement snapshot. Always
        // deliver the committed final text before announcing terminal status.
        if (last) emit(item.id, { type: "text_replace", text: last.text });
        db.prepare("UPDATE sessions SET status=? WHERE id=?").run(
          status,
          item.id,
        );
        active.delete(item.id);
        emit(item.id, {
          type: "status",
          status,
          ...(lapsed ? { reason: "ticket_required" } : {}),
          ...(explained
            ? { reason: "context_exceeded", message: explained }
            : {}),
        });
      })
      .catch(() => {
        active.delete(item.id);
        endTurn(ws, item);
        db.prepare("UPDATE sessions SET status='error' WHERE id=?").run(
          item.id,
        );
        emit(item.id, { type: "status", status: "error" });
      });
    json(res, 200, { data: { id: item.id, accepted: true } });
  } catch {
    active.delete(item.id);
    endTurn(ws, item);
    db.prepare("UPDATE sessions SET status='error' WHERE id=?").run(item.id);
    fail(502);
  }
}
const server = createServer((req, res) => {
  void handle(req, res).catch((error) => {
    console.error(
      "request_failed",
      error?.name,
      String(error?.stack ?? "")
        .split("\n")
        .slice(1, 3)
        .join(" "),
    );
    if (!res.headersSent)
      json(res, typeof error?.status === "number" ? error.status : 502, {
        // Only the service's own refusals name a reason; other errors stay generic.
        error:
          error?.message === "request_rejected" && typeof error.code === "string"
            ? error.code
            : "operation_unavailable",
      });
    else res.destroy();
  });
});
server.requestTimeout = 30_000;
server.headersTimeout = 10_000;
async function recover() {
  if (stopping) return;
  const pending = db
    .prepare("SELECT DISTINCT workspace FROM sessions WHERE status='running'")
    .all();
  for (const item of pending) {
    const ws = config.workspaces.find((w) => w.id === item.workspace);
    if (ws && !opening.has(ws.id)) {
      try {
        await open(ws);
      } catch {
        /* retry after dependencies become ready */
      }
    }
  }
}
// Copies each storage an older Pi Durable wrote before recovery or a request opens it
// (see storage.ts), with the session index of the same moment, so a rollback restores
// a consistent pair.
const upgrading = versions.upgradingFrom(
  config.workspaces.map((ws) => [ws.id, storageFile(ws)]),
);
if (upgrading) {
  const copy = await preserve(join(config.stateDir, "sessions.sqlite"), upgrading);
  console.log("storage_preserved sessions", copy);
}
for (const ws of config.workspaces) {
  const copy = await versions.prepare(ws.id, storageFile(ws));
  if (copy) console.log("storage_preserved", ws.id, copy);
}
const recoveryTimer = setInterval(() => {
  void recover();
}, 5000);
recoveryTimer.unref();
server.listen(config.port, config.host, () => {
  console.log("Pi service ready");
  void recover();
});
async function shutdown() {
  if (stopping) return;
  stopping = true;
  clearInterval(recoveryTimer);
  const deadline = setTimeout(() => process.exit(0), 25_000);
  deadline.unref();
  server.close();
  for (const promise of opening.values()) {
    try {
      await (await promise).close(context);
    } catch {
      /* checkpoint remains recoverable */
    }
  }
  db.close();
  process.exit(0);
}
process.on("SIGTERM", () => {
  void shutdown();
});
process.on("SIGINT", () => {
  void shutdown();
});
