import { RelativeTime } from "../../components/RelativeTime";
import { GitFork, X } from "lucide-react";
import { Link } from "react-router-dom";
import type { OrgPerson, OrgTeam, OrgUnit } from "../../api/types";
import { ContactButtons } from "../../components/ContactButtons";
import { Avatar } from "../../components/Person";
import { LoadingRows } from "../../components/QueryState";
import { StageGlyph } from "../../components/StatusGlyph";
import { Badge } from "../../components/ui/badge";
import { IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { roleLabel, stageName } from "../../lib/labels";
import { useCards } from "../../lib/queries";
import { isInvited, peopleOf, personKey, teamSlug, unitKey, unitLabel } from "./data";

interface Entry {
  person: OrgPerson;
  team: OrgTeam;
}

/** Side panel for a person in the org chart: teams, roles and the cards they take part in. */
export function PersonPeek({ entry, units, onClose }: { entry: Entry | undefined; units: OrgUnit[]; onClose: () => void }) {
  const { tr } = useI18n();
  return (
    <Dialog open={Boolean(entry)} onClose={onClose} variant="peek" label={entry ? entry.person.display_name : tr("Person", "Pessoa")} header={<span className="hidden" />} bodyClassName="p-0">
      {entry && <Body entry={entry} units={units} onClose={onClose} />}
    </Dialog>
  );
}

function Body({ entry, units, onClose }: { entry: Entry; units: OrgUnit[]; onClose: () => void }) {
  const { t, tr } = useI18n();
  const { stages } = useSession();
  const { person } = entry;
  const key = personKey(person);
  const invited = isInvited(person);
  const login = person.github_login ?? person.login;
  const memberships = units.flatMap((unit) =>
    unit.teams.flatMap((team) => peopleOf(team).filter((p) => personKey(p) === key).map((p) => ({ unit, team, role: p.role }))),
  );
  const cards = useCards({});
  const involved = (cards.data ?? []).filter(
    (card) => Boolean(person.subject) && card.requester === person.subject,
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-11 shrink-0 items-center justify-end border-b border-border-soft px-3">
        <IconButton label={t("common.close")} shortcut="Esc" onClick={onClose}>
          <X className="size-4" aria-hidden="true" />
        </IconButton>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
        <div className="flex items-center gap-4">
          <Avatar name={person.display_name} subject={person.subject} src={person.avatar_url} size={64} invited={invited} decorative />
          <div className="min-w-0">
            <h2 className="truncate text-xl font-black">{person.display_name}</h2>
            {login && (
              <p className="flex items-center gap-1 font-mono text-xs text-muted">
                <GitFork className="size-3" aria-hidden="true" />@{login}
              </p>
            )}
            {invited && (
              <p className="mt-1 text-xs text-muted">
                <Badge tone="outline">{tr("invited", "convidado")}</Badge> {tr("is on GitHub and has not signed in to the platform yet.", "está no GitHub e ainda não entrou na plataforma.")}
              </p>
            )}
          </div>
        </div>
        <ContactButtons className="mt-4" subject={person.subject} name={person.display_name} contact={person.contact} invited={invited} />

        <h3 className="mt-6 mb-1.5 text-sm font-extrabold text-fg">{tr("Teams & roles", "Times e papéis")}</h3>
        <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
          {memberships.map(({ unit, team, role }) => (
            <li key={`${unitKey(unit)}-${String(team.id)}`} className="flex h-10 items-center gap-2.5 px-3 text-[13px]">
              <span className="min-w-0 flex-1 truncate font-bold">{team.name}</span>
              <span className="truncate font-mono text-xs text-subtle">{teamSlug(team) && unit.org ? `${unit.org}/${teamSlug(team)}` : unitLabel(unit)}</span>
              <Badge tone={role === "tech_lead" || role === "po" ? "yellow" : "gray"}>{roleLabel(role)}</Badge>
            </li>
          ))}
        </ul>

        <h3 className="mt-6 mb-1.5 text-sm font-extrabold text-fg">{tr("Items involved in", "Cards em que participa")}</h3>
        {!person.subject ? (
          <p className="text-[13px] text-subtle">{tr("Appear once this person signs in to the platform.", "Aparecem quando a pessoa entrar na plataforma.")}</p>
        ) : cards.data === undefined ? (
          <LoadingRows rows={3} />
        ) : involved.length === 0 ? (
          <p className="text-[13px] text-subtle">{tr("No items yet.", "Nenhum card ainda.")}</p>
        ) : (
          <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
            {involved.slice(0, 20).map((card) => (
              <li key={card.key}>
                <Link to={`/itens/${encodeURIComponent(card.key)}`} className="flex h-9 items-center gap-2.5 px-3 text-[13px] hover:bg-hover">
                  <StageGlyph stage={card.stage} size="sm" title={stageName(card.stage, stages)} />
                  <span className="w-16 shrink-0 font-mono text-xs text-muted">{card.key}</span>
                  <span className="min-w-0 flex-1 truncate font-semibold">{card.title}</span>
                  <RelativeTime value={card.updated_at} />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
