import type { Agent, OrgAgent, OrgPerson, OrgTeam, OrgUnit, Run, Team } from "../../api/types";
import { getLocale, tr } from "../../i18n";
import { isActiveRun } from "../../lib/queries";
import type { SourceNode } from "./layout";

const LEADER_ROLES = new Set(["tech_lead", "po"]);
const ROLE_ORDER: Record<string, number> = { tech_lead: 0, po: 1, dev: 2, qa: 3, secops: 4 };

const isRecord = (value: unknown): value is Record<string, unknown> => Boolean(value) && typeof value === "object" && !Array.isArray(value);

/** GET /org may answer an array, `{data}`, `{orgs}` or a single org: accept all of them. */
export function normalizeOrg(raw: unknown): OrgUnit[] {
  if (Array.isArray(raw)) {
    if (raw.every((item) => isRecord(item) && Array.isArray(item.teams))) return raw as OrgUnit[];
    return groupTeams(raw as OrgTeam[]);
  }
  if (!isRecord(raw)) return [];
  if (Array.isArray(raw.orgs)) return normalizeOrg(raw.orgs);
  if (Array.isArray(raw.data)) return normalizeOrg(raw.data);
  if (Array.isArray(raw.teams))
    return [{ org: String(raw.org ?? raw.login ?? raw.name ?? tr("Organization", "Organização")), name: (raw.name as string) ?? null, avatar_url: (raw.avatar_url as string) ?? null, teams: raw.teams as OrgTeam[] }];
  return [];
}

function groupTeams(teams: OrgTeam[]): OrgUnit[] {
  const units = new Map<string, OrgUnit>();
  for (const team of teams) {
    const org = team.github_org ?? (team.source === "manual" ? tr("Teams without GitHub", "Times sem GitHub") : tr("Organization", "Organização"));
    const unit = units.get(org) ?? { org, teams: [] };
    unit.teams.push(team);
    units.set(org, unit);
  }
  return [...units.values()];
}

/** Older gateways without /org: build the same tree from /teams, /agents and /runs. */
export function composeOrg(teams: Team[], agents: Agent[], runs: Run[]): OrgUnit[] {
  return groupTeams(
    teams.map<OrgTeam>((team) => ({
      id: team.id,
      name: team.name,
      github_org: team.github_org,
      slug: team.github_slug,
      source: team.source,
      member_count: team.member_count,
      details_visible: team.members !== undefined,
      description: team.description,
      people: team.members?.map<OrgPerson>((member) => ({
        subject: member.subject,
        display_name: member.display_name,
        role: member.role,
        status: member.status,
        avatar_url: member.avatar_url,
        github_login: member.github_login,
      })),
      agents: agents
        .filter((agent) => String(agent.team_id) === String(team.id))
        .map<OrgAgent>((agent) => {
          const mine = runs.filter((run) => String(run.agent_id) === String(agent.id));
          const last = [...mine].sort((a, b) => String(b.started_at ?? "").localeCompare(String(a.started_at ?? "")))[0];
          return {
            id: agent.id,
            name: agent.name,
            stage: agent.stage,
            purpose: agent.purpose,
            enabled: agent.enabled,
            running: mine.some(isActiveRun),
            last_run: last ? { status: last.status, started_at: last.started_at, finished_at: last.finished_at } : null,
          };
        }),
    })),
  );
}

export const peopleOf = (team: OrgTeam): OrgPerson[] => team.people ?? team.members ?? [];

/** Display label and stable key of an org node (manual teams come with org = null). */
export const unitLabel = (unit: OrgUnit): string => unit.name || unit.org || tr("Manual teams", "Times manuais");
export const unitKey = (unit: OrgUnit): string => (unit.type === "manual" || !unit.org ? "manual" : `${unit.installation_id ?? ""}:${unit.org}`);
export const teamSlug = (team: OrgTeam): string | null => team.slug ?? team.github_slug ?? null;
export const isInvited = (person: OrgPerson): boolean => person.status === "convidado" || Boolean(person.subject?.startsWith("github:"));

export const personKey = (person: OrgPerson): string => person.subject || `gh:${person.login ?? person.github_login ?? person.display_name}`;

export interface OrgIndex {
  tree: SourceNode[];
  orgs: Map<string, OrgUnit>;
  teams: Map<string, OrgTeam>;
  people: Map<string, { person: OrgPerson; team: OrgTeam }>;
  agents: Map<string, { agent: OrgAgent; team: OrgTeam }>;
}

/** Layout tree with stable ids plus lookups from node id back to the data. */
export function indexOrg(units: OrgUnit[]): OrgIndex {
  const index: OrgIndex = { tree: [], orgs: new Map(), teams: new Map(), people: new Map(), agents: new Map() };
  for (const unit of units) {
    const orgId = `org:${unitKey(unit)}`;
    index.orgs.set(orgId, unit);
    const teamNodes: SourceNode[] = [];
    for (const team of unit.teams) {
      const teamId = `team:${String(team.id)}`;
      index.teams.set(teamId, team);
      const people = [...peopleOf(team)].sort(
        (a, b) => (ROLE_ORDER[a.role] ?? 9) - (ROLE_ORDER[b.role] ?? 9) || a.display_name.localeCompare(b.display_name, getLocale()),
      );
      const children: SourceNode[] = people.map((person) => {
        // The same person can sit in several teams: the node id carries the team.
        const id = `person:${String(team.id)}:${personKey(person)}`;
        index.people.set(id, { person, team });
        return { id, kind: LEADER_ROLES.has(person.role) ? "leader" : "member", children: [] };
      });
      for (const agent of team.agents ?? []) {
        const id = `agent:${String(agent.id)}`;
        index.agents.set(id, { agent, team });
        children.push({ id, kind: "agent", children: [] });
      }
      teamNodes.push({ id: teamId, kind: "team", children });
    }
    index.tree.push({ id: orgId, kind: "org", children: teamNodes });
  }
  return index;
}
