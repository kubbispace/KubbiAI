import { createContext, type ReactNode, useContext, useMemo } from "react";
import type { Id, Me, PersonContact, Product, Role, Stage, Team } from "../api/types";
import { Button } from "../components/ui/button";
import { tr as translate, useI18n } from "../i18n";
import { messageOf } from "../lib/errors";
import { DEFAULT_STAGES } from "../lib/labels";
import { useMe, usePipeline, useProducts, useTeams } from "../lib/queries";

export const sameId = (a: Id | null | undefined, b: Id | null | undefined) =>
  a !== null && a !== undefined && b !== null && b !== undefined && String(a) === String(b);

interface SessionValue {
  me: Me;
  /** Display name: profile name when set, else the gateway name. */
  myName: string;
  stages: Stage[];
  teams: Team[];
  products: Product[];
  roleIn: (teamId: Id | null | undefined) => Role | null;
  canManageTeam: (teamId: Id | null | undefined) => boolean;
  managedTeams: Team[];
  myTeams: Team[];
  teamById: (id: Id | null | undefined) => Team | undefined;
  productById: (id: Id | null | undefined) => Product | undefined;
  nameOf: (subject: string) => string;
  /** Photo URL known for a subject (me, team members), if any. */
  avatarOf: (subject: string | null | undefined) => string | null;
  /** True for GitHub members who have not signed in yet. */
  invitedOf: (subject: string | null | undefined) => boolean;
  /** Slack / Google Chat contact known for a subject (team members, me), if any. */
  contactOf: (subject: string | null | undefined) => PersonContact | null;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const { locale, t, tr } = useI18n();
  const me = useMe();
  const pipeline = usePipeline();
  const teams = useTeams();
  const products = useProducts();

  const value = useMemo<SessionValue | null>(() => {
    if (!me.data) return null;
    const who = me.data;
    const teamList = teams.data ?? [];
    const roleIn = (id: Id | null | undefined): Role | null =>
      who.memberships.find((membership) => sameId(membership.team_id, id))?.role ?? null;
    const canManageTeam = (id: Id | null | undefined) => who.admin || roleIn(id) === "tech_lead";
    const names = new Map<string, string>();
    const avatars = new Map<string, string>();
    const contacts = new Map<string, PersonContact>();
    const invited = new Set<string>();
    for (const team of teamList)
      for (const member of team.members ?? []) {
        names.set(member.subject, member.display_name);
        if (member.avatar_url) avatars.set(member.subject, member.avatar_url);
        if (member.contact) contacts.set(member.subject, member.contact);
        if (member.status === "convidado") invited.add(member.subject);
      }
    const myName = who.display_name || who.name;
    names.set(who.subject, myName);
    if (who.avatar_url) avatars.set(who.subject, who.avatar_url);
    return {
      me: who,
      myName,
      stages: pipeline.data?.stages?.length ? pipeline.data.stages : DEFAULT_STAGES,
      teams: teamList,
      products: products.data ?? [],
      roleIn,
      canManageTeam,
      managedTeams: teamList.filter((team) => canManageTeam(team.id)),
      myTeams: teamList.filter((team) => roleIn(team.id) !== null),
      teamById: (id) => teamList.find((team) => sameId(team.id, id)),
      productById: (id) => (products.data ?? []).find((product) => sameId(product.id, id)),
      nameOf: (subject) => (subject.startsWith("agent:") ? translate("Team AI", "IA do time", locale) : (names.get(subject) ?? subject)),
      avatarOf: (subject) => (subject ? (avatars.get(subject) ?? null) : null),
      invitedOf: (subject) => Boolean(subject && invited.has(subject)),
      contactOf: (subject) => (!subject ? null : subject === who.subject && who.contact ? who.contact : (contacts.get(subject) ?? null)),
    };
  }, [me.data, pipeline.data, teams.data, products.data, locale]);

  if (me.error && !me.data) {
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <div className="max-w-sm space-y-3 text-center">
          <p className="text-lg font-extrabold">{tr("Could not open the platform", "Não foi possível abrir a plataforma")}</p>
          <p className="text-sm text-muted">{messageOf(me.error)}</p>
          <Button variant="solid" onClick={() => void me.refetch()}>
            {t("common.retry")}
          </Button>
        </div>
      </main>
    );
  }
  if (!value) {
    return (
      <main className="grid min-h-dvh place-items-center" aria-busy="true">
        <span className="font-extrabold text-muted">
          Kubbi<span className="text-primary">AI</span>
        </span>
      </main>
    );
  }
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession outside SessionProvider");
  return value;
}
