// Model providers, catalog, policy and personal preference — contract docs/arquitetura/contratos/modelos.md
// (ADR 0006), under /kubbi/platform/api/models. Keys never come back: only `has_credential`.
import { getLocale, t, tr } from "../i18n";
import { http, listOf, request } from "./client";
import type { Id } from "./types";

export type ProviderKind = "openai_compatible" | "openrouter" | "anthropic" | "openai" | "azure_openai";
export type ProviderScope = "organization" | "team" | "personal";
/** Where a run happens; the policy says which provider scopes each area may use. */
export type ModelArea = "personal" | "engineering" | "soc";

export interface ModelProvider {
  id: Id;
  scope: ProviderScope;
  team_id?: Id | null;
  owner?: string | null;
  name: string;
  kind: ProviderKind | string;
  protocol?: "openai" | "anthropic";
  base_url: string;
  headers_extra?: Record<string, string> | null;
  status?: "active" | "disabled" | string;
  has_credential?: boolean;
  /** config = the server's own provider; manual; demo. */
  source?: "config" | "manual" | "demo" | string;
  catalog_fetched_at?: string | null;
  catalog_error?: string | null;
  version?: number;
  /** How it authenticates: a stored key, OpenRouter's flow, or a keyless connection. */
  auth?: AuthKind;
  connection_id?: Id | null;
  target?: ConnectionTarget;
  credential_age_days?: number | null;
  /** The key is older than the policy's rotation period. */
  credential_old?: boolean;
}

export type ConnectionKind = "anthropic_wif" | "openai_wif";
export type AuthKind = "api_key" | "openrouter_oauth" | ConnectionKind;
export const AUTH_KINDS: AuthKind[] = ["api_key", "openrouter_oauth", "anthropic_wif", "openai_wif"];

/** An Anthropic workspace or an OpenAI service account inside the organization's connection. */
export interface ConnectionTarget {
  workspace_id?: string;
  service_account_id?: string;
}

/** How KubbiAI proves who it is to a vendor without a stored key (docs/model-credentials.md).
 * Tech leads only get id, name, kind and status. */
export interface ModelConnection {
  id: Id;
  name: string;
  kind: ConnectionKind;
  status: "active" | "disabled" | string;
  config?: { organization_id?: string; federation_rule_id?: string; service_account_id?: string; identity_provider_id?: string };
  audience?: string;
  token_url?: string;
  base_url?: string;
  keys_registered?: number;
  /** The cluster signs with a key the vendor was never given. */
  key_changed?: boolean;
  last_ok_at?: string | null;
  last_error?: string | null;
  providers?: number;
  version?: number;
}

export interface ConnectionInput {
  name: string;
  kind: ConnectionKind;
  config: NonNullable<ModelConnection["config"]>;
  audience?: string;
  token_url?: string;
  base_url?: string;
}

/** The pod's token per vendor, as the admin copies it to the vendor (never the token itself). */
export interface IdentitySetup {
  configured: boolean;
  issuer: string | null;
  subject: string | null;
  audience: string[] | null;
  kid: string | null;
  default_audience: string;
}

/** One model of the catalog as a person sees it (with the policy seal for the area asked). */
export interface CatalogEntry {
  provider_id: Id;
  provider_name: string;
  provider_scope: ProviderScope;
  kind?: string;
  protocol?: string;
  model: string;
  name?: string | null;
  context_window?: number | null;
  max_output?: number | null;
  /** US$ per million tokens. */
  input_price?: number | null;
  output_price?: number | null;
  capabilities?: string[];
  default?: boolean;
  hidden?: boolean;
  curated?: string[] | boolean | null;
  policy?: { allowed: boolean; reason?: string | null } | null;
}

export interface ModelChoice {
  provider_id: Id;
  model: string;
}

export interface ModelPolicy {
  areas: Record<ModelArea, ProviderScope[]>;
  allowed_domains?: string[];
  auth_kinds?: Record<ProviderScope, AuthKind[]>;
  key_max_age_days?: number | null;
  version?: number;
}

export interface ProviderInput {
  scope: ProviderScope;
  team_id?: Id | null;
  name: string;
  kind?: ProviderKind;
  base_url?: string;
  credential?: string;
  headers_extra?: Record<string, string>;
  connection_id?: number;
  target?: ConnectionTarget;
}

export interface ConnectionTest {
  ok: boolean;
  models?: number | null;
  error?: string | null;
}

const base = "/models";
const seg = (value: Id | string) => encodeURIComponent(String(value));
const ifMatch = (version?: number) => (version === undefined ? undefined : { "If-Match": `"${version}"` });

