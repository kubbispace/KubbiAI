import { errorFrom } from "../lib/errors";

export const API_BASE = "/kubbi/platform/api";
export const LOGIN_URL = "/kubbi/login";
export const SIGNED_OUT_URL = "/kubbi/saiu";

/**
 * Ends the gateway session. A same-origin fetch: the gateway's Origin check is the CSRF guard (a
 * `<form>` inside the account menu was unmounted by the menu before it could submit). Then the
 * "Você saiu" page, not the SSO, which would sign the person in again while its session lives.
 * Returns false when the gateway did not sign out (the session is still there).
 */
export async function signOut(): Promise<boolean> {
  let done = false;
  try {
    const response = await fetch("/kubbi/logout", { method: "POST", credentials: "same-origin", headers: { Accept: "application/json" } });
    // 401: the session had already ended — the person is out either way.
    done = response.ok || response.status === 401;
  } catch {
    done = false;
  }
  if (done) window.location.replace(SIGNED_OUT_URL);
  return done;
}
const APP_PATH = /^\/kubbi\/app(\/[A-Za-z0-9_-]+)*\/?$/;

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
type Query = Record<string, string | number | boolean | null | undefined>;

interface RequestOptions {
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
  /** Extra headers, e.g. If-Match for optimistic concurrency. */
  headers?: Record<string, string>;
}

let redirecting = false;

function buildUrl(path: string, query?: Query, base = API_BASE): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  const qs = params.toString();
  return `${base}${path}${qs ? `?${qs}` : ""}`;
}

async function readBody(response: Response): Promise<unknown> {
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export async function request<T>(method: Method, path: string, options: RequestOptions & { base?: string } = {}): Promise<T> {
  const init: RequestInit = {
    method,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...options.headers },
    signal: options.signal,
  };
  if (options.body instanceof FormData) {
    // Multipart: the browser sets the boundary in Content-Type.
    init.body = options.body;
  } else if (options.body !== undefined) {
    init.headers = { ...init.headers, "Content-Type": "application/json" };
    init.body = JSON.stringify(options.body);
  }
  const response = await fetch(buildUrl(path, options.query, options.base), init);
  const body = await readBody(response);
  if (response.status === 401) {
    // The gateway session is gone: go through SSO again and come back to this screen.
    // The gateway only honours `next` for SPA paths, so anything else returns to the start.
    if (!redirecting) {
      redirecting = true;
      const here = window.location.pathname;
      const next = APP_PATH.test(here) ? here : "/kubbi/app";
      window.location.assign(`${LOGIN_URL}?${new URLSearchParams({ next })}`);
    }
    throw errorFrom(401, body);
  }
  if (!response.ok) throw errorFrom(response.status, body);
  return body as T;
}

/** List endpoints answer `{data: [...]}`; a bare array is accepted too. */
export function listOf<T>(body: unknown): T[] {
  if (Array.isArray(body)) return body as T[];
  if (body && typeof body === "object") {
    const data = (body as { data?: unknown }).data;
    if (Array.isArray(data)) return data as T[];
  }
  return [];
}

export const http = {
  get: <T>(path: string, query?: Query, signal?: AbortSignal) => request<T>("GET", path, { query, signal }),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, { body: body ?? {} }),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, { body }),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, { body }),
  del: <T>(path: string, query?: Query) => request<T>("DELETE", path, { query }),
};
