"""Who may see and change what in the work context."""

from __future__ import annotations

from kubbiai.platform.shared.domain.policy import Policy
from kubbiai.platform.work.domain.actions import CardState, allowed_actions


def _act(action):
    return lambda actor, card: action in allowed_actions(actor, card)


def _sees(actor, item) -> bool:
    return actor.admin or item["requester"] == actor.subject or actor.member_of(item["team_id"])


def _view_visible(actor, view) -> bool:
    if view["scope"] == "private":
        return view["owner"] == actor.subject
    if view["scope"] == "team":
        return actor.admin or actor.member_of(view["team_id"])
    return True


def _view_editable(actor, view) -> bool:
    if view["scope"] == "private":
        return view["owner"] == actor.subject
    if view["scope"] == "team":
        return actor.leads(view["team_id"]) or (
            view["owner"] == actor.subject and actor.member_of(view["team_id"])
        )
    return actor.admin


class WorkPolicy(Policy):
    rules = {
        # Admins see every card; others the cards they asked for and those of their teams.
        "card.view": _sees,
        "item.view": _sees,
        # Editing fields: the team, the reporter, an admin.
        "item.edit": lambda actor, item: (
            actor.admin or item["requester"] == actor.subject or actor.member_of(item["team_id"])
        ),
        "comment.edit": lambda actor, comment: comment["author"] == actor.subject,
        "comment.delete": lambda actor, comment: actor.admin or comment["author"] == actor.subject,
        "view.see": _view_visible,
        "view.edit": _view_editable,
        # Organization types and fields: admins; a team's flow, fields and key prefix: its tech lead.
        "config.organization": lambda actor, _target: actor.admin,
        "config.team": lambda actor, team_id: actor.leads(team_id),
        # Anyone authenticated may write a requirement.
        "card.create": lambda actor, _card: True,
        # A product belongs to a team: its tech lead (or an admin) creates it.
        "product.create": lambda actor, team: actor.leads(team["id"]),
        **{
            f"card.{action}": _act(action)
            for action in (
                "approve_spec",
                "request_changes",
                "run_execution",
                "approve_plan",
                "set_pr",
                "record_check",
                "record_dev_evidence",
                "approve_release",
                "reject",
                "retry",
            )
        },
    }


policy = WorkPolicy()

__all__ = ["CardState", "WorkPolicy", "policy"]