/** The test answer may be the model list or an object; reduce it to ok + count. */
function toTest(body: unknown): ConnectionTest {
  if (Array.isArray(body)) return { ok: true, models: body.length };
  if (body && typeof body === "object") {
    const b = body as { ok?: boolean; models?: unknown; data?: unknown; error?: string | null };
    const list = Array.isArray(b.models) ? b.models : Array.isArray(b.data) ? b.data : null;
    return { ok: b.ok ?? !b.error, models: list ? list.length : typeof b.models === "number" ? b.models : null, error: b.error ?? null };
  }
  return { ok: true };
}

/** Provider ids are integers on the server; the UI keeps them as Id. */
export const toChoice = (choice: ModelChoice) => ({ provider_id: /^\d+$/.test(String(choice.provider_id)) ? Number(choice.provider_id) : choice.provider_id, model: choice.model });

/** `{choice: {...} | null}` → the choice (tolerates the bare object). */
function unwrap(body: unknown): ModelChoice | null {
  const value = body && typeof body === "object" && "choice" in body ? (body as { choice: unknown }).choice : body;
  if (value && typeof value === "object" && "provider_id" in value && "model" in value) {
    const v = value as { provider_id: Id; model: string };
    return v.provider_id != null && v.model ? { provider_id: v.provider_id, model: v.model } : null;
  }
  return null;
}

