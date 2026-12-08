// Tool gateway (ADR 0010): every connector declares the same limits block in its manifest (default,
// min, max); the admin tunes it here and the gateway applies it to every call — agents, people and
// the platform's own alert reads — with a fair queue and a ceiling that drops when the tool struggles.
import { getLocale, tr } from "../i18n";
import { http } from "./client";
import type { PersonView } from "./types";

export type Lane = "deteccao" | "analista" | "dashboard" | "agente";
export type Preset = "conservador" | "padrao" | "alto" | "custom";

/** One knob declared by the manifest: the admin moves between `min` and `max`. */
export interface LimitKnob {
  key: string;
  label: string;
  unit: "count" | "seconds" | "days";
  hint: string | null;
  default: number;
  min: number;
  max: number;
}

export interface ToolHost {
  host: string;
  running: number;
  waiting: number;
  waiting_by_lane: Record<Lane, number>;
  /** The admin's ceiling and where the moving limit is now. */
  ceiling: number;
  limit: number;
  paused_until: string | null;
  hour: { served: number; pushed_back: number; refused: number; would_wait: number; wait_p50_ms: number | null };
}

export interface ToolLimits {
  kind: string;
  name: string;
  spec: { limits: LimitKnob[]; guards: LimitKnob[]; adaptive: boolean; presets: Record<Exclude<Preset, "custom">, Record<string, number>> };
  values: Record<string, number>;
  preset: Preset;
  shadow: boolean;
  version: number;
  updated_by: string | null;
  updated_by_person?: PersonView | null;
  updated_at: string | null;
  hosts: ToolHost[];
}

export interface ToolLimitsCatalog {
  can_manage: boolean;
  lanes: Lane[];
  connectors: ToolLimits[];
}

export interface ToolLimitsInput {
  preset: Preset;
  values?: Record<string, number>;
  shadow: boolean;
  version?: number;
}

export interface SimulationPerson {
  who: string;
  lane: Lane;
  calls: number;
  ok: number;
  refused: number;
  wait_p50_ms: number | null;
  wait_max_ms: number | null;
  retried: number;
}

export interface Simulation {
  seconds: number;
  people: SimulationPerson[];
  limit: { t: number; limit: number }[];
}

const base = "/integrations/tool-limits";

export const toolLimitsApi = {
  catalog: (signal?: AbortSignal) => http.get<ToolLimitsCatalog>(base, undefined, signal),
  put: (kind: string, input: ToolLimitsInput) => http.put<ToolLimits>(`${base}/${kind}`, input),
  simulate: (kind: string, sourceId: number) => http.post<Simulation>(`${base}/${kind}/simulate`, { source_id: sourceId }),
};

export const LANE_LABEL: Record<Lane, string> = { deteccao: "Detection", analista: "Analyst", dashboard: "Dashboard", agente: "Agent" };

export function laneLabel(lane: Lane): string {
  switch (lane) {
    case "deteccao":
      return tr("Detection", "Detecção");
    case "analista":
      return tr("Analyst", "Analista");
    case "dashboard":
      return "Dashboard";
    case "agente":
      return tr("Agent", "Agente");
  }
}

/** "120 s" → "2 min"; days and counts as they are. */
export function knobValue(knob: Pick<LimitKnob, "unit">, value: number): string {
  if (knob.unit === "days") return `${value} ${value === 1 ? tr("day", "dia") : tr("days", "dias")}`;
  if (knob.unit === "seconds") return value >= 60 && value % 60 === 0 ? `${value / 60} min` : `${value} s`;
  return value.toLocaleString(getLocale());
}

/** A change requested to a tool (by a person or their agent), waiting for a person's approval. */
export interface PendingWrite {
  id: number;
  kind: string;
  connector: string;
  action: string;
  label: string;
  description: string | null;
  params: Record<string, unknown>;
  by_agent: boolean;
  connection: string | null;
  subject: string;
  person?: PersonView | null;
  created_at: string;
}

export const toolsApi = {
  pending: (signal?: AbortSignal) => http.get<{ data: PendingWrite[] }>("/integrations/tools/calls/pending", undefined, signal),
  approve: (id: number) => http.post<{ result: unknown; partial: boolean }>(`/integrations/tools/calls/${id}/approve`),
  reject: (id: number) => http.post<{ id: number; status: string }>(`/integrations/tools/calls/${id}/reject`),
};
