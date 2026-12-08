"""Who may manage and run agents and heartbeats."""

from __future__ import annotations

from kubbiai.platform.shared.domain.policy import Policy


class AutomationPolicy(Policy):
    rules = {
        "agent.view": lambda actor, agent: actor.admin or actor.member_of(agent["team_id"]),
        "agent.manage": lambda actor, agent: actor.leads(agent["team_id"]),
        # A manual run reads connectors with the caller's own credentials: team members only.
        "agent.run": lambda actor, agent: actor.member_of(agent["team_id"]),
        "heartbeat.view": lambda actor, heartbeat: actor.admin or actor.member_of(heartbeat["team_id"]),
        # A heartbeat runs with its creator's credentials, so the creator must belong to the team.
        "heartbeat.create": lambda actor, agent: actor.member_of(agent["team_id"]),
        "heartbeat.manage": lambda actor, heartbeat: (
            heartbeat["created_by"] == actor.subject or actor.leads(heartbeat["team_id"])
        ),
        "run.view_manual": lambda actor, run: actor.admin or run["requested_by"] == actor.subject,
    }


policy = AutomationPolicy()