export const models = {
  providers: async (signal?: AbortSignal) => listOf<ModelProvider>(await http.get(`${base}/providers`, undefined, signal)),
  createProvider: (input: ProviderInput) => http.post<ModelProvider>(`${base}/providers`, input),
  patchProvider: (id: Id, version: number | undefined, input: { name?: string; base_url?: string; headers_extra?: Record<string, string>; status?: string; target?: ConnectionTarget }) =>
    request<ModelProvider>("PATCH", `${base}/providers/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  /** Both answer the provider (with `has_credential`), never the key. */
  putCredential: (id: Id, credential: string) => http.put<ModelProvider | undefined>(`${base}/providers/${seg(id)}/credential`, { credential }),
  deleteCredential: (id: Id) => http.del<ModelProvider | undefined>(`${base}/providers/${seg(id)}/credential`),
  test: async (id: Id) => toTest(await http.post<unknown>(`${base}/providers/${seg(id)}/test`)),
  refresh: (id: Id) => http.post<unknown>(`${base}/providers/${seg(id)}/refresh`),
  /** Models the person sees, with the policy seal of the area (none = no seal; hidden ones only for who manages). */
  catalog: async (area?: ModelArea | null, teamId?: Id | null, signal?: AbortSignal) =>
    listOf<CatalogEntry>(await http.get(`${base}/catalog`, { area: area ?? undefined, team_id: teamId ?? undefined }, signal)),
  curate: (id: Id, model: string, patch: { hidden?: boolean; default?: boolean; context_window?: number | null; max_output?: number | null; input_price?: number | null; output_price?: number | null }) =>
    http.patch<CatalogEntry>(`${base}/providers/${seg(id)}/models/${seg(model)}`, patch),
  policy: (signal?: AbortSignal) => http.get<ModelPolicy>(`${base}/policy`, undefined, signal),
  putPolicy: (policy: Partial<Pick<ModelPolicy, "areas" | "allowed_domains" | "auth_kinds" | "key_max_age_days">>, version?: number) =>
    request<ModelPolicy>("PUT", `${base}/policy`, { body: policy, headers: ifMatch(version) }),
  identity: async (signal?: AbortSignal) => (await http.get<{ data: Record<ConnectionKind, IdentitySetup> }>(`${base}/identity`, undefined, signal)).data,
  connections: async (signal?: AbortSignal) => listOf<ModelConnection>(await http.get(`${base}/connections`, undefined, signal)),
  createConnection: (input: ConnectionInput) => http.post<ModelConnection>(`${base}/connections`, input),
  patchConnection: (id: Id, version: number | undefined, input: Partial<ConnectionInput> & { status?: string }) =>
    request<ModelConnection>("PATCH", `${base}/connections/${seg(id)}`, { body: input, headers: ifMatch(version) }),
  deleteConnection: (id: Id) => http.del<void>(`${base}/connections/${seg(id)}`),
  /** Saves the key ids and answers the key set in the vendor's own format. */
  putKeys: (id: Id, jwks: string) => http.put<{ kids: string[]; document: string }>(`${base}/connections/${seg(id)}/keys`, { jwks }),
  testConnection: (id: Id, target?: ConnectionTarget) =>
    http.post<{ ok: boolean; error: string | null; expires_in: number | null }>(`${base}/connections/${seg(id)}/test`, { target: target ?? null }),
  /** OpenRouter's PKCE flow: the page goes to the answered URL and comes back to Preferences. */
  openrouterStart: () => http.post<{ url: string }>(`${base}/openrouter/start`),
  preference: async (signal?: AbortSignal) => unwrap(await http.get<unknown>(`${base}/preferences/me`, undefined, signal)),
  putPreference: async (choice: ModelChoice | null) => unwrap(await http.put<unknown>(`${base}/preferences/me`, { choice: choice && toChoice(choice) })),
  /** Team default (tech lead) or, without team, the organization's (admin). */
  defaults: async (teamId?: Id | null, signal?: AbortSignal) => unwrap(await http.get<unknown>(`${base}/defaults`, { team_id: teamId ?? undefined }, signal)),
  putDefault: async (teamId: Id | null, choice: ModelChoice | null) =>
    unwrap(await http.put<unknown>(`${base}/defaults`, { ...(teamId != null ? { team_id: Number(teamId) } : {}), choice: choice && toChoice(choice) })),
};

/** Presets of the "Add provider" dialog: kind, base URL (API root) and extra headers, all editable. */
export const PROVIDER_PRESETS: { id: string; kind: ProviderKind; label: string; base_url: string; hint: string; headers?: Record<string, string> }[] = [
  { id: "compatible", kind: "openai_compatible", label: "OpenAI-compatible", base_url: "https://", hint: "Any endpoint with /chat/completions and /models (API root, with /v1)." },
  { id: "proxy", kind: "openai_compatible", label: "KubbiAI Proxy", base_url: "https://proxy.kubbiai.dev/v1", hint: "Organization gateway, OpenAI-compatible." },
  { id: "openrouter", kind: "openrouter", label: "OpenRouter", base_url: "https://openrouter.ai/api/v1", hint: "Catalog includes context window and pricing per model.", headers: { "HTTP-Referer": "https://kubbiai.dev" } },
  { id: "anthropic", kind: "anthropic", label: "Anthropic", base_url: "https://api.anthropic.com/v1", hint: "Messages API; models come from /v1/models." },
  { id: "openai", kind: "openai", label: "OpenAI", base_url: "https://api.openai.com/v1", hint: "Official OpenAI API." },
  { id: "azure", kind: "azure_openai", label: "Azure OpenAI", base_url: "https://<resource>.openai.azure.com/openai/v1", hint: "Azure resource endpoint; the key is sent in the api-key header." },
];

export const KIND_LABEL = (kind: string, baseUrl?: string) => {
  if (baseUrl?.includes("proxy.kubbiai.dev")) return tr("KubbiAI Proxy", "Proxy da KubbiAI");
  switch (kind) {
    case "openai_compatible":
      return tr("OpenAI-compatible", "Compatível com OpenAI");
    case "openrouter":
      return "OpenRouter";
    case "anthropic":
      return "Anthropic";
    case "openai":
      return "OpenAI";
    case "azure_openai":
      return "Azure OpenAI";
    default:
      return kind;
  }
};

export function connectionKindName(kind: ConnectionKind | string): string {
  return kind === "openai_wif" ? tr("OpenAI · workload identity", "OpenAI · identidade de workload") : tr("Anthropic · workload identity", "Anthropic · identidade de workload");
}

export function authName(kind: AuthKind | string): string {
  switch (kind) {
    case "api_key":
      return tr("API key", "Chave de API");
    case "openrouter_oauth":
      return tr("Connected OpenRouter", "OpenRouter conectado");
    default:
      return connectionKindName(kind);
  }
}

/** The target field of a connection: an Anthropic workspace or an OpenAI service account. */
export function targetLabel(kind: ConnectionKind | string): string {
  return kind === "openai_wif" ? tr("Service account ID", "ID da service account") : tr("Workspace ID", "ID do workspace");
}

export const SCOPE_NAMES: Record<ProviderScope, string> = { organization: "Organization", team: "Team", personal: "Personal" };
export const AREA_NAMES: Record<ModelArea, string> = { personal: "Personal", engineering: "Engineering", soc: "Chat & investigation" };
export const AREAS: ModelArea[] = ["personal", "engineering", "soc"];

export function scopeName(scope: ProviderScope): string {
  switch (scope) {
    case "organization":
      return t("scope.organization");
    case "team":
      return t("scope.team_single");
    case "personal":
      return t("scope.personal");
  }
}

export function areaName(area: ModelArea): string {
  switch (area) {
    case "personal":
      return t("scope.personal");
    case "engineering":
      return tr("Engineering", "Engenharia");
    case "soc":
      return tr("Chat & investigation", "Chat e investigação");
  }
}

/** "128k", "1M". */
export function tokens(n: number | null | undefined): string {
  if (!n) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toLocaleString(getLocale(), { maximumFractionDigits: 1 })}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}k`;
  return String(n);
}

/** "$3 / 15" per million tokens (input / output). */
export function price(inp: number | null | undefined, out: number | null | undefined): string {
  if (inp == null && out == null) return "—";
  const locale = getLocale();
  const f = (v: number | null | undefined) => (v == null ? "?" : v.toLocaleString(locale, { maximumFractionDigits: 2 }));
  return `${tr("$", "US$ ")}${f(inp)} / ${f(out)}`;
}
