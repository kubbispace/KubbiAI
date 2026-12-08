// Synthetic model, MCP gateway and launcher shared by the service tests and the
// legacy storage fixture generator. Nothing here imports Pi, so it also drives an
// older build of the service (see legacy-fixture.ts).
import { createServer, type Server } from "node:http";
import { writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { spawn, type ChildProcess } from "node:child_process";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";

export const ANSWER = "Synthetic completed evidence";
export const JOB_ID = "11111111-1111-4111-8111-111111111111";
export const SUMMARY = "## User goal\n- Inspect the firewall NAT rules.";

/** The job of page `n` of a long investigation. */
export const pageJob = (n: number) =>
  `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
/** A query result of about `chars` characters for page `n`, its job id first. */
export const pageResult = (n: number, chars: number) =>
  JSON.stringify({
    id: pageJob(n),
    status: "succeeded",
    result: { records: [{ data: "r".repeat(chars) }] },
  });

export type Notice = {
  type: string;
  text?: string;
  tool?: string;
  name?: string;
  status?: string;
  messages?: { role: string; text: string }[];
  partial?: string;
  [field: string]: unknown;
};

export type Synthetic = {
  readonly url: string;
  /** Distinct query operations executed: a replayed operation_id is not counted twice. */
  toolCalls: number;
  contextCalls: number;
  contextAllowed: boolean;
  /** operation_id of every query call, in arrival order, replays included. */
  readonly operations: string[];
  /** Workspaces whose query calls wait until release(): lets a test kill the service mid-tool. */
  readonly held: Set<string>;
  /** Workspaces whose tool calls the gateway refuses (HTTP 401), as for a revoked session. */
  readonly refused: Set<string>;
  /** Query result text per workspace, in place of the default job. */
  readonly results: Map<string, string>;
  /** A model window, in tokens as Pi estimates them: larger requests get a context overflow. */
  window?: number;
  /** Long investigation: query pages 1..rounds (each `pageChars` long), then answer. */
  rounds: number;
  pageChars: number;
  /** Pages asked in one answer (parallel calls). */
  parallel: number;
  /** For "huge python": calls in one answer, each with about 19k characters of code. */
  hugeCalls: number;
  /** Summarization requests received (their user message), and overflow refusals. */
  readonly summaries: string[];
  overflows: number;
  /** Summarization requests fail (HTTP 400), as when the summarizer is unavailable. */
  summaryFails: boolean;
  /** Tickets the model proxy accepts (paths /proxy/* and /anthropic/*); empty: any. */
  readonly tickets: Set<string>;
  /** Window per model name, over `window`. */
  readonly windows: Map<string, number>;
  /** Every model request: path, credential presented and model asked. */
  readonly requests: {
    path: string;
    credential: string;
    model: string;
    summary: boolean;
  }[];
  release(): void;
  close(): Promise<void>;
};

export async function startSynthetic(): Promise<Synthetic> {
  let releaseHeld: () => void = () => {};
  let heldUntil = new Promise<void>((r) => {
    releaseHeld = r;
  });
  const executions = new Set<string>();
  const state: Omit<Synthetic, "url" | "close"> = {
    toolCalls: 0,
    contextCalls: 0,
    contextAllowed: true,
    operations: [],
    held: new Set(),
    refused: new Set(),
    results: new Map(),
    rounds: 1,
    pageChars: 0,
    parallel: 1,
    hugeCalls: 0,
    summaries: [],
    overflows: 0,
    summaryFails: false,
    tickets: new Set(),
    windows: new Map(),
    requests: [],
    release() {
      releaseHeld();
      heldUntil = new Promise<void>((r) => {
        releaseHeld = r;
      });
    },
  };
  const server: Server = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString() || "{}");
    if (req.url?.startsWith("/mcp/")) {
      const workspace = req.url.slice("/mcp/".length);
      if (req.headers.authorization !== "Bearer " + workspace.repeat(40)) {
        res.writeHead(401).end();
        return;
      }
      if (body.method === "tools/call" && state.refused.has(workspace)) {
        res.writeHead(401).end();
        return;
      }
      let result: unknown;
      if (body.method === "tools/list")
        result = {
          tools: [
            {
              name: "query",
              inputSchema: { properties: { tool: { enum: ["elk.logs"] } } },
            },
            { name: "python", inputSchema: {} },
          ],
        };
      else if (body.params.name === "python")
        result = {
          content: [
            {
              type: "text",
              text: JSON.stringify({
                exit_code: 0,
                timed_out: false,
                output: `stdout of ${workspace}'s sandbox\n`,
                truncated: false,
              }),
            },
          ],
        };
      else if (body.params.name === "context") {
        state.contextCalls++;
        result = state.contextAllowed
          ? {
              content: [
                { type: "text", text: '{"asset":{"id":"a"},"tools":[]}' },
              ],
            }
          : {
              isError: true,
              content: [{ type: "text", text: "Synthetic access denied" }],
            };
      } else {
        const operation = body.params._meta?.operation_id;
        if (
          typeof operation !== "string" ||
          !/^[a-f0-9]{64}$/.test(operation)
        ) {
          res.writeHead(400).end();
          return;
        }
        state.operations.push(operation);
        if (state.held.has(workspace)) await heldUntil;
        if (!executions.has(operation)) {
          state.toolCalls++;
          executions.add(operation);
        }
        result = {
          content: [
            {
              type: "text",
              text:
                state.results.get(workspace) ??
                (state.pageChars
                  ? pageResult(
                      Number(body.params.arguments?.parameters?.page ?? 1),
                      state.pageChars,
                    )
                  : undefined) ??
                JSON.stringify({
                  id: JOB_ID,
                  status: "succeeded",
                  result: { records: [] },
                }),
            },
          ],
        };
      }
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify({ jsonrpc: "2.0", id: body.id, result }));
      return;
    }
    const path = req.url ?? "";
    const credential = String(
      req.headers["x-api-key"] ??
        String(req.headers.authorization ?? "").replace(/^Bearer /, ""),
    );
    const summarizing = /summariz/i.test(
      JSON.stringify([body.system ?? "", body.messages?.[0] ?? ""]),
    );
    state.requests.push({
      path,
      credential,
      model: String(body.model),
      summary: summarizing,
    });
    // The gateway's model proxy takes only the tickets it issued.
    if (
      (path.startsWith("/proxy/") || path.startsWith("/anthropic/")) &&
      state.tickets.size &&
      !state.tickets.has(credential)
    ) {
      res.writeHead(401, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: { message: "ticket not accepted" } }));
      return;
    }
    const window = state.windows.get(String(body.model)) ?? state.window;
    if (
      window !== undefined &&
      JSON.stringify([body.system ?? "", body.messages, body.tools ?? []])
        .length /
        3.5 >
        window
    ) {
      state.overflows++;
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          type: "error",
          error: {
            message: "Your input exceeds the context window of this model",
            type: "invalid_request_error",
            code: "context_length_exceeded",
          },
        }),
      );
      return;
    }
    if (path.startsWith("/anthropic/")) {
      await anthropic(state, body, res, summarizing);
      return;
    }
    const text = JSON.stringify(body.messages);
    const chunk = (value: unknown, reason: string | null) =>
      "data: " +
      JSON.stringify({
        id: "synthetic",
        object: "chat.completion.chunk",
        model: "demo",
        created: 1,
        choices: [{ index: 0, delta: value, finish_reason: reason }],
      }) +
      "\n\n";
    const system = body.messages[0];
    if (
      (system?.role === "system" || system?.role === "developer") &&
      /summariz/i.test(JSON.stringify(system.content))
    ) {
      state.summaries.push(JSON.stringify(body.messages.slice(1)));
      if (state.summaryFails) {
        res.writeHead(400, { "Content-Type": "application/json" });
        res.end(
          JSON.stringify({
            error: { message: "synthetic summarizer refused" },
          }),
        );
        return;
      }
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      res.write(chunk({ role: "assistant" }, null));
      res.write(chunk({ content: SUMMARY }, null));
      res.write(chunk({}, "stop"));
      res.end("data: [DONE]\n\n");
      return;
    }
    const hasTool = body.messages.some(
      (m: { role: string }) => m.role === "tool",
    );
    const userSaid = (word: string) =>
      body.messages.some(
        (m: { role: string; content: unknown }) =>
          m.role === "user" && String(m.content).includes(word),
      );
    const knowledgeRequest = userSaid("knowledge");
    const repeat = userSaid("Repeat knowledge");
    if (knowledgeRequest) {
      if (
        !text.includes("skill/kubbi-operational-context") ||
        !body.tools.some(
          (t: { function: { name: string } }) =>
            t.function.name === "knowledge_read",
        ) ||
        (hasTool && state.contextAllowed && !text.includes("tool-executor")) ||
        (hasTool && !state.contextAllowed && text.includes("tool-executor"))
      ) {
        res.writeHead(400).end();
        return;
      }
    }
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    await delay(state.rounds > 1 || state.hugeCalls ? 20 : 350);
    // A long investigation asks for the next page until it has `rounds` of them.
    const last = body.messages.at(-1) as { role: string; content: unknown };
    const page =
      last?.role === "tool"
        ? Number(/8000-(\d{12})/.exec(JSON.stringify(last.content))?.[1] ?? 0)
        : 0;
    const finish = state.rounds > 1 ? page >= state.rounds : hasTool && !repeat;
    const answer = knowledgeRequest
      ? state.contextAllowed
        ? "Documented knowledge received"
        : "Knowledge denied"
      : ANSWER;
    const huge = userSaid("huge python") && state.hugeCalls;
    const call = {
      tool_calls: huge
        ? Array.from({ length: state.hugeCalls }, (_, i) => ({
            index: i,
            id: `call_huge_${i}`,
            type: "function",
            function: {
              name: "python",
              arguments: JSON.stringify({ code: "#" + "x".repeat(19_000) }),
            },
          }))
        : [
            {
              index: 0,
              id: "call_test",
              type: "function",
              function: knowledgeRequest
                ? {
                    name: "knowledge_read",
                    arguments: '{"id":"kubbi/tool-gateway"}',
                  }
                : userSaid("python")
                  ? { name: "python", arguments: '{"code":"print(1)"}' }
                  : { name: "query", arguments: '{"tool":"elk.logs"}' },
            },
          ],
    };
    if (state.rounds > 1 && !huge && !knowledgeRequest)
      call.tool_calls = Array.from({ length: state.parallel }, (_, i) => ({
        index: i,
        id: `call_page_${page + 1 + i}`,
        type: "function",
        function: {
          name: "query",
          arguments: JSON.stringify({
            tool: "elk.logs",
            parameters: { page: page + 1 + i },
          }),
        },
      }));
    res.write(chunk({ role: "assistant" }, null));
    if (finish) {
      // Stream word by word so the answer spans several progress commits.
      const words = answer.split(/(?<= )/);
      for (const [i, word] of words.entries()) {
        if (i) await delay(250);
        res.write(chunk({ content: word }, null));
      }
    } else res.write(chunk(call, null));
    res.write(chunk({}, finish ? "stop" : "tool_calls"));
    res.end("data: [DONE]\n\n");
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const port = (server.address() as { port: number }).port;
  return Object.assign(state, {
    url: `http://127.0.0.1:${port}`,
    async close() {
      releaseHeld();
      server.closeAllConnections();
      await new Promise<void>((r) => server.close(() => r()));
    },
  });
}

