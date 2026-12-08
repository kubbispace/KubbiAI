"""Who may see, use and configure connectors and the GitHub integration."""

from __future__ import annotations

from kubbiai.platform.shared.domain.policy import Policy


def _uses(actor, connector) -> bool:
    # Published connectors are in everyone's catalog; each person calls them with their own key.
    return (
        connector["owner"] == actor.subject
        or actor.member_of(connector["team_id"])
        or bool(connector.get("published"))
    )


class IntegrationsPolicy(Policy):
    rules = {
        "connector.view": lambda actor, connector: actor.admin or _uses(actor, connector),
        "connector.use": lambda actor, connector: _uses(actor, connector),
        "connector.manage": lambda actor, connector: (
            actor.admin
            or (
                connector["team_id"] is None
                and not connector.get("published")
                and connector["owner"] == actor.subject
            )
            or (connector["team_id"] is not None and actor.leads(connector["team_id"]))
        ),
        # A team connector is created by the team's tech lead (or an admin).
        "connector.create_for_team": lambda actor, team: actor.leads(team["id"]),
        # Publishing to the whole organization is an admin decision, for connectors without team.
        "connector.publish": lambda actor, body: actor.admin and body["team_id"] is None,
        "credential.team": lambda actor, connector: (
            connector["team_id"] is not None and actor.leads(connector["team_id"])
        ),
        "integration.sync": lambda actor, _installation: actor.admin,
        "integration.install": lambda actor, _installation: actor.admin,
        "repos.view_team": lambda actor, team_id: actor.admin or actor.member_of(team_id),
        # ADR 0009: an alert source opens items in its team: that team's tech lead (or an admin).
        "alert_source.manage": lambda actor, team_id: actor.leads(team_id),
        "alert_source.view": lambda actor, team_id: actor.admin or actor.member_of(team_id),
    }


policy = IntegrationsPolicy()
