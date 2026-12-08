"""What each role may do on a card, in which stage. The server checks this table on every action."""

from __future__ import annotations

from dataclasses import dataclass, replace

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden
from kubbiai.platform.shared.domain.roles import EXECUTORS, REVIEWERS
from kubbiai.platform.work.domain.stages import AI_STAGES, TERMINAL

ACTION_STAGES = {
    "approve_spec": ("revisao",),
    "request_changes": ("revisao",),
    "run_execution": ("execucao",),
    "approve_plan": ("execucao",),
    "set_pr": ("execucao", "quality_gate"),
    "record_check": ("execucao", "quality_gate"),
    "record_dev_evidence": ("dev",),
    "approve_release": ("aprovacao",),
    "retry": tuple(AI_STAGES),
}
# With a GitHub repository these come from webhooks only.
MANUAL_ONLY = ("set_pr", "record_check", "record_dev_evidence")
# Actions that wait on the person; reject is always available to reviewers and is not a pending task.
PENDING = frozenset(set(ACTION_STAGES))


@dataclass(frozen=True)
class CardState:
    """A card as the action table sees it."""

    stage: str
    team_id: int | None
    requester: str
    active_run: bool = False
    failed_run: bool = False
    github: bool = False
    # docs/task-workspaces.md: a plan version nobody approved yet, and an AI that can write the code.
    plan_pending: bool = False
    code_agent: bool = False


def allowed_actions(actor: Actor, card: CardState) -> list[str]:
    role = actor.role(card.team_id)
    reviewer, executor = role in REVIEWERS, role in EXECUTORS
    stage = card.stage
    result = []
    if stage == "revisao" and reviewer and not card.active_run:
        # While the AI rewrites the spec in the conversation nobody approves a moving text (ADR 0008).
        result += ["approve_spec", "request_changes"]
    if stage == "execucao" and executor and not card.active_run:
        result.append("run_execution")
    if (
        stage == "execucao"
        and (executor or role == "tech_lead")
        and not card.active_run
        and card.github
        and card.plan_pending
        and card.code_agent
    ):
        # The team's engineers or its tech lead approve; it authorizes the AI's pushes to its branch
        # for this plan version (docs/task-workspaces.md §6).
        result.append("approve_plan")
    if stage in ("execucao", "quality_gate") and executor:
        result += ["set_pr", "record_check"]
    if stage == "dev" and executor:
        result.append("record_dev_evidence")
    if stage == "aprovacao" and reviewer:
        result.append("approve_release")
    if stage in AI_STAGES and card.failed_run and not card.active_run:
        # Execution: whoever may approve the plan may retry its failed turn (the tech lead too).
        may_retry = (
            reviewer or actor.admin or card.requester == actor.subject
            if stage == "refinamento"
            else executor or (stage == "execucao" and role == "tech_lead")
        )
        if may_retry:
            result.append("retry")
    if stage not in TERMINAL and (reviewer or actor.admin):
        result.append("reject")
    return [a for a in result if not (card.github and a in MANUAL_ONLY)]


def check_action(actor: Actor, card: CardState, action: str):
    """Raises the error the API answers when the action is not allowed now."""
    if (
        card.github
        and action in MANUAL_ONLY
        and action in allowed_actions(actor, replace(card, github=False))
    ):
        # Checks, PR and evidence of a GitHub repository are recorded by GitHub itself.
        raise Conflict("managed_by_github")
    if action in allowed_actions(actor, card):
        return
    if card.active_run and action in allowed_actions(actor, replace(card, active_run=False)):
        raise Conflict("ai_working")
    stages = ACTION_STAGES.get(action)
    wrong_stage = card.stage in TERMINAL if stages is None else card.stage not in stages
    if wrong_stage:
        raise Conflict("invalid_stage")
    raise Forbidden()