/** The Anthropic Messages API, streamed: a query call first, the answer after a result. */
async function anthropic(
  state: Synthetic | Omit<Synthetic, "url" | "close">,
  body: {
    messages: { role: string; content: unknown }[];
    system?: unknown;
  },
  res: import("node:http").ServerResponse,
  summarizing: boolean,
) {
  const event = (type: string, data: object) =>
    `event: ${type}\ndata: ${JSON.stringify({ type, ...data })}\n\n`;
  res.writeHead(200, { "Content-Type": "text/event-stream" });
  res.write(
    event("message_start", {
      message: {
        id: "msg_synthetic",
        type: "message",
        role: "assistant",
        model: "synthetic",
        content: [],
        stop_reason: null,
        stop_sequence: null,
        usage: { input_tokens: 1, output_tokens: 0 },
      },
    }),
  );
  if (summarizing) state.summaries.push(JSON.stringify(body.messages));
  const answered =
    summarizing ||
    JSON.stringify(body.messages).includes('"type":"tool_result"');
  if (answered) {
    res.write(
      event("content_block_start", {
        index: 0,
        content_block: { type: "text", text: "" },
      }),
    );
    res.write(
      event("content_block_delta", {
        index: 0,
        delta: { type: "text_delta", text: summarizing ? SUMMARY : ANSWER },
      }),
    );
  } else {
    res.write(
      event("content_block_start", {
        index: 0,
        content_block: {
          type: "tool_use",
          id: "toolu_synthetic",
          name: "query",
          input: {},
        },
      }),
    );
    res.write(
      event("content_block_delta", {
        index: 0,
        delta: {
          type: "input_json_delta",
          partial_json: '{"tool":"elk.logs"}',
        },
      }),
    );
  }
  res.write(event("content_block_stop", { index: 0 }));
  res.write(
    event("message_delta", {
      delta: {
        stop_reason: answered ? "end_turn" : "tool_use",
        stop_sequence: null,
      },
      usage: { output_tokens: 5 },
    }),
  );
  res.end(event("message_stop", {}));
}

