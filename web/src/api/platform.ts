import { API_BASE, http, listOf } from "./client";
import type {
  CatalogConnector,
  GithubIntegration,
  TeamRepoLink,
  JoinRequest,
  Repo,
  Role,
  Agent,
  AgentFields,
  AgentInput,
  Card,
  CardActionInput,
  CardSummary,
  Connector,
  ConnectorCall,
  ConnectorCallInput,
  ConnectorInput,
  Heartbeat,
  HeartbeatFields,
  HeartbeatInput,
  Id,
  Me,
  Member,
  NewCardInput,
  Notification,
  Pipeline,
  Product,
  ProductInput,
  Run,
  Stats,
  Team,
  TeamInput,
} from "./types";

const seg = (value: Id | string) => encodeURIComponent(String(value));

/** GET/PATCH /org/contact: organization-wide contact settings (PATCH changes only the fields sent). */
export interface ContactConfig {
  slack_team_id: string | null;
  slack_workspace_url: string | null;
  google_chat_enabled: boolean;
}

export interface CardFilters {
  stage?: string;
  product_id?: Id;
  team_id?: Id;
  mine?: boolean;
}

/** v2: the gateway starts the GitHub user authorization (full-page navigation, not fetch). */
export const GITHUB_CONNECT_URL = `${API_BASE}/github/connect`;

