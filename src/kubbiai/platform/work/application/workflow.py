"""Work use cases: create a card, act on it, comment, move it through the gates, products.

Every change is one unit of work: the card row, its audit events and the outbox events (runs to
queue, people to notify) commit together.
"""

from __future__ import annotations

import json

from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid, NotFound
from kubbiai.platform.shared.domain.events import RUN_REQUESTED, DomainEvent, notification
from kubbiai.platform.shared.domain.roles import EXECUTORS, REVIEWERS
from kubbiai.platform.work.application.ports import ActionData, Repositories, Runs, Teams
from kubbiai.platform.work.domain.actions import CardState, allowed_actions, check_action
from kubbiai.platform.work.domain.conversation import TurnInput
from kubbiai.platform.work.domain.gates import dev_gate, gate_waiting, quality_gate_passed
from kubbiai.platform.work.domain.policy import policy
from kubbiai.platform.work.domain.spec import validate_spec
from kubbiai.platform.work.domain.stages import AI_STAGES, REQUIRED_CHECKS, expected_stage


class Workflow:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, outbox: Outbox, data: ActionData):
        self.uow, self.repo, self.audit, self.outbox, self.data = uow, repo, audit, outbox, data
        # Ports to other contexts, set by the composition root.
        self.items = None  # ItemService: the team status and history that follow each stage move
        self.collaboration = None  # comments of the `/cards` facade
        self.conversation = None  # the item's conversation with its AI (ADR 0008)
        self.reactions = None  # WorkReactions: what a turn wrote, applied by stage (ADR 0008)
        self.teams: Teams | None = None
        self.repositories: Repositories | None = None
        self.runs: Runs | None = None
        # Can the AI write a plan's code now (a cluster runner serves task workspaces)?
        self.code_agent = lambda: False

    # Queries -----------------------------------------------------------------------------

    def visible_card(self, actor: Actor, key: str) -> dict:
        card = self.repo.card_by_key(key)
        # Someone else's card answers like a missing one: its existence is not disclosed.
        if card is None or not policy.can(actor, "card.view", card):
            raise NotFound("card_not_found")
        return card

    def github(self, card: dict) -> bool:
        return self.repositories.managed(card.get("repo")) is not None

    def state(self, card: dict) -> CardState:
        kind = AI_STAGES.get(card["stage"])
        active, failed = self.runs.run_state(card["id"], kind) if kind else (False, False)
        if not active and card["stage"] == "revisao":
            # The AI revising the spec in the conversation (ADR 0008): nobody approves a moving text.
            active = self.runs.active_turn(card["id"]) is not None
        plan_pending = code_agent = False
        if card["stage"] == "execucao":
            # The plan's code (docs/task-workspaces.md) is part of the stage's AI work.
            active, failed = self._execution_runs(card["id"])
            plan = self.repo.latest_artifact(card["id"], "plan")
            plan_pending = plan is not None and plan["version"] != card.get("plan_approved_version")
            code_agent = plan_pending and self.code_agent()
            # A code turn stopped or failed for the approved plan resumes with Retry.
            failed = failed or (not plan_pending and self.code_to_resume(card) is not None)
        return CardState(
            card["stage"],
            card["team_id"],
            card["requester"],
            active,
            failed,
            self.github(card),
            plan_pending,
            code_agent,
        )

    def code_to_resume(self, card: dict) -> dict | None:
        """The last code turn of the approved plan when it did not finish (stopped or failed): Retry
        runs it again instead of rewriting the plan."""
        if card["stage"] != "execucao" or not card.get("plan_approved_version"):
            return None
        code = [r for r in self.runs.card_runs(card["id"]) if r["kind"] == "implementation"]
        return code[0] if code and code[0]["status"] in ("failed", "cancelled") else None

    def _execution_runs(self, card_id: int) -> tuple[bool, bool]:
        """Active and failed for the execution stage: the plan's turns and the code's, newest first."""
        found = [r for r in self.runs.card_runs(card_id) if r["kind"] in ("execution", "implementation")]
        active = any(r["status"] in ("queued", "running") for r in found)
        return active, bool(found) and found[0]["status"] == "failed"

    def plan_approval(self, card_id: int) -> dict | None:
        """The approval in force: the latest plan version, approved by a person (None otherwise)."""
        card = self.repo.card(card_id)
        plan = self.repo.latest_artifact(card_id, "plan") if card else None
        if plan is None or card.get("plan_approved_version") != plan["version"]:
            return None
        return {"version": plan["version"], "approved_by": card.get("plan_approved_by")}

    def actions_for(self, actor: Actor, card: dict) -> list[str]:
        return allowed_actions(actor, self.state(card))

    def reviewers(self, card) -> list[str]:
        return self.teams.team_subjects(card["team_id"], REVIEWERS)

    def executors(self, card) -> list[str]:
        return self.teams.team_subjects(card["team_id"], EXECUTORS)

    def notify(self, tx, subjects, card, title, body, *, skip=None, actor=None):
        self.outbox.publish(
            tx,
            notification(
                subjects, title, body, card_id=card["id"], card_key=card["key"], skip=skip, actor=actor
            ),
        )

    def request_run(self, tx, card, kind, requested_by, input_text="", model_choice=None, *, card_stage=None):
        """`card_stage`: the item stage the turn answers in (ADR 0008); by default its kind's stage."""
        self.outbox.publish(
            tx,
            DomainEvent(
                RUN_REQUESTED,
                {
                    "card_id": card["id"],
                    "card_key": card["key"],
                    "team_id": card["team_id"],
                    "kind": kind,
                    "stage": expected_stage(kind),
                    "card_stage": card_stage or expected_stage(kind),
                    "requested_by": requested_by,
                    "input": input_text or f"{kind} de {card['key']}",
                    # The model asked for this run (triage), already checked against the policy.
                    **({"model_choice": model_choice} if model_choice else {}),
                },
            ),
        )

    def add_artifact(self, tx, card, kind, content, author, run_id: int | None = None) -> int:
        version = self.repo.add_artifact(tx, card["id"], kind, content, author, run_id)
        self.audit.record(
            tx, author, "artifact_added", {"kind": kind, "version": version}, card_id=card["id"]
        )
        return version

    def move(self, tx, card, to_stage, actor, detail="", *, status=None, **values):
        """Stage moves come from gates and actions only; the team status follows (journaled)."""
        previous = card["stage"]
        self.repo.move(tx, card, to_stage, detail, **values)
        self.audit.record(tx, actor, "stage_changed", {"from": previous, "to": to_stage}, card_id=card["id"])
        self.items.follow_stage(tx, card, previous, actor, status)

    def enter(self, tx, card, actor: str, model_choice: dict | None = None):
        """An item of a pipeline type enters the pipeline: refinement by the AI starts."""
        before = {"pipeline": bool(card.get("pipeline"))}
        self.items.repo.update_item(tx, card, {"pipeline": True})
        self.items.record(tx, card["id"], before, {"pipeline": True}, actor, "ui")
        self.move(tx, card, "refinamento", actor, "AI refinement in progress.")
        self.request_run(tx, card, "refinement", actor, model_choice=model_choice)

    def reject(self, actor: Actor, key: str, comment: str | None, *, status: str | None = None):
        """The pipeline's reject asked through a status (Rejeitada, Cancelado)."""
        card = self.visible_card(actor, key)
        check_action(actor, self.state(card), "reject")
        with self.uow.begin() as tx:
            if comment:
                self.audit.record(
                    tx, actor.subject, "comment", {"body": comment, "action": "reject"}, card_id=card["id"]
                )
            self._reject(tx, actor, card, comment, None, status=status)

    # Cards -------------------------------------------------------------------------------

    def create_card(self, actor: Actor, title: str, requirement: str, product_id, team_id, repo) -> dict:
        """`/cards`: a story that enters the pipeline at once (the AI refinement starts)."""
        body = {
            "type": "story",
            "title": title,
            "description_md": requirement,
            "product_id": product_id,
            "team_id": team_id,
            "repo": repo,
            "pipeline": True,
        }
        return self.items.create(actor, body, source="api")

    def comment(self, actor: Actor, key: str, body: str):
        """`/cards/{key}/comments`: a v3 comment; the team's reviewers hear of it too."""
        card = self.visible_card(actor, key)
        self.collaboration.add_comment(actor, key, body, also=self.reviewers(card))

    def act(self, actor: Actor, key: str, action: str, comment: str | None, data) -> None:
        card = self.visible_card(actor, key)
        check_action(actor, self.state(card), action)
        handler = getattr(self, "_" + action)
        with self.uow.begin() as tx:
            if comment:
                self.audit.record(
                    tx, actor.subject, "comment", {"body": comment, "action": action}, card_id=card["id"]
                )
            handler(tx, actor, card, comment, data)

    def _approve_spec(self, tx, actor, card, comment, data):
        spec = self.repo.latest_artifact(card["id"], "spec", tx)
        seen = (data or {}).get("version")
        if isinstance(seen, int) and spec is not None and seen != spec["version"]:
            # The AI wrote a newer version while the person read this one (ADR 0008).
            raise Conflict("spec_outdated")
        self.audit.record(
            tx,
            actor.subject,
            "spec_approved",
            {"version": spec["version"] if spec else None},
            card_id=card["id"],
        )
        self.move(tx, card, "execucao", actor.subject, "Team AI execution in progress.")
        self.notify(
            tx,
            self.executors(card),
            card,
            f"{card['key']}: spec approved",
            "Team AI is preparing the execution plan.",
            skip=actor.subject,
        )
        self.request_run(tx, card, "execution", actor.subject)

    def _request_changes(self, tx, actor, card, comment, data):
        if not comment:
            raise Invalid("comment_required")
        self.audit.record(tx, actor.subject, "changes_requested", {"comment": comment}, card_id=card["id"])
        self.move(tx, card, "refinamento", actor.subject, "Changes requested; AI refinement in progress.")
        self.notify(
            tx,
            [card["requester"]],
            card,
            f"{card['key']}: changes requested on spec",
            comment[:500],
            skip=actor.subject,
        )
        # The request for changes is also a message of the item's conversation (ADR 0008).
        message_id = self.conversation.record_review_comment(tx, card, actor.subject, comment)
        self.request_run(
            tx, card, "refinement", actor.subject, TurnInput((message_id,), "refinamento").encode()
        )

    def _run_execution(self, tx, actor, card, comment, data):
        self.repo.touch(tx, card, status_detail="Team AI execution in progress.")
        self.request_run(tx, card, "execution", actor.subject)

    def _approve_plan(self, tx, actor, card, comment, data):
        """docs/task-workspaces.md §6: the approval of this plan version authorizes the AI's pushes
        to the item's `kubbi/` branch; a new version needs a new approval."""
        plan = self.repo.latest_artifact(card["id"], "plan", tx)
        if plan is None:
            raise Conflict("no_plan")
        seen = (data or {}).get("version")
        if isinstance(seen, int) and seen != plan["version"]:
            raise Conflict("plan_outdated")
        self.repo.touch(
            tx,
            card,
            plan_approved_version=plan["version"],
            plan_approved_by=actor.subject,
            status_detail="Plan approved; the AI is writing the code.",
        )
        self.audit.record(
            tx, actor.subject, "plan_approved", {"version": plan["version"]}, card_id=card["id"]
        )
        self.notify(
            tx,
            self.executors(card),
            card,
            f"{card['key']}: plan approved",
            "The AI is writing the code; it opens a draft pull request when done.",
            skip=actor.subject,
        )
        self.request_run(
            tx,
            card,
            "implementation",
            actor.subject,
            json.dumps({"messages": [], "card_stage": "execucao", "plan_version": plan["version"]}),
            card_stage="execucao",
        )

    def _retry(self, tx, actor, card, comment, data):
        kind = AI_STAGES[card["stage"]]
        previous = [r for r in self.runs.card_runs(card["id"]) if r["kind"] in (kind, "implementation")]
        if (previous and previous[0]["kind"] == "implementation") or self.code_to_resume(card):
            # The code's turn failed (no runner, checks, publishing) or was stopped, even with a
            # conversation turn since: it runs again for the same approved plan.
            kind = "implementation"
        previous = [r for r in previous if r["kind"] == kind]
        self.audit.record(tx, actor.subject, "retry", {"kind": kind}, card_id=card["id"])
        self.repo.touch(tx, card, status_detail="AI retry in progress.")
        self.request_run(
            tx, card, kind, actor.subject, previous[0]["input"] if previous else "", card_stage=card["stage"]
        )

    def _set_pr(self, tx, actor, card, comment, data):
        url = self.data.pull_request(data)
        self.repo.touch(tx, card, pr_url=url)
        self.audit.record(tx, actor.subject, "pr_set", {"pr_url": url}, card_id=card["id"])
        self.advance(tx, card, actor.subject)

    def _record_check(self, tx, actor, card, comment, data):
        check = self.data.check(data)
        self.repo.put_check(
            tx, card["id"], check["name"], check["status"], check.get("url"), check.get("summary")
        )
        self.repo.touch(tx, card)
        self.audit.record(
            tx,
            actor.subject,
            "check_recorded",
            {"name": check["name"], "status": check["status"]},
            card_id=card["id"],
        )
        if check["status"] == "fail":
            self.audit.record(
                tx,
                actor.subject,
                "ci_failed",
                {"name": check["name"], "summary": check.get("summary")},
                card_id=card["id"],
            )
            self.repo.touch(tx, card, status_detail=f"Check {check['name']} failed.")
            self.notify(
                tx,
                self.executors(card),
                card,
                f"{card['key']}: check {check['name']} failed",
                check.get("summary") or "Fix the issue and re-record the check.",
                skip=actor.subject,
            )
        self.advance(tx, card, actor.subject)

    def _record_dev_evidence(self, tx, actor, card, comment, data):
        evidence = self.data.evidence(data)
        spec = self.repo.latest_artifact(card["id"], "spec", tx)
        criteria = validate_spec(spec["content"]).criteria if spec else []
        known = {criterion.id for criterion in criteria}
        unknown = [r["criterion"] for r in evidence["results"] if r["criterion"] not in known]
        if unknown:
            raise Invalid("unknown_criterion:" + unknown[0])
        self.add_artifact(tx, card, "dev_evidence", json.dumps(evidence, ensure_ascii=False), actor.subject)
        self.evidence_gate(tx, card, criteria, evidence, actor.subject)

    def evidence_gate(self, tx, card, criteria, evidence, actor, *, by_github=False):
        passed, open_items = dev_gate(criteria, evidence)
        if not passed:
            self.audit.record(tx, actor, "dev_failed", {"open": open_items}, card_id=card["id"])
            self.repo.touch(tx, card, status_detail="Pending dev criteria: " + ", ".join(open_items)[:250])
            return
        self.move(tx, card, "aprovacao", actor, "Dev green; awaiting production approval.")
        body = (
            "Dev verification passed. Approve for production release."
            if by_github
            else "All dev acceptance criteria passed. Approve for production release."
        )
        self.notify(tx, self.reviewers(card), card, f"{card['key']}: ready to approve", body, skip=actor)

    def _approve_release(self, tx, actor, card, comment, data):
        self.audit.record(tx, actor.subject, "release_approved", {}, card_id=card["id"])
        if self.github(card) and not any(p["merged"] for p in self.repositories.pull_requests(card["id"])):
            # With GitHub, the merge of the PR concludes the approved card.
            self.repo.touch(tx, card, release_approved=True, status_detail="Approved; awaiting PR merge.")
            return
        self.repo.touch(tx, card, release_approved=True)
        self.move(tx, card, "concluido", actor.subject, "Approved for production.")
        self.notify(
            tx, [card["requester"]], card, f"{card['key']}: completed", card["title"], skip=actor.subject
        )

    def _reject(self, tx, actor, card, comment, data, *, status=None):
        if not comment:
            raise Invalid("comment_required")
        self.audit.record(tx, actor.subject, "rejected", {"comment": comment}, card_id=card["id"])
        self.move(tx, card, "cancelado", actor.subject, "Rejected: " + comment[:250], status=status)
        self.notify(
            tx, [card["requester"]], card, f"{card['key']}: rejected", comment[:500], skip=actor.subject
        )

    # Gates -------------------------------------------------------------------------------

    def gate_inputs(self, tx, card) -> tuple:
        product = self.repo.product(card["product_id"]) if card.get("product_id") else None
        return (
            self.repositories.pull_requests(card["id"]),
            self.repo.checks(card["id"], tx),
            product["dev_workflow"] if product else None,
            card.get("dev_deploy_sha"),
        )

    def advance(self, tx, card, actor: str):
        """Applies the automatic gates until one holds the card."""
        github = self.github(card)
        while True:
            if github:
                if card["stage"] == "quality_gate" and gate_waiting(*self.gate_inputs(tx, card)) is None:
                    self.move(
                        tx, card, "dev", actor, "Quality gate green and deployed to dev; awaiting verify-dev."
                    )
                    self.notify(
                        tx,
                        self.executors(card),
                        card,
                        f"{card['key']}: deployed to dev",
                        "All checks green and dev deployment succeeded; awaiting verification.",
                        skip=actor,
                    )
                    continue
                return
            if (
                card["stage"] == "execucao"
                and card.get("pr_url")
                and self.repo.latest_artifact(card["id"], "plan", tx)
            ):
                self.move(tx, card, "quality_gate", actor, "Awaiting tests, sast, and review checks.")
                existing = {check["name"] for check in self.repo.checks(card["id"], tx)}
                for name in REQUIRED_CHECKS:
                    if name not in existing:
                        self.repo.put_check(tx, card["id"], name, "pending")
            elif card["stage"] == "quality_gate" and quality_gate_passed(self.repo.checks(card["id"], tx)):
                self.move(tx, card, "dev", actor, "Quality gate green; awaiting dev evidence.")
                self.notify(
                    tx,
                    self.executors(card),
                    card,
                    f"{card['key']}: quality gate green",
                    "Deploy to dev and record acceptance-criteria evidence.",
                    skip=actor,
                )
            else:
                return

    def explain_gate(self, tx, card):
        if card["stage"] == "quality_gate" and (waiting := gate_waiting(*self.gate_inputs(tx, card))):
            self.repo.touch(tx, card, status_detail=waiting)

    # Products ----------------------------------------------------------------------------

    def create_product(self, actor: Actor, values: dict) -> dict:
        team = self.teams.team(values["team_id"])
        if team is None or team["archived"]:
            raise Invalid("unknown_team")
        policy.require(actor, "product.create", team)
        # A GitHub team's product groups repositories that the team itself has on GitHub.
        if team["source"] == "github" and not set(values["repos"]) <= set(
            self.repositories.team_repo_names(team["id"])
        ):
            raise Invalid("repo_not_in_team")
        with self.uow.begin() as tx:
            product_id = self.repo.add_product(tx, values)
            self.audit.record(
                tx, actor.subject, "product_created", {"product_id": product_id, "key": values["key"]}
            )
        return self.repo.product(product_id)