export async function freePort(): Promise<number> {
  const reserve = createServer();
  reserve.listen(0, "127.0.0.1");
  await once(reserve, "listening");
  const port = (reserve.address() as { port: number }).port;
  await new Promise<void>((r) => reserve.close(() => r()));
  return port;
}

export type Service = {
  readonly port: number;
  readonly config: string;
  /** What the launched services wrote to stdout and stderr. */
  readonly output: string[];
  launch(): ChildProcess;
  ready(): Promise<void>;
  stop(child: ChildProcess): Promise<void>;
  kill(child: ChildProcess): Promise<void>;
  api(
    ws: string,
    path: string,
    body?: unknown,
  ): Promise<{ status: number; body: { data: Record<string, unknown> } }>;
  /** Waits until the session leaves "running" and returns its context. */
  settle(
    ws: string,
    session: string,
    attempts?: number,
  ): Promise<{ status: number; body: { data: Record<string, unknown> } }>;
  watch(
    ws: string,
    session: string,
  ): Promise<{ events: Notice[]; stop(): Promise<void> }>;
};

/**
 * Writes a runtime configuration for `workspaces` under `root` and returns the
 * helpers that start the service through the Python launcher, as production does.
 */
export async function prepareService(
  root: string,
  synthetic: Synthetic,
  options: {
    workspaces: string[];
    maxActive?: number;
    maxPerWorkspace?: number;
    entry?: string;
    /** Extra runtime configuration, such as the model's context window. */
    config?: Record<string, unknown>;
  },
): Promise<Service> {
  const port = await freePort();
  await writeFile(join(root, "model-key"), "synthetic");
  for (const id of options.workspaces) {
    await writeFile(join(root, id + "-password"), id.repeat(40));
    await writeFile(join(root, id + "-mcp"), id.repeat(40));
  }
  const config = join(root, "config.json");
  await writeFile(
    config,
    JSON.stringify({
      host: "127.0.0.1",
      port,
      stateDir: join(root, "state"),
      modelUrl: `${synthetic.url}/v1`,
      model: "kubbiai/demo",
      modelKeyFile: join(root, "model-key"),
      maxActive: options.maxActive ?? 1,
      maxPerWorkspace: options.maxPerWorkspace ?? 1,
      ...options.config,
      workspaces: options.workspaces.map((id) => ({
        id,
        assetId: id,
        passwordFile: join(root, id + "-password"),
        mcpKeyFile: join(root, id + "-mcp"),
        mcpUrl: `${synthetic.url}/mcp/${id}`,
      })),
    }),
  );
  // Compiled tests run from agent-service/dist/test(/support); the repo root holds the venv.
  const service = resolve(import.meta.dirname, "../../..");
  const repo = resolve(service, "..");
  // KUBBI_PI_TEST_ENTRY runs the same tests against another build, such as the previous release's.
  const entry =
    options.entry ??
    process.env.KUBBI_PI_TEST_ENTRY ??
    join(service, "dist/server.js");
  const headers = (ws: string) => ({
    "Content-Type": "application/json",
    "X-Kubbi-Workspace": ws,
    Authorization:
      "Basic " + Buffer.from("opencode:" + ws.repeat(40)).toString("base64"),
  });
  const api: Service["api"] = async (ws, path, body) => {
    const r = await fetch(`http://127.0.0.1:${port}` + path, {
      method: body === undefined ? "GET" : "POST",
      headers: headers(ws),
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    return { status: r.status, body: await r.json() };
  };
  const output: string[] = [];
  return {
    port,
    config,
    output,
    launch() {
      const child = spawn(
        join(repo, ".venv/bin/python"),
        ["-m", "kubbiai.cli", "pi-runtime"],
        {
          cwd: repo,
          env: {
            PATH: process.env.PATH,
            LANG: "C.UTF-8",
            KUBBI_MODE: "demo",
            KUBBI_PI_ENABLED: "true",
            KUBBI_PI_CONFIG: config,
            KUBBI_PI_ENTRY: entry,
          },
          stdio: ["ignore", "pipe", "pipe"],
        },
      );
      // Everything the service writes, to check what reaches its logs.
      for (const stream of [child.stdout, child.stderr])
        stream?.on("data", (chunk: Buffer) => {
          output.push(chunk.toString());
          if (process.env.KUBBI_TEST_STDERR) process.stderr.write(chunk);
        });
      return child;
    },
    async ready() {
      for (let i = 0; i < 200; i++) {
        try {
          if ((await fetch(`http://127.0.0.1:${port}/healthz`)).ok) return;
        } catch {}
        await delay(50);
      }
      throw Error("service did not start");
    },
    async stop(child) {
      if (child.exitCode === null && child.signalCode === null) {
        const exited = once(child, "exit");
        child.kill("SIGTERM");
        await exited;
      }
    },
    async kill(child) {
      const exited = once(child, "exit");
      child.kill("SIGKILL");
      await exited;
    },
    api,
    async settle(ws, session, attempts = 300) {
      for (let i = 0; i < attempts; i++) {
        const result = await api(ws, `/api/session/${session}/context`);
        if (result.body.data.status !== "running") return result;
        await delay(50);
      }
      throw new Error("session did not settle");
    },
    async watch(ws, session) {
      const events: Notice[] = [];
      const abort = new AbortController();
      // Resolves once the stream is attached, so the caller's next prompt is seen whole.
      const stream = await fetch(
        `http://127.0.0.1:${port}/api/event?session=${session}`,
        { headers: headers(ws), signal: abort.signal },
      );
      if (stream.status !== 200)
        throw new Error("event stream " + stream.status);
      const reading = (async () => {
        try {
          const decoder = new TextDecoder();
          let buffer = "";
          for await (const chunk of stream.body as AsyncIterable<Uint8Array>) {
            buffer += decoder.decode(chunk, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop() ?? "";
            for (const line of lines)
              if (line.startsWith("data: "))
                events.push(JSON.parse(line.slice(6)));
          }
        } catch {}
      })();
      return {
        events,
        async stop() {
          abort.abort();
          await reading;
        },
      };
    },
  };
}

/** Replays the CLI (cli/pi.go): the streamed answer is printed once, whole. */
export function printed(events: Notice[]): string {
  let shown = "";
  let output = "";
  for (const e of events) {
    const text = e.text ?? "";
    if (e.type === "text_delta") {
      output += text;
      shown += text;
    }
    if (e.type === "text_replace") {
      if (text.startsWith(shown)) output += text.slice(shown.length);
      else if (text) output += "\n" + text;
      shown = text;
    }
    if (e.type === "tool_start") shown = "";
    // The CLI attaches after prompting; a running snapshot carries what already streamed.
    if (e.type === "snapshot" && e.status === "running" && e.partial) {
      output += e.partial;
      shown = e.partial;
    }
  }
  return output;
}
