// ADR 0016: where the Chat's code runs — the cluster's pool or the person's own machine.
import { tr } from "../i18n";
import { request } from "./client";

export type CodePlacement = "auto" | "cluster" | "local";

export interface CodeRunner {
  id: number;
  kind: "cluster" | "pessoal";
  name: string;
  subject: string | null;
  isolation: string | null;
  runtime: string | null;
  version: string | null;
  slots: number;
  /** Processes sharing the token that are online (the pool's pods). */
  processes: number;
  online: boolean;
  last_seen: string | null;
  created_at: string;
}

export interface CodePool {
  data: CodeRunner[];
  cluster: { online: number; slots: number; busy: number };
  local_allowed: boolean;
  /** The admin's approved image (null: each runner's own default). */
  image: string | null;
}

export const PLACEMENT_LABEL: Record<CodePlacement, string> = { auto: "Automatic", cluster: "Cluster", local: "Your machine" };

export function placementLabel(place: CodePlacement): string {
  switch (place) {
    case "auto":
      return tr("Automatic", "Automático");
    case "cluster":
      return tr("Cluster", "Cluster");
    case "local":
      return tr("Your machine", "Meu computador");
  }
}

export const code = {
  mine: () => request<{ data: CodeRunner[]; local_allowed: boolean }>("GET", "/code/runners"),
  pool: () => request<CodePool>("GET", "/code/pool"),
  /** The cluster's pool (admin): the token is shown once. */
  createPool: (name: string) => request<{ runner: CodeRunner; token: string }>("POST", "/code/runners", { body: { kind: "cluster", name } }),
  revoke: (id: number) => request<void>("DELETE", `/code/runners/${id}`),
  setLocalAllowed: (allowed: boolean) => request<{ local_allowed: boolean }>("PUT", "/code/settings", { body: { local_allowed: allowed } }),
  setImage: (image: string | null) => request<{ image: string | null }>("PUT", "/code/settings", { body: { image } }),
  fileUrl: (id: number) => `/kubbi/platform/api/code/files/${id}`,
};
