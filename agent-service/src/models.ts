// The model of each turn, chosen by the gateway (ADR 0006): it reaches the provider
// through the gateway's proxy with a short ticket. The ticket lives only in memory:
// never in the durable storage, the session index or a log line.
import { createProvider, type Model, type Api } from "@earendil-works/pi-ai";
import { anthropicMessagesApi } from "@earendil-works/pi-ai/api/anthropic-messages.lazy";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import { type ContextPolicy, contextPolicy } from "./context.js";

/** What the gateway says about a turn's model; everything here may be stored. */
export type TurnModel = {
  protocol: "openai" | "anthropic";
  base_url: string;
  model: string;
  context_window: number;
  max_output: number;
};

const FIELDS = [
  "protocol",
  "base_url",
  "model",
  "ticket",
  "context_window",
  "max_output",
];

export class TurnModelError extends Error {
  readonly status = 422;
}

/**
 * The `model` of a /prompt (or /ticket) body, or a `TurnModelError`. The proxy must be
 * on the gateway that serves this workspace's tools (`gateway`, an origin): the runtime
 * sends conversation data nowhere else. Its window must leave room to work
 * (`contextPolicy`), or every turn would summarize.
 */
export function parseTurnModel(value: unknown, gateway: string) {
  const reject = (reason: string): never => {
    throw new TurnModelError(reason);
  };
  if (!value || typeof value !== "object" || Array.isArray(value))
    reject("model_invalid");
  const input = value as Record<string, unknown>;
  if (Object.keys(input).some((k) => !FIELDS.includes(k)))
    reject("model_invalid");
  const { protocol, base_url, model, ticket, context_window, max_output } =
    input;
  if (protocol !== "openai" && protocol !== "anthropic")
    reject("model_protocol_invalid");
  let url: URL | undefined;
  try {
    url = new URL(String(base_url));
  } catch {
    reject("model_base_url_invalid");
  }
  if (
    !url ||
    url.origin !== gateway ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  )
    reject("model_base_url_invalid");
  if (typeof model !== "string" || !/^[\w.:/@+-]{1,200}$/.test(model))
    reject("model_name_invalid");
  if (typeof ticket !== "string" || !/^[\x21-\x7e]{16,4096}$/.test(ticket))
    reject("model_ticket_invalid");
  const window = Number(context_window);
  const output = Number(max_output);
  let policy: ContextPolicy | undefined;
  try {
    policy = contextPolicy({ contextWindow: window, maxOutputTokens: output });
  } catch {
    reject("model_context_invalid");
  }
  return {
    turn: {
      protocol,
      base_url: String(base_url).replace(/\/+$/, ""),
      model,
      context_window: window,
      max_output: output,
    } as TurnModel,
    ticket: ticket as string,
    policy: policy as ContextPolicy,
  };
}

/** One provider per session, so each turn's requests carry that session's ticket. */
export const providerId = (session: string) => "turn-" + session;

/**
 * The provider of a session's turn model: the gateway's proxy as base URL and the
 * ticket as credential, sent by pi-ai as `Authorization: Bearer` (OpenAI protocol) or
 * `x-api-key` (Anthropic Messages). `ticket` is asked at each request.
 */
export function turnProvider(
  session: string,
  turn: TurnModel,
  ticket: (signal: AbortSignal) => Promise<string>,
) {
  const id = providerId(session);
  const model: Model<Api> = {
    id: turn.model,
    name: turn.model,
    provider: id,
    api:
      turn.protocol === "openai" ? "openai-completions" : "anthropic-messages",
    baseUrl: turn.base_url,
    reasoning: false,
    input: ["text"],
    contextWindow: turn.context_window,
    maxTokens: turn.max_output,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  };
  return createProvider({
    id,
    name: id,
    baseUrl: turn.base_url,
    models: [model],
    api:
      turn.protocol === "openai"
        ? openAICompletionsApi()
        : anthropicMessagesApi(),
    auth: {
      apiKey: {
        name: "gateway ticket",
        resolve: async ({ signal }) => ({
          auth: { apiKey: await ticket(signal) },
        }),
      },
    },
  });
}

/**
 * Tickets of running turns, by session. A turn resumed after a restart has none: its
 * request waits for the gateway to send a new one (POST /api/session/{id}/ticket)
 * instead of using one that expired, and gives up after `timeoutMs`.
 */
export class Tickets {
  private readonly held = new Map<string, string>();
  private readonly waiting = new Map<string, Set<(ticket: string) => void>>();
  private readonly needed = new Set<string>();
  private readonly lapsed = new Set<string>();

  constructor(
    private readonly options: {
      timeoutMs: number;
      /** A session now needs a ticket: tell whoever watches it. */
      required: (session: string) => void;
    },
  ) {}

  set(session: string, ticket: string) {
    this.held.set(session, ticket);
    this.needed.delete(session);
    this.lapsed.delete(session);
    for (const resolve of this.waiting.get(session) ?? []) resolve(ticket);
    this.waiting.delete(session);
  }

  /** Forgets the session's ticket when its run ends. */
  delete(session: string) {
    this.held.delete(session);
    this.needed.delete(session);
  }

  /** The session's turn will need a new ticket (after a restart). */
  require(session: string) {
    this.held.delete(session);
    if (!this.needed.has(session)) {
      this.needed.add(session);
      this.options.required(session);
    }
  }

  required(session: string) {
    return this.needed.has(session);
  }

  /** Whether waiting for a ticket ended the session's last turn. */
  expired(session: string) {
    return this.lapsed.delete(session);
  }

  wait(session: string, signal: AbortSignal): Promise<string> {
    const ticket = this.held.get(session);
    if (ticket) return Promise.resolve(ticket);
    this.require(session);
    return new Promise((resolve, reject) => {
      const waiters = this.waiting.get(session) ?? new Set();
      const done = (value: string) => {
        clearTimeout(timer);
        signal.removeEventListener("abort", aborted);
        resolve(value);
      };
      const aborted = () => {
        clearTimeout(timer);
        waiters.delete(done);
        reject(signal.reason);
      };
      const timer = setTimeout(() => {
        waiters.delete(done);
        signal.removeEventListener("abort", aborted);
        this.lapsed.add(session);
        reject(new Error("ticket_required"));
      }, this.options.timeoutMs);
      timer.unref();
      signal.addEventListener("abort", aborted, { once: true });
      waiters.add(done);
      this.waiting.set(session, waiters);
    });
  }
}
