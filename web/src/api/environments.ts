// Repository environments for task workspaces (docs/task-workspaces.md §4.1, rollout 4): what detection
// finds on the default branch and how the last workspace went.
import { http } from "./client";
import type { Id } from "./types";

export interface RepoRow {
  id: Id;
  full_name: string;
  default_branch?: string;
  private?: boolean;
  archived?: boolean;
}

export interface ToolSpec {
  version: string;
  source: string;
}

export interface Command {
  name?: string;
  run: string;
  dir?: string;
  source?: string;
}

export interface DetectedEnvironment {
  tools: Record<string, ToolSpec>;
  installs: Command[];
  setup?: string | null;
  checks: Command[];
  hints: Command[];
  services: { name: string; image: string }[];
  resources?: string;
  container_engine?: boolean;
  submodules?: boolean;
  warnings: string[];
}

export interface LastWorkspace {
  id: Id;
  kind: "plan" | "code";
  state: string;
  error?: string | null;
  created_at?: string | null;
  prepare_seconds?: number | null;
}

export interface EnvironmentView {
  repo: string;
  sha: string;
  environment: DetectedEnvironment;
  last_workspace: LastWorkspace | null;
}

export const PAGE = 20;

export const environments = {
  repos: (q: string, offset: number, signal?: AbortSignal) =>
    http.get<{ data: RepoRow[]; total: number }>("/repos", { q: q || undefined, limit: PAGE, offset }, signal),
  view: (repo: string, signal?: AbortSignal) => http.get<EnvironmentView>("/workspaces/environment", { repo }, signal),
};
