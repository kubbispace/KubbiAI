// What the web may see of a tool call: its arguments and result, without credentials.
// The model still receives the full result; this only shapes what is shown to people.

/** Keys gateway_proxy.public_json drops from every JSON the workspace origin serves. */
const DROPPED = new Set([
  "apikey",
  "password",
  "authorization",
  "clientsecret",
  "accesstoken",
  "refreshtoken",
  "idtoken",
  "cookie",
  "setcookie",
  "token",
]);
/** Keys gateway_proxy.public_json empties. */
const EMPTIED = new Set(["headers", "settings", "environment", "credentials"]);
export const REDACTED = "[redacted]";

export type Json =
  | null
  | boolean
  | number
  | string
  | Json[]
  | { [key: string]: Json };

const normalized = (key: string) => key.toLowerCase().replace(/[-_]/g, "");

/** Credentials in free text: authorization schemes and NAME=value assignments of secret-like names. */
const PATTERNS: [RegExp, string][] = [
  [/\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=-]{8,}/gi, `$1 ${REDACTED}`],
  [
    /\b([A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|COOKIE|AUTHORIZATION)[A-Za-z0-9_]*)(\s*[=:]\s*)("[^"\n]*"|'[^'\n]*'|[^\s,;&]+)/gi,
    `$1$2${REDACTED}`,
  ],
  [
    /("(?:api[-_]?key|password|authorization|client[-_]?secret|access[-_]?token|refresh[-_]?token|id[-_]?token|set[-_]?cookie|cookie|token)"\s*:\s*)"(?:[^"\\]|\\.)*"/gi,
    `$1"${REDACTED}"`,
  ],
];

/**
 * Redacts credentials: the values this process holds (model key, workspace passwords
 * and gateway keys of every workspace in the pool), credential patterns in text, and
 * the keys the gateway itself strips from JSON.
 */
export class Redactor {
  constructor(private readonly secrets: () => readonly string[]) {}

  text(value: string): string {
    let text = value;
    for (const secret of this.secrets())
      if (secret.length >= 8) text = text.split(secret).join(REDACTED);
    for (const [pattern, replacement] of PATTERNS)
      text = text.replace(pattern, replacement);
    return text;
  }

  json(value: unknown): Json {
    if (typeof value === "string") return this.text(value);
    if (Array.isArray(value)) return value.map((v) => this.json(v));
    if (value === null || typeof value !== "object")
      return typeof value === "number" || typeof value === "boolean"
        ? value
        : null;
    const result: { [key: string]: Json } = {};
    for (const [key, child] of Object.entries(value)) {
      const name = normalized(key);
      if (EMPTIED.has(name)) result[key] = {};
      else if (!DROPPED.has(name)) result[key] = this.json(child);
    }
    return result;
  }

  /** A tool result's text: JSON is redacted by key and value, anything else as text. */
  output(value: string): string {
    try {
      return JSON.stringify(this.json(JSON.parse(value)));
    } catch {
      return this.text(value);
    }
  }
}

/** Cuts `text` to at most `bytes` UTF-8 bytes, on a character boundary. */
export function cut(text: string, bytes: number) {
  if (Buffer.byteLength(text) <= bytes) return { text, truncated: false };
  let end = Math.min(text.length, bytes);
  while (end > 0 && Buffer.byteLength(text.slice(0, end)) > bytes) end--;
  // Never split a surrogate pair.
  if (/[\uD800-\uDBFF]/.test(text.charAt(end - 1))) end--;
  return { text: text.slice(0, end), truncated: true };
}

/**
 * Bounds JSON to `bytes` when serialized: long strings are shortened first, keeping
 * the structure; what still does not fit becomes `{ preview }`, a prefix of its JSON.
 */
export function bounded(
  value: Json,
  bytes: number,
): { value: Json; truncated: boolean } {
  const size = (v: Json) => Buffer.byteLength(JSON.stringify(v));
  if (size(value) <= bytes) return { value, truncated: false };
  const shorten = (v: Json, cap: number): Json => {
    if (typeof v === "string")
      return v.length > cap ? v.slice(0, cap) + "…" : v;
    if (Array.isArray(v)) return v.map((x) => shorten(x, cap));
    if (v && typeof v === "object")
      return Object.fromEntries(
        Object.entries(v).map(([k, x]) => [k, shorten(x, cap)]),
      );
    return v;
  };
  for (let cap = 2048; cap >= 64; cap = Math.floor(cap / 2)) {
    const shortened = shorten(value, cap);
    if (size(shortened) <= bytes) return { value: shortened, truncated: true };
  }
  return {
    value: { preview: cut(JSON.stringify(value), bytes - 32).text },
    truncated: true,
  };
}
