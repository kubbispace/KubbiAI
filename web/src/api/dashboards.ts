// ADR 0012: saved dashboards. The platform keeps the definition (filters, queries, blocks); the
// data comes from running the queries as whoever looks, through the tool gateway.
import { http, request } from "./client";

export type BlockType = "numero" | "colunas" | "linha" | "tabela" | "texto";
export type Refresh = "manual" | "5min" | "15min" | "1h";
export type ShareRole = "ver" | "editar";

export interface DashboardFilter {
  id: string;
  tipo: "periodo" | "edges" | "opcoes";
  rotulo: string;
  opcoes?: string[];
  padrao?: string;
}

export interface DashboardQuery {
  id: string;
  conector: string;
  acao: string;
  edges?: string[] | "todos";
  conexao?: number;
  parametros: Record<string, unknown>;
}

export interface DashboardBlockSpec {
  tipo: BlockType;
  titulo: string;
  subtitulo?: string;
  largura?: 1 | 2;
  consulta?: string;
  linhas?: string;
  x?: string;
  y?: string;
  serie?: string;
  agregacao?: string;
  intervalo?: string;
  texto?: string;
}

export interface DashboardSpec {
  filtros: DashboardFilter[];
  consultas: DashboardQuery[];
  blocos: DashboardBlockSpec[];
}

export interface DashboardShare {
  kind: "pessoa" | "time";
  ref: string;
  role: ShareRole;
  name: string;
}

export interface DashboardSummary {
  id: string;
  title: string;
  description: string | null;
  team_id: number | null;
  team_name: string | null;
  refresh: Refresh;
  org_view: boolean;
  saved: boolean;
  expires_at: string | null;
  version: number;
  origin: { kind: "item" | "chat" | "investigacao" | "dashboard"; ref: string; title: string } | null;
  created_by: string;
  created_by_name: string;
  created_at: string;
  updated_at: string;
  url: string;
  access: "dono" | ShareRole;
  can_edit: boolean;
  can_delete: boolean;
  sources: { id: string; conector: string; acao: string; edges?: string[] | "todos"; conexao?: number }[];
  shares: DashboardShare[];
}

export interface Dashboard extends DashboardSummary {
  spec: DashboardSpec;
  snapshots_enabled: boolean;
}

export type BlockData =
  | { valor: number | null }
  | { x: (string | number)[]; tempo: boolean; intervalo: number | null; series: { nome: string; valores: number[] }[] }
  | { colunas: string[]; linhas: (string | number | null)[][] }
  | { texto: string };

export interface DashboardBlock {
  tipo: BlockType;
  titulo: string;
  subtitulo?: string | null;
  largura: 1 | 2;
  consulta?: string | null;
  dados?: BlockData;
  /** sem_acesso | ocupado | erro | sem_edges | formato | parcial… */
  erro?: string;
}

export interface QueryStatus {
  id: string;
  conector: string;
  acao: string;
  status: "ok" | "parcial" | "sem_acesso" | "ocupado" | "erro" | "sem_edges";
  erro?: string;
  retry_after?: number | null;
  cached?: boolean;
  computed_at?: string;
  edges?: Record<string, { status: string; took: number | null; error?: string | null; total?: number | null }>;
}

export interface DashboardData {
  version: number;
  computed_at: string;
  filters: Record<string, string | string[]>;
  filtros: DashboardFilter[];
  queries: QueryStatus[];
  blocks: DashboardBlock[];
}

export interface DashboardVersion {
  version: number;
  title: string;
  author: string;
  author_name: string;
  via_agent: boolean;
  note: string | null;
  created_at: string;
}

export interface DashboardSnapshot {
  id: string;
  dashboard_id: string;
  version: number;
  title: string;
  note: string | null;
  filters: Record<string, unknown>;
  created_by: string;
  created_by_name: string;
  created_at: string;
  expires_at: string;
}

export const dashboardKeys = {
  all: ["dashboards"] as const,
  one: (id: string) => ["dashboards", id] as const,
  data: (id: string, version: number, filters: unknown) => ["dashboards", id, "data", version, filters] as const,
  versions: (id: string) => ["dashboards", id, "versions"] as const,
  snapshots: (id: string) => ["dashboards", id, "snapshots"] as const,
};

export const dashboardsApi = {
  list: (signal?: AbortSignal) => http.get<{ data: DashboardSummary[] }>("/dashboards", undefined, signal),
  get: (id: string, signal?: AbortSignal) => http.get<Dashboard>(`/dashboards/${encodeURIComponent(id)}`, undefined, signal),
  data: (id: string, filters: Record<string, unknown>, force = false) => http.post<DashboardData>(`/dashboards/${encodeURIComponent(id)}/data`, { filters, force }),
  patch: (id: string, input: { title?: string; description?: string | null; team_id?: number; keep?: boolean; refresh?: Refresh }) => http.patch<Dashboard>(`/dashboards/${encodeURIComponent(id)}`, input),
  share: (id: string, input: { shares: { kind: "pessoa" | "time"; ref: string | number; role: ShareRole }[]; org_view: boolean }) => http.put<Dashboard>(`/dashboards/${encodeURIComponent(id)}/shares`, input),
  versions: (id: string) => http.get<{ data: DashboardVersion[] }>(`/dashboards/${encodeURIComponent(id)}/versions`),
  restore: (id: string, version: number) => http.post<Dashboard>(`/dashboards/${encodeURIComponent(id)}/versions/${version}/restore`),
  duplicate: (id: string) => http.post<Dashboard>(`/dashboards/${encodeURIComponent(id)}/duplicate`),
  remove: (id: string) => http.del<null>(`/dashboards/${encodeURIComponent(id)}`),
  ask: (id: string, text: string) => http.post<{ id: number; status: string }>(`/dashboards/${encodeURIComponent(id)}/ask`, { text }),
  snapshot: (id: string, filters: Record<string, unknown>, note?: string) => http.post<{ id: string; expires_at: string }>(`/dashboards/${encodeURIComponent(id)}/snapshots`, { filters, note: note || undefined }),
  snapshots: (id: string) => http.get<{ data: DashboardSnapshot[] }>(`/dashboards/${encodeURIComponent(id)}/snapshots`),
  openSnapshot: (snapshotId: string) => http.get<DashboardSnapshot & { data: DashboardData }>(`/dashboard-snapshots/${encodeURIComponent(snapshotId)}`),
  removeSnapshot: (snapshotId: string) => http.del<null>(`/dashboard-snapshots/${encodeURIComponent(snapshotId)}`),
  /** The CSV the server writes (and audits) with the viewer's own access. */
  exportCsv: async (id: string, filters: Record<string, unknown>) => {
    const response = await fetch(`/kubbi/platform/api/dashboards/${encodeURIComponent(id)}/export`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "text/csv" },
      body: JSON.stringify({ filters }),
    });
    if (!response.ok) {
      // Same error handling as every other call (codes in Portuguese).
      await request("POST", `/dashboards/${encodeURIComponent(id)}/export`, { body: { filters } });
    }
    const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "")?.[1] ?? "dashboard.csv";
    return { name, blob: await response.blob() };
  },
};