export const api = {
  me: (signal?: AbortSignal) => http.get<Me>("/me", undefined, signal),

  // v2: profile, onboarding and GitHub
  putProfile: (input: { display_name: string; email?: string; slack_user_id?: string | null; chat_email?: string | null }) => http.put<Me>("/me/profile", input),
  /** Organization contact settings: any member reads them (Slack links); the admin changes only the fields sent. */
  contactConfig: (signal?: AbortSignal) => http.get<ContactConfig>("/org/contact", undefined, signal),
  patchContactConfig: (input: Partial<ContactConfig>) => http.patch<ContactConfig>("/org/contact", input),
  onboardingStep: (step: string, done = true) => http.post<unknown>("/me/onboarding", { step, done }),
  onboardingComplete: () => http.post<unknown>("/me/onboarding/complete"),
  disconnectGithub: () => http.del<unknown>("/me/github"),
  githubIntegration: (signal?: AbortSignal) => http.get<GithubIntegration>("/integrations/github", undefined, signal),
  syncInstallation: (id: Id) => http.post<unknown>(`/integrations/github/${seg(id)}/sync`),
  /** The manifest to post to GitHub and where (GitHub's App manifest flow). */
  createGithubApp: (body: { owner: "personal" | "organization"; org?: string; name: string; public: boolean }) =>
    http.post<{ action: string; manifest: string }>("/integrations/github/app", body),
  teamRepos: (teamId: Id, signal?: AbortSignal) => http.get<{ data: TeamRepoLink[]; can_link: boolean }>(`/teams/${seg(teamId)}/repos`, undefined, signal),
  linkableRepos: (teamId: Id, q: string, offset: number, signal?: AbortSignal) =>
    http.get<{ data: { full_name: string; private?: boolean }[]; total: number }>(`/teams/${seg(teamId)}/repos/linkable`, { q: q || undefined, offset }, signal),
  linkTeamRepo: (teamId: Id, repo: string) => http.post<{ data: TeamRepoLink[]; can_link: boolean }>(`/teams/${seg(teamId)}/repos`, { repo }),
  unlinkTeamRepo: (teamId: Id, repo: string) => http.del<{ data: TeamRepoLink[]; can_link: boolean }>(`/teams/${seg(teamId)}/repos`, { repo }),
  repos: async (teamId?: Id, signal?: AbortSignal) => listOf<Repo>(await http.get("/repos", { team_id: teamId }, signal)),
  setMemberRole: (teamId: Id, subject: string, role: Role) =>
    http.patch<unknown>(`/teams/${seg(teamId)}/members/${seg(subject)}`, { role }),
  requestJoin: (teamId: Id) => http.post<unknown>(`/teams/${seg(teamId)}/join-requests`),
  joinRequests: async (signal?: AbortSignal) => listOf<JoinRequest>(await http.get("/join-requests", undefined, signal)),
  /** v2: GitHub org → teams → people + team agents. */
  org: (signal?: AbortSignal) => http.get<unknown>("/org", undefined, signal),
  decideJoin: (id: Id, approve: boolean) => http.post<unknown>(`/join-requests/${seg(id)}/${approve ? "approve" : "reject"}`),
  pipeline: (signal?: AbortSignal) => http.get<Pipeline>("/pipeline", undefined, signal),
  stats: (signal?: AbortSignal) => http.get<Stats>("/stats", undefined, signal),

  products: async (signal?: AbortSignal) => listOf<Product>(await http.get("/products", undefined, signal)),
  createProduct: (input: ProductInput) => http.post<Product>("/products", input),
  teams: async (productId?: Id, signal?: AbortSignal) =>
    listOf<Team>(await http.get("/teams", { product_id: productId }, signal)),
  createTeam: (input: TeamInput) => http.post<Team>("/teams", input),
  addMember: (teamId: Id, member: Member) => http.post<Member>(`/teams/${seg(teamId)}/members`, member),
  removeMember: (teamId: Id, subject: string) => http.del<unknown>(`/teams/${seg(teamId)}/members/${seg(subject)}`),

  cards: async (filters: CardFilters = {}, signal?: AbortSignal) =>
    listOf<CardSummary>(
      await http.get(
        "/cards",
        {
          stage: filters.stage,
          product_id: filters.product_id,
          team_id: filters.team_id,
          mine: filters.mine ? 1 : undefined,
        },
        signal,
      ),
    ),
  createCard: (input: NewCardInput) => http.post<Card>("/cards", input),
  card: (key: string, signal?: AbortSignal) => http.get<Card>(`/cards/${seg(key)}`, undefined, signal),
  cardAction: (key: string, input: CardActionInput) => http.post<Card>(`/cards/${seg(key)}/actions`, input),
  /** Answers the updated card. */
  comment: (key: string, body: string) => http.post<Card>(`/cards/${seg(key)}/comments`, { body }),

  /** `{data, unread}`: the latest notifications plus the unread count. */
  notifications: async (signal?: AbortSignal) => {
    const body = await http.get<{ unread?: number }>("/notifications", undefined, signal);
    const items = listOf<Notification>(body);
    return { items, unread: typeof body?.unread === "number" ? body.unread : items.filter((n) => !n.read).length };
  },
  markRead: (id: Id) => http.post<unknown>(`/notifications/${seg(id)}/read`),
  markAllRead: () => http.post<unknown>("/notifications/read-all"),

  agents: async (teamId?: Id, signal?: AbortSignal) =>
    listOf<Agent>(await http.get("/agents", { team_id: teamId }, signal)),
  createAgent: (input: AgentInput) => http.post<Agent>("/agents", input),
  updateAgent: (id: Id, input: AgentFields) => http.patch<Agent>(`/agents/${seg(id)}`, input),
  runAgent: (id: Id, input: string) => http.post<Run>(`/agents/${seg(id)}/run`, { input }),

  runs: async (filters: { agent_id?: Id; card_key?: string; heartbeat_id?: Id }, signal?: AbortSignal) =>
    listOf<Run>(await http.get("/runs", { ...filters }, signal)),

  heartbeats: async (signal?: AbortSignal) => listOf<Heartbeat>(await http.get("/heartbeats", undefined, signal)),
  createHeartbeat: (input: HeartbeatInput) => http.post<Heartbeat>("/heartbeats", input),
  updateHeartbeat: (id: Id, input: HeartbeatFields) => http.patch<Heartbeat>(`/heartbeats/${seg(id)}`, input),
  runHeartbeat: (id: Id) => http.post<Run>(`/heartbeats/${seg(id)}/run`),

  connectors: async (signal?: AbortSignal) => listOf<Connector>(await http.get("/connectors", undefined, signal)),
  /** v2: connectors published to my teams, with whether I already have a key. */
  connectorCatalog: async (signal?: AbortSignal) =>
    listOf<CatalogConnector>(await http.get("/connectors/catalog", undefined, signal)),
  createConnector: (input: ConnectorInput) => http.post<Connector>("/connectors", input),
  connector: (id: Id, signal?: AbortSignal) => http.get<Connector>(`/connectors/${seg(id)}`, undefined, signal),
  discoverConnector: (id: Id) => http.post<Connector>(`/connectors/${seg(id)}/discover`, {}),
  /** A new `base_url` drops the stored keys (they were given for the old host). */
  updateConnector: (id: Id, input: { name?: string; base_url?: string; docs?: string }) => http.patch<Connector>(`/connectors/${seg(id)}`, input),
  deleteConnector: (id: Id) => http.del<unknown>(`/connectors/${seg(id)}`),
  putCredential: (id: Id, scope: "user" | "team", value: string) =>
    http.put<unknown>(`/connectors/${seg(id)}/credential`, { scope, value }),
  deleteCredential: (id: Id, scope: "user" | "team") => http.del<unknown>(`/connectors/${seg(id)}/credential`, { scope }),
  callConnector: (id: Id, input: ConnectorCallInput) => http.post<ConnectorCall>(`/connectors/${seg(id)}/call`, input),
  connectorCalls: async (id: Id, signal?: AbortSignal) =>
    listOf<ConnectorCall>(await http.get(`/connectors/${seg(id)}/calls`, undefined, signal)),
  approveCall: (id: Id) => http.post<ConnectorCall>(`/connector-calls/${seg(id)}/approve`),
  rejectCall: (id: Id) => http.post<ConnectorCall>(`/connector-calls/${seg(id)}/reject`),
};
