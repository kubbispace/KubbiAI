"""How cards react to other contexts' events (outbox): AI runs finished, GitHub PRs, checks,
reviews, deploys, verification and merges. Each reaction commits its effect together with the
"processed" mark of the event, so a replay changes nothing.
"""

from __future__ import annotations

import json

from kubbiai.platform.shared.application.ports import card_topic
from kubbiai.platform.shared.domain.events import PLAN_READY, DomainEvent
from kubbiai.platform.work.application.workflow import Workflow
from kubbiai.platform.work.domain.cards import (
    assignment,
    replace_team_line,
    suggest_team,
    suggested_team_line,
)
from kubbiai.platform.work.domain.gates import merge_rows, review_status, verify_results
from kubbiai.platform.work.domain.spec import validate_spec
from kubbiai.platform.work.domain.stages import expected_stage


class WorkReactions:
    def __init__(self, workflow: Workflow):
        self.flow = workflow
        self.repo, self.audit, self.outbox = workflow.repo, workflow.audit, workflow.outbox

    def _card(self, tx, data):
        return self.repo.card(data["card_id"], tx) if data.get("card_id") is not None else None

    # AI runs -----------------------------------------------------------------------------

    def run_finished(self, event):
        """A turn ended: the conversation applies it by stage and hands the queue on (ADR 0008)."""
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            self.flow.conversation.after_turn(tx, card, data)

    def apply_turn(self, tx, card, data, *, hold: bool):
        """What a successful turn wrote, in the stage it answered in (checked by the caller). `hold`:
        messages wait in the queue, so an execution keeps its plan here until they are read."""
        stage = expected_stage(data["kind"])
        author = f"agent:{data['agent_id']}" if data.get("agent_id") else f"agent:{stage}"
        output, run_id = data["output"], data["run_id"]
        if data["kind"] == "refinement" and output:
            if card["stage"] == "refinamento":
                version = self._spec_ready(tx, card, output, author, run_id)
            else:
                version = self._spec_revised(tx, card, output, author, data)
            self._applied(tx, card, run_id, "spec", version)
        elif data["kind"] == "implementation":
            self._code_pushed(tx, card, data)
        elif data["kind"] == "execution":
            if output:
                version = self.flow.add_artifact(tx, card, "plan", output, author, run_id)
                self._applied(tx, card, run_id, "plan", version)
            if hold:
                self.repo.touch(
                    tx, card, status_detail="Plan ready; AI is reading queued messages before continuing."
                )
                return
            plan = output or (self.repo.latest_artifact(card["id"], "plan", tx) or {}).get("content")
            if plan:
                self._plan_ready(tx, self.repo.card(card["id"], tx), plan, author)

    def turn_failed(self, tx, card, data):
        stage = data.get("card_stage") or expected_stage(data["kind"])
        if data["kind"] == "implementation" and stage == "quality_gate":
            # A follow-up to a review failed: the reviewer's next request (or a person) tries again.
            error = (data.get("error") or "failed")[:300]
            self.audit.record(
                tx, "system", "run_failed", {"run_id": data["run_id"], "error": error}, card_id=card["id"]
            )
            self.repo.touch(tx, card, status_detail=f"AI could not update the pull request ({error[:120]}).")
            self.flow.notify(
                tx, self.flow.executors(card), card, f"{card['key']}: AI did not update the PR", error
            )
            return
        if stage in ("refinamento", "execucao"):
            self._run_failed(tx, card, data, stage)
            return
        error = (data.get("error") or "failed")[:300]
        self.audit.record(
            tx, "system", "run_failed", {"run_id": data["run_id"], "error": error}, card_id=card["id"]
        )
        if card["stage"] == "revisao":
            self.repo.touch(tx, card, status_detail="Spec ready; awaiting team review.")
        if data.get("requested_by"):
            self.flow.notify(tx, [data["requested_by"]], card, f"{card['key']}: AI did not reply", error)

    def _spec_revised(self, tx, card, text, author, data) -> int:
        team = self.flow.teams.team(card["team_id"]) if card["team_id"] else None
        product = self.repo.product(card["product_id"]) if card["product_id"] else None
        version = self.flow.add_artifact(
            tx, card, "spec", replace_team_line(text, team, product), author, data["run_id"]
        )
        self.repo.touch(
            tx, card, status_detail=f"Spec v{version} revised in conversation; awaiting team review."
        )
        self.flow.notify(
            tx,
            self.flow.reviewers(card),
            card,
            f"{card['key']}: spec revised in conversation (v{version})",
            (data.get("note") or card["title"])[:500],
            skip=data.get("requested_by"),
        )
        return version

    def _applied(self, tx, card, run_id, kind, version):
        self.flow.conversation.live.append(
            tx, card_topic(card["id"]), "turn.applied", {"run_id": run_id, "kind": kind, "version": version}
        )

    def _run_failed(self, tx, card, data, expected):
        error = (data.get("error") or "failed")[:300]
        self.audit.record(
            tx, "system", "run_failed", {"run_id": data["run_id"], "error": error}, card_id=card["id"]
        )
        if card["stage"] != expected:
            return
        if error == "interrupted":
            self.repo.touch(tx, card, status_detail="AI run interrupted; click Retry.")
            return
        self.repo.touch(tx, card, status_detail=f"AI failure ({error[:120]}); click Retry.")
        notified = [card["requester"]] if data["kind"] == "refinement" else self.flow.executors(card)
        self.flow.notify(tx, notified, card, f"{card['key']}: AI failure", error)

    def team_catalog(self) -> list[dict]:
        """Teams with their products and repositories, for the refinement to suggest one."""
        products = self.repo.products()
        result = []
        for team in self.flow.teams.teams():
            owned = [p for p in products if p["team_id"] == team["id"]]
            repos = self.flow.repositories.team_repo_names(team["id"])
            result.append(
                {
                    **team,
                    "product": ", ".join(p["name"] for p in owned) or "sem produto",
                    "product_key": ", ".join(p["key"] for p in owned) or "-",
                    "product_description": " ".join([*(p["description"] for p in owned), *repos]),
                    "products": owned,
                    "repos": repos,
                }
            )
        return result

    def _spec_ready(self, tx, card, text, author, run_id=None) -> int:
        team = product = None
        if card["team_id"] is None:
            catalog = {t["id"]: t for t in self.team_catalog()}
            chosen = suggested_team_line(text)
            if chosen not in catalog:
                chosen = suggest_team(card["title"] + " " + card["requirement"], list(catalog.values()))
            if chosen is not None:
                team = catalog[chosen]
                product, repo = assignment(team, card["repo"])
                self.repo.touch(
                    tx, card, team_id=team["id"], product_id=product["id"] if product else None, repo=repo
                )
                self.audit.record(
                    tx,
                    author,
                    "assigned",
                    {"team_id": team["id"], "product_id": card["product_id"], "repo": repo},
                    card_id=card["id"],
                )
                self.flow.notify(
                    tx,
                    self.flow.reviewers(card),
                    card,
                    f"{card['key']} assigned to team {team['name']}",
                    "AI suggested the owning team based on descriptions, products, and repositories.",
                )
        elif card["product_id"] is not None:
            product = self.repo.product(card["product_id"])
        team = team or (self.flow.teams.team(card["team_id"]) if card["team_id"] else None)
        version = self.flow.add_artifact(
            tx, card, "spec", replace_team_line(text, team, product), author, run_id
        )
        self.flow.move(tx, card, "revisao", author, "Spec ready; awaiting team review.")
        self.flow.notify(
            tx, self.flow.reviewers(card), card, f"{card['key']}: spec ready for review", card["title"]
        )
        return version

    def _code_pushed(self, tx, card, data):
        """The AI's code turn ended: its draft pull request links itself (integrations, `pr.linked`)."""
        summary = (data.get("note") or data.get("output") or "")[:500]
        self.repo.touch(tx, card, status_detail="AI code pushed; review the draft pull request.")
        self.flow.notify(
            tx,
            self.flow.executors(card),
            card,
            f"{card['key']}: AI code ready for review",
            summary or "The draft pull request has the changes and the checks the AI ran.",
        )

    def _plan_ready(self, tx, card, text, author):
        """The plan in force goes on: the PR step (its version was added by the turn). When the AI can
        write the code (docs/task-workspaces.md), the plan first waits for a person's approval."""
        if self.flow.github(card) and self.flow.code_agent():
            self.repo.touch(tx, card, status_detail="Plan ready; approve it so the AI writes the code.")
            self.flow.notify(
                tx,
                self.flow.executors(card),
                card,
                f"{card['key']}: plan ready for approval",
                "Approve the plan and the AI writes the code on a draft pull request.",
            )
            return
        self.repo.touch(tx, card, status_detail="Plan ready; register the PR.")
        self.flow.notify(
            tx,
            self.flow.executors(card),
            card,
            f"{card['key']}: plan ready",
            "Open the pull request and link its URL on the card.",
        )
        self.flow.advance(tx, card, author)
        if self.flow.github(card):
            # With a GitHub repository, integrations opens the branch, the plan file and a draft PR.
            spec = self.repo.latest_artifact(card["id"], "spec", tx)
            self.outbox.publish(
                tx,
                DomainEvent(
                    PLAN_READY,
                    {
                        "card_id": card["id"],
                        "key": card["key"],
                        "title": card["title"],
                        "repo": card["repo"],
                        "plan": text,
                        "spec": spec["content"] if spec else "",
                    },
                ),
            )

    # GitHub ------------------------------------------------------------------------------

    def pr_linked(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            self.repo.touch(tx, card, repo=data["repo"], pr_url=data["url"])
            if data["created"]:
                self.audit.record(
                    tx,
                    data["actor"],
                    "pr_linked",
                    {"repo": data["repo"], "number": data["number"], "draft": data["draft"]},
                    card_id=card["id"],
                )
            if card["stage"] == "execucao" and data["state"] == "open":
                self.flow.move(tx, card, "quality_gate", data["actor"], "PR opened; awaiting GitHub checks.")
                self.repo.put_check(tx, card["id"], "review", "pending", source="github", required=True)
            self.flow.advance(tx, card, data["actor"])

    def checks_updated(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            rows, failed = merge_rows(
                self.repo.checks(card["id"], tx), data["rows"], data["required"], data["verify"]
            )
            self.repo.clear_github_checks(tx, card["id"])
            for item in rows:
                self.repo.put_check(
                    tx,
                    card["id"],
                    item["name"],
                    item["status"],
                    item.get("url"),
                    item.get("summary"),
                    source="github",
                    head_sha=data["sha"],
                    required=item["required"],
                )
            summaries = {r["name"]: r.get("summary") for r in rows}
            for name in failed:
                self.audit.record(
                    tx, "github", "ci_failed", {"name": name, "sha": data["sha"]}, card_id=card["id"]
                )
                self.repo.touch(tx, card, status_detail=f"GitHub check {name} failed.")
                self.flow.notify(
                    tx,
                    self.flow.executors(card),
                    card,
                    f"{card['key']}: check {name} failed",
                    summaries.get(name) or "View the check details on GitHub.",
                )
            self.audit.record(
                tx,
                "github",
                "checks_updated",
                {
                    "sha": data["sha"],
                    "count": len({r["name"] for r in data["rows"]} - {data["verify"], "review"}),
                },
                card_id=card["id"],
            )
            self.flow.advance(tx, card, "github")
            self.flow.explain_gate(tx, card)

    def review_submitted(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            status = review_status(data["state"])
            summary = f"{data['state']} by {data['reviewer']}"[:1000]
            self.repo.put_check(
                tx, card["id"], "review", status, data.get("url"), summary, source="github", required=True
            )
            self.audit.record(
                tx,
                "github",
                "review",
                {"state": data["state"], "reviewer": data["reviewer"]},
                card_id=card["id"],
            )
            if status == "fail":
                self.flow.notify(
                    tx,
                    self.flow.executors(card),
                    card,
                    f"{card['key']}: changes requested on PR",
                    data["reviewer"],
                )
                if data.get("state") == "changes_requested":
                    self._review_follow_up(tx, card, data)
            self.flow.advance(tx, card, "github")
            self.flow.explain_gate(tx, card)

    def _review_follow_up(self, tx, card, data):
        """docs/task-workspaces.md §6: a human review that requests changes on the AI's branch
        authorizes the follow-up code turn on that branch, for the plan version still approved."""
        if not str(data.get("head_ref") or "").startswith("kubbi/") or card["stage"] != "quality_gate":
            return
        approval = self.flow.plan_approval(card["id"])
        if approval is None or not self.flow.code_agent():
            return
        if any(
            r["kind"] == "implementation" and r["status"] in ("queued", "running")
            for r in self.flow.runs.card_runs(card["id"])
        ):
            return
        review = f"{data.get('reviewer', '?')}: {data.get('body') or '(no comment)'}"
        self.repo.touch(tx, card, status_detail="Changes requested; the AI is updating its pull request.")
        # The review speaks in the item's conversation too, so the turn shows what it answers.
        said = (data.get("body") or "").strip() or "Changes requested on the pull request."
        message_id = self.flow.conversation.record_review_comment(
            tx, card, f"github:{data.get('reviewer', '?')}", said
        )
        self.flow.request_run(
            tx,
            card,
            "implementation",
            approval["approved_by"] or "github",
            json.dumps(
                {
                    "messages": [message_id],
                    "card_stage": card["stage"],
                    "plan_version": approval["version"],
                    "review": review,
                }
            ),
            card_stage=card["stage"],
        )

    def deploy_finished(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            self.audit.record(
                tx,
                "github",
                "dev_deploy",
                {
                    "sha": data["sha"],
                    "conclusion": data["conclusion"],
                    "workflow": data["workflow"],
                    "url": data["url"],
                },
                card_id=card["id"],
            )
            if data["conclusion"] == "success":
                self.repo.touch(tx, card, dev_deploy_sha=data["sha"])
                self.flow.advance(tx, card, "github")
                self.flow.explain_gate(tx, card)
            else:
                self.repo.touch(tx, card, status_detail="Dev deployment failed.")

    def dev_verified(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None or card["stage"] != "dev":
                return
            results = verify_results(data["conclusion"], data.get("text"))
            if results is None:
                self.audit.record(
                    tx,
                    "github",
                    "dev_failed",
                    {"sha": data["sha"], "conclusion": data["conclusion"]},
                    card_id=card["id"],
                )
                self.repo.touch(tx, card, status_detail="Dev verification failed or returned no evidence.")
                return
            evidence = {"sha": data["sha"], "source": "github", "url": data.get("url"), "results": results}
            self.flow.add_artifact(
                tx, card, "dev_evidence", json.dumps(evidence, ensure_ascii=False), "github"
            )
            spec = self.repo.latest_artifact(card["id"], "spec", tx)
            criteria = validate_spec(spec["content"]).criteria if spec else []
            self.flow.evidence_gate(tx, card, criteria, evidence, "github", by_github=True)

    def pr_closed(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            number, actor = data["number"], data["actor"]
            if not data["merged"]:
                self.audit.record(tx, actor, "pr_closed", {"number": number}, card_id=card["id"])
                return
            if card["stage"] == "aprovacao" and card["release_approved"]:
                self.audit.record(tx, actor, "pr_merged", {"number": number}, card_id=card["id"])
                self.flow.move(tx, card, "concluido", actor, "Approved and merged.")
                self.flow.notify(tx, [card["requester"]], card, f"{card['key']}: completed", card["title"])
                return
            # Merged before the release approval: the card does not conclude, the team is alerted.
            self.audit.record(
                tx,
                actor,
                "merge_without_approval",
                {"number": number, "stage": card["stage"]},
                card_id=card["id"],
            )
            self.repo.touch(tx, card, status_detail="Alert: PR merged without production approval.")
            self.flow.notify(
                tx,
                {card["requester"], *self.flow.reviewers(card)},
                card,
                f"Alert: {card['key']} merged without approval",
                f"PR #{number} in {data['repo']}.",
            )

    def pr_failed(self, event):
        data = event.data
        with self.flow.uow.begin() as tx:
            self.outbox.done(tx, event)
            card = self._card(tx, data)
            if card is None:
                return
            code = data["code"]
            self.audit.record(tx, "github", "github_pr_failed", {"error": code}, card_id=card["id"])
            self.repo.touch(
                tx, card, status_detail=f"Failed to open GitHub PR ({code}); click Run with team AI."
            )
            self.flow.notify(
                tx, self.flow.executors(card), card, f"{card['key']}: PR could not be opened", code
            )
