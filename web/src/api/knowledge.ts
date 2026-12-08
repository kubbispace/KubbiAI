// Knowledge library (docs/arquitetura/contratos/conhecimento.md), under /kubbi/platform/api/knowledge.
import { http, listOf } from "./client";
import type { Id, PersonView } from "./types";

export type ResourceKind = "document" | "skill" | "instruction" | "memory";
export type KnowledgeScope = "personal" | "team" | "organization";
export type ResourceStatus = "active" | "pending" | "rejected" | "archived";
export type ResourceSource = "upload" | "editor" | "github";
export type IngestionStatus = "queued" | "processing" | "ready" | "failed";
export type VersionStatus = "processing" | "pending" | "approved" | "rejected";

/** A heading of the normalized Markdown: `path` is "Título › Seção › Subseção"; level 0 is the preamble. */
export interface OutlineItem {
  path?: string;
  title?: string;
  anchor: string;
  level?: number;
}

export interface KnowledgeResource {
  id: Id;
  kind: ResourceKind;
  title: string;
  description?: string | null;
  scope: KnowledgeScope;
  team_id?: Id | null;
  owner: string;
  owner_person?: PersonView | null;
  status: ResourceStatus;
  source: ResourceSource;
  /** org/repo@sha:path for GitHub resources. */
  source_ref?: string | null;
  current_version: number;
  tags?: string[];
  metadata?: Record<string, string | string[]>;
  media_type?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface UserSkill extends KnowledgeResource {
  enabled: boolean;
  editable: boolean;
  archivable: boolean;
  promotable: boolean;
  catalog_id?: string | null;
  category?: string | null;
  category_label?: string | null;
}

export interface MySkillsPage {
  data: UserSkill[];
  total: number;
  next_offset: number | null;
  active_count: number;
  personal_count: number;
}

export interface CatalogCategory {
  id: string;
  label: string;
}

export interface CatalogSkill {
  slug: string;
  title: string;
  description: string;
  category: string;
  category_label: string;
  tags: string[];
  origin: string;
  license: string;
  installed_resource_id?: Id | null;
  enabled?: boolean | null;
  content_md?: string;
}

export interface CatalogResponse {
  categories: CatalogCategory[];
  data: CatalogSkill[];
  total: number;
}

export interface ResourceVersion {
  resource_id?: Id;
  number: number;
  content_md?: string;
  original_object?: string | null;
  media_type?: string | null;
  sha256?: string | null;
  author?: string;
  author_person?: PersonView | null;
  created_at?: string;
  outline?: OutlineItem[];
  /** processing (ingestion), pending (awaiting review), approved, rejected. */
  status?: VersionStatus;
  source_ref?: string | null;
}

export interface KnowledgeReview {
  id: Id;
  resource_id: Id;
  kind?: ResourceKind | null;
  resource?: Pick<KnowledgeResource, "id" | "kind" | "title"> | null;
  /** Resource title (the backend sends it on the review list and decisions). */
  title?: string | null;
  resource_title?: string;
  resource_kind?: ResourceKind;
  version: number;
  from_scope?: KnowledgeScope | null;
  to_scope: KnowledgeScope;
  team_id?: Id | null;
  requested_by: string;
  requested_by_person?: PersonView | null;
  status: "pending" | "approved" | "rejected";
  decided_by?: string | null;
  decided_at?: string | null;
  comment?: string | null;
  created_at?: string;
  can_decide?: boolean;
}

export interface ResourceDetail extends KnowledgeResource {
  /** Current version (content and outline); some answers inline them on the resource. */
  version?: ResourceVersion | null;
  content_md?: string;
  outline?: OutlineItem[];
  versions?: ResourceVersion[];
  reviews?: KnowledgeReview[];
  allowed_actions?: string[];
  ingestion?: Ingestion | null;
}

export interface SearchHit {
  resource_id: Id;
  kind: ResourceKind;
  title: string;
  scope: KnowledgeScope;
  version: number;
  section_path: string;
  anchor: string;
  snippet: string;
  score?: number;
}

export interface Ingestion {
  resource_id?: Id;
  /** The version being (or last) ingested. */
  version?: number;
  status: IngestionStatus;
  /** Error code, e.g. secret_detected:line:12:aws_access_key or conversion_failed:ValueError. */
  reason?: string | null;
  line?: number | null;
  updated_at?: string | null;
}

export interface NewResource {
  kind: ResourceKind;
  title: string;
  description?: string;
  scope: KnowledgeScope;
  team_id?: Id;
  tags?: string[];
  content_md?: string;
}

export interface PatchResource {
  title?: string;
  description?: string;
  tags?: string[];
}

/* ---------- Memory (docs/memory.md) ---------- */

export type MemoryCategory = "fact" | "decision" | "lesson" | "preference";

/** Where a memory came from: a person, the Chat, or an item turn (`ref` = item key). */
export interface MemorySource {
  kind: "person" | "chat" | "run";
  id?: Id | string;
  ref?: string;
  why?: string;
}

export interface MemoryItem {
  id: Id;
  text: string;
  category: MemoryCategory;
  scope: KnowledgeScope;
  team_id?: Id | null;
  product_id?: Id | null;
  status: ResourceStatus;
  origin: "person" | "learned";
  seen: number;
  sources: MemorySource[];
  owner: string;
  owner_person?: PersonView | null;
  version: number;
  created_at?: string;
  updated_at?: string;
  last_used_at?: string | null;
  allowed_actions: string[];
  duplicate?: boolean;
  /** Proposals only: the open review, who proposed it and, for a new version, the text it replaces. */
  review_id?: Id;
  proposed_by?: string;
  proposed_by_person?: PersonView | null;
  proposed_at?: string;
  replaces?: string | null;
  can_decide?: boolean;
}

export interface MemoryPage {
  data: MemoryItem[];
  total: number;
  next_offset: number | null;
}

export interface NewMemory {
  text: string;
  category: MemoryCategory;
  scope: KnowledgeScope;
  team_id?: Id;
  product_id?: Id;
}

const base = "/knowledge";
const seg = (value: Id | string) => encodeURIComponent(String(value));

function form(fields: Record<string, string | number | undefined>, file: File): FormData {
  const data = new FormData();
  for (const [key, value] of Object.entries(fields)) if (value !== undefined && value !== "") data.append(key, String(value));
  data.append("file", file);
  return data;
}

export const knowledge = {
  /** The first page (the server sends 50 by default, up to 200 with `limit`). */
  resources: async (filters: { kind?: ResourceKind; scope?: KnowledgeScope; team_id?: Id; status?: ResourceStatus; q?: string; limit?: number }, signal?: AbortSignal) =>
    listOf<KnowledgeResource>(await http.get(`${base}/resources`, { ...filters }, signal)),
  /** One page of the library: `next_offset` is null on the last one. */
  resourcesPage: (filters: { kind?: ResourceKind; scope?: KnowledgeScope; team_id?: Id; status?: ResourceStatus; q?: string; limit?: number; offset?: number }, signal?: AbortSignal) =>
    http.get<{ data: KnowledgeResource[]; total: number; next_offset: number | null }>(`${base}/resources`, { ...filters }, signal),
  create: (input: NewResource) => http.post<KnowledgeResource>(`${base}/resources`, input),
  upload: (input: Omit<NewResource, "content_md">, file: File) =>
    http.post<KnowledgeResource>(`${base}/resources`, form({ kind: input.kind, title: input.title, description: input.description, scope: input.scope, team_id: input.team_id === undefined ? undefined : String(input.team_id) }, file)),
  get: (id: Id, signal?: AbortSignal) => http.get<ResourceDetail>(`${base}/resources/${seg(id)}`, undefined, signal),
  patch: (id: Id, input: PatchResource) => http.patch<ResourceDetail>(`${base}/resources/${seg(id)}`, input),
  version: (id: Id, n: number, signal?: AbortSignal) => http.get<ResourceVersion>(`${base}/resources/${seg(id)}/versions/${n}`, undefined, signal),
  newVersion: (id: Id, content: { content_md: string } | File) =>
    http.post<ResourceVersion>(`${base}/resources/${seg(id)}/versions`, content instanceof File ? form({}, content) : content),
  promote: (id: Id, input: { to_scope: KnowledgeScope; team_id?: Id }) => http.post<KnowledgeReview>(`${base}/resources/${seg(id)}/promote`, input),
  archive: (id: Id) => http.post<unknown>(`${base}/resources/${seg(id)}/archive`),
  reviews: async (status = "pending", signal?: AbortSignal) => listOf<KnowledgeReview>(await http.get(`${base}/reviews`, { status }, signal)),
  decide: (id: Id, approve: boolean, comment?: string) =>
    http.post<KnowledgeReview>(`${base}/reviews/${seg(id)}/${approve ? "approve" : "reject"}`, comment ? { comment } : {}),
  search: async (params: { q: string; kind?: ResourceKind; scope?: KnowledgeScope; limit?: number }, signal?: AbortSignal) =>
    listOf<SearchHit>(await http.get(`${base}/search`, { ...params }, signal)),
  ingestion: (id: Id, signal?: AbortSignal) => http.get<Ingestion>(`${base}/ingestion/${seg(id)}`, undefined, signal),
  mySkills: (filters: { scope?: KnowledgeScope; enabled?: boolean; q?: string; limit?: number; offset?: number }, signal?: AbortSignal) =>
    http.get<MySkillsPage>(
      `${base}/skills/mine`,
      { ...filters, enabled: filters.enabled === undefined ? undefined : filters.enabled ? "1" : "0" },
      signal,
    ),
  setSkillState: (id: Id, enabled: boolean) => http.put<UserSkill>(`${base}/skills/${seg(id)}/state`, { enabled }),
  copySkill: (id: Id) => http.post<ResourceDetail>(`${base}/skills/${seg(id)}/copy`),
  skillCatalog: (filters: { category?: string; q?: string }, signal?: AbortSignal) =>
    http.get<CatalogResponse>(`${base}/skills/catalog`, { ...filters }, signal),
  skillCatalogDetail: (slug: string, signal?: AbortSignal) => http.get<CatalogSkill>(`${base}/skills/catalog/${seg(slug)}`, undefined, signal),
  installCatalogSkill: (slug: string) => http.post<ResourceDetail>(`${base}/skills/catalog/${seg(slug)}/install`),
  memories: (
    filters: { status?: "active" | "proposed"; scope?: KnowledgeScope; team_id?: Id; product_id?: Id; q?: string; limit?: number; offset?: number },
    signal?: AbortSignal,
  ) => http.get<MemoryPage>(`${base}/memories`, { ...filters }, signal),
  remember: (input: NewMemory) => http.post<MemoryItem>(`${base}/memories`, input),
  editMemory: (id: Id, text: string) => http.put<MemoryItem>(`${base}/memories/${seg(id)}`, { text }),
  forgetMemory: (id: Id) => http.del<MemoryItem>(`${base}/memories/${seg(id)}`),
};

/** "org/repo@sha:path" → parts and a GitHub link (the web URL defaults to github.com). */
export function parseSourceRef(ref: string | null | undefined): { repo: string; sha: string; path: string; url: string } | null {
  const match = ref?.match(/^([^@\s]+)@([0-9a-f]{4,40}):(.+)$/i);
  if (!match) return null;
  const [, repo = "", sha = "", path = ""] = match;
  return { repo, sha, path, url: `https://github.com/${repo}/blob/${sha}/${path}` };
}

/** Current version of a detail answer, whichever shape the server used. */
export function currentVersion(detail: ResourceDetail): ResourceVersion {
  if (detail.version) return detail.version;
  const listed = detail.versions?.find((v) => v.number === detail.current_version);
  return { number: detail.current_version, content_md: detail.content_md ?? listed?.content_md, outline: detail.outline ?? listed?.outline, ...listed };
}
