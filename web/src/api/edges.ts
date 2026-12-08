// ADR 0011: the KubbiAI edges (datacenters). Each connection belongs to one; the platform calls a
// central edge's tools itself and the others through the executor running inside the edge.
import { http } from "./client";

export interface EdgeExecutor {
  name: string;
  last_seen: string | null;
  online: boolean;
}

export interface Edge {
  key: string;
  name: string;
  description: string | null;
  central: boolean;
  enabled: boolean;
  /** Central, or an executor asked for work in the last 30 s. */
  online: boolean;
  executors: EdgeExecutor[];
  /** Connections per tool kind on this edge. */
  connections: Record<string, number>;
  /** The executor token in use (the token itself is shown only when made). */
  token: { created_at: string; created_by: string } | null;
}

/** One edge's part of a search on several edges, shaped like Elastic's cross-cluster `_clusters`. */
export interface EdgeSearchDetail {
  status: "successful" | "partial" | "skipped" | "failed";
  connection: string | null;
  took: number | null;
  waited_ms: number | null;
  cached: boolean;
  hits: number;
  error?: string;
  retry_after?: number;
}

export interface EdgeSearch {
  /** The edges' hits together, each tagged with `_edge`, newest first; totals added up. */
  result: {
    "hits.hits": { _id: string; _index?: string; _edge: string; _source: Record<string, unknown> }[];
    "hits.total": { value: number; relation: string };
    aggregations_by_edge?: Record<string, unknown>;
  };
  partial: boolean;
  _clusters: { total: number; successful: number; partial: number; skipped: number; failed: number; details: Record<string, EdgeSearchDetail> };
  edges: string[];
}

export const edgesApi = {
  list: (signal?: AbortSignal) => http.get<{ data: Edge[]; can_manage: boolean }>("/integrations/edges", undefined, signal),
  create: (input: { key: string; name: string; central?: boolean; description?: string }) => http.post<Edge>("/integrations/edges", input),
  /** A new executor token, returned once; the previous one stops working at once. */
  newToken: (key: string) => http.post<{ token: string; edge: Edge }>(`/integrations/edges/${key}/token`),
  patch: (key: string, input: { name?: string; description?: string; central?: boolean; enabled?: boolean }) => http.patch<Edge>(`/integrations/edges/${key}`, input),
  search: (edges: string[] | "todos", params: Record<string, unknown>) => http.post<EdgeSearch>("/integrations/tools/elk/search", { edges, params }),
};
