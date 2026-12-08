"""Who may do what in identity and organization."""

from __future__ import annotations

from kubbiai.platform.shared.domain.policy import Policy


class IdentityPolicy(Policy):
    rules = {
        # Products and teams of the whole organization: admins only.
        "team.create": lambda actor, _team: actor.admin,
        # Slack workspace and Google Chat of the organization (Integrações): admins only.
        "org.contact.manage": lambda actor, _none: actor.admin,
        # Members, roles and join requests of a team: its tech lead, or an admin.
        "team.manage": lambda actor, team: actor.leads(team["id"]),
        "join.decide": lambda actor, request: actor.leads(request["team_id"]),
        # Who is in a team is visible to its members and to admins.
        "team.members.view": lambda actor, team: actor.admin or actor.member_of(team["id"]),
    }


policy = IdentityPolicy()
