import { QueryClient, useQuery } from "@tanstack/react-query";
import { type CardFilters, api } from "../api/platform";
import type { Card, Id, Notification, Run, Stage } from "../api/types";
import { ApiError, isMissing } from "./errors";
import { isAiStage } from "./labels";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      // Auth, permission and "route not there yet" answers do not get better by retrying.
      retry: (count, error) => !(error instanceof ApiError && [401, 403, 404, 405, 422].includes(error.status)) && count < 2,
      refetchOnWindowFocus: true,
    },
  },
});

export const keys = {
  me: ["me"] as const,
  pipeline: ["pipeline"] as const,
  stats: ["stats"] as const,
  cards: (filters: CardFilters = {}) => ["cards", filters] as const,
  card: (key: string) => ["card", key] as const,
  notifications: ["notifications"] as const,
  teams: ["teams"] as const,
  products: ["products"] as const,
  agents: ["agents"] as const,
  runs: (filter: Record<string, unknown> = {}) => ["runs", filter] as const,
  heartbeats: ["heartbeats"] as const,
  connectors: ["connectors"] as const,
  connector: (id: Id) => ["connector", String(id)] as const,
  calls: (id: Id) => ["calls", String(id)] as const,
  catalog: ["catalog"] as const,
  github: ["integrations", "github"] as const,
  repos: (teamId?: Id) => ["repos", teamId === undefined ? "all" : String(teamId)] as const,
};

/** Invalidate everything that depends on cards after a mutation. */
export function invalidateCards(): void {
  void queryClient.invalidateQueries({ queryKey: ["cards"] });
  void queryClient.invalidateQueries({ queryKey: keys.stats });
}

/** Organization contact settings (GET /org/contact): Slack workspace and Google Chat switch. */
export const contactKey = ["org", "contact"] as const;
export const useContactConfig = () => useQuery({ queryKey: contactKey, queryFn: ({ signal }) => api.contactConfig(signal), retry: false, staleTime: 5 * 60_000 });

export const useMe = () => useQuery({ queryKey: keys.me, queryFn: ({ signal }) => api.me(signal), staleTime: 60_000 });

export const usePipeline = () =>
  useQuery({ queryKey: keys.pipeline, queryFn: ({ signal }) => api.pipeline(signal), staleTime: Number.POSITIVE_INFINITY });

export const useStats = () =>
  useQuery({ queryKey: keys.stats, queryFn: ({ signal }) => api.stats(signal), refetchInterval: 30_000 });

export const useCards = (filters: CardFilters = {}) =>
  useQuery({ queryKey: keys.cards(filters), queryFn: ({ signal }) => api.cards(filters, signal), refetchInterval: 15_000 });

const RUN_KIND_BY_STAGE: Record<string, string> = { refinamento: "refinement", execucao: "execution" };

export function isActiveRun(run: Run): boolean {
  return run.status === "queued" || run.status === "running";
}

/** An AI step is queued or running (or the refinement has not reported yet). */
export function aiWorking(card: Card | undefined, stages?: Stage[]): boolean {
  if (!card) return false;
  const runs = card.runs ?? [];
  if (runs.some(isActiveRun)) return true;
  if (!isAiStage(card.stage, stages) || card.stage !== "refinamento") return false;
  const kind = RUN_KIND_BY_STAGE[card.stage];
  const latest = [...runs]
    .filter((run) => run.kind === kind)
    .sort((a, b) => String(b.started_at ?? "").localeCompare(String(a.started_at ?? "")))[0];
  return latest?.status !== "failed";
}

/** Polls every 2 s while the AI is working on the card. */
export const useCard = (key: string | null) =>
  useQuery({
    queryKey: keys.card(key ?? ""),
    queryFn: ({ signal }) => api.card(key ?? "", signal),
    enabled: Boolean(key),
    refetchInterval: (query) => (aiWorking(query.state.data) ? 2000 : false),
  });

export const useNotifications = () =>
  useQuery({
    queryKey: keys.notifications,
    queryFn: ({ signal }) => api.notifications(signal),
    refetchInterval: 30_000,
  });

export const useTeams = () => useQuery({ queryKey: keys.teams, queryFn: ({ signal }) => api.teams(undefined, signal), staleTime: 60_000 });
export const useProducts = () =>
  useQuery({ queryKey: keys.products, queryFn: ({ signal }) => api.products(signal), staleTime: 60_000 });

export const useAgents = () =>
  useQuery({ queryKey: keys.agents, queryFn: ({ signal }) => api.agents(undefined, signal), refetchInterval: 15_000 });

export const useRuns = (filter: { agent_id?: Id; heartbeat_id?: Id; card_key?: string } = {}, live = false) =>
  useQuery({
    queryKey: keys.runs(filter),
    queryFn: ({ signal }) => api.runs(filter, signal),
    refetchInterval: (query) => (live || query.state.data?.some(isActiveRun) ? 2000 : 30_000),
  });

export const useHeartbeats = () =>
  useQuery({ queryKey: keys.heartbeats, queryFn: ({ signal }) => api.heartbeats(signal), refetchInterval: 30_000 });

export const useConnectors = () =>
  useQuery({ queryKey: keys.connectors, queryFn: ({ signal }) => api.connectors(signal) });

export const useConnector = (id: Id) =>
  useQuery({ queryKey: keys.connector(id), queryFn: ({ signal }) => api.connector(id, signal) });

export const useCalls = (id: Id) =>
  useQuery({
    queryKey: keys.calls(id),
    queryFn: ({ signal }) => api.connectorCalls(id, signal),
    refetchInterval: (query) => (query.state.data?.some((c) => c.status === "pending_approval") ? 10_000 : false),
  });

/** v2 endpoints answer 404 on older gateways: callers render "not available" from `isMissing`. */
export const useCatalog = () => useQuery({ queryKey: keys.catalog, queryFn: ({ signal }) => api.connectorCatalog(signal) });
export const useGithubIntegration = () =>
  useQuery({ queryKey: keys.github, queryFn: ({ signal }) => api.githubIntegration(signal), refetchInterval: 60_000 });
export const useRepos = (teamId?: Id) =>
  useQuery({ queryKey: keys.repos(teamId), queryFn: ({ signal }) => api.repos(teamId, signal), staleTime: 60_000 });

export { isMissing };

/** Unread count from the notifications list (falls back to stats). */
export function unreadOf(data: { items: Notification[]; unread: number } | undefined): number {
  return data?.unread ?? 0;
}
