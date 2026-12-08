"""An item's conversation with the team's AI (ADR 0008).

People's messages live here (work); the AI's turns are automation runs, followed live on the item's
feed. A message starts a turn at once when the AI is idle; otherwise it waits in the queue and the
next turn takes the whole queue as soon as the current one ends (`after_turn`). "interrupt" stops the
current turn first. What a turn wrote is applied by stage: a new spec version in refinement and
review, a new plan version in execution; later stages only get answers.
"""

from __future__ import annotations

from kubbiai.platform.shared.application.ports import Audit, Live, UnitOfWork, card_topic
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, NotFound
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.workflow import Workflow
from kubbiai.platform.work.domain.conversation import (
    MODES,
    TURN_KINDS,
    TurnInput,
    clean_body,
    may_converse,
    turn_for,
)
from kubbiai.platform.work.domain.stages import expected_stage

# Turn statuses as the screen names them; "cancelled" is a person's stop, not a failure.
ACTIVE = ("queued", "running")
# The item's status line after a person stopped the AI, by stage (later stages keep their gate's).
STOPPED = {
    "refinamento": "AI stopped before finishing the spec; send a message to continue.",
    "revisao": "Spec ready; awaiting team review.",
    "execucao": "AI stopped before finishing the plan; send a message to continue.",
}


class Conversation:
    def __init__(self, uow: UnitOfWork, flow: Workflow, messages, live: Live, audit: Audit):
        self.uow, self.flow, self.messages, self.live, self.audit = uow, flow, messages, live, audit
        self.repo = flow.repo
        # automation: active_turn(card_id), stop_turn(card_id, reason) — wired by the composition root.
        self.turns = None
        # integrations: check_choice(subject, area, choice, team_id=) — the model a person picks.
        self.models = None

    # Reading -----------------------------------------------------------------------------

    def snapshot(self, actor: Actor, key: str) -> dict:
        """Everything the screen needs, and the feed sequence to follow from (nothing lost between)."""
        card = self.flow.visible_card(actor, key)
        topic = card_topic(card["id"])
        seq = self.live.last(topic)
        directory = self.flow.teams.directory()
        runs = [r for r in self.flow.runs.card_runs(card["id"]) if r["kind"] in TURN_KINDS]
        versions = {
            a["run_id"]: {"kind": a["kind"], "version": a["version"]}
            for a in self.repo.artifacts(card["id"])
            if a.get("run_id") is not None
        }
        rows = self.messages.messages(card["id"])
        timeline = [
            {
                "type": "message",
                "id": m["id"],
                "author": m["author"],
                "author_person": directory.view(m["author"]),
                "body": m["body"],
                "status": m["status"],
                "at": iso(m["created_at"]),
            }
            for m in rows
            if m["status"] == "sent"
        ]
        active = None
        for run in reversed(runs):
            turn = self._turn_view(run, versions, directory)
            if run["status"] in ACTIVE:
                active = {**turn, **self._live_turn(topic, run["id"])}
                continue
            timeline.append(turn)
        timeline.sort(key=lambda item: item["at"] or "")
        state = self.flow.state(card)
        return {
            "key": card["key"],
            "stage": card["stage"],
            "seq": seq,
            "requirement": {
                "author": card["requester"],
                "author_person": directory.view(card["requester"]),
                "body": card["requirement"],
                "at": iso(card["created_at"]),
            },
            "timeline": timeline,
            "active": active,
            "queue": [
                {
                    "id": m["id"],
                    "author": m["author"],
                    "author_person": directory.view(m["author"]),
                    "body": m["body"],
                    "at": iso(m["created_at"]),
                    "mine": m["author"] == actor.subject,
                }
                for m in rows
                if m["status"] == "queued"
            ],
            "document": turn_for(card["stage"])[1],
            "can_send": may_converse(actor, card),
            "failed": state.failed_run and not state.active_run,
        }

    def recent(self, actor: Actor, *, mine: bool = False) -> dict:
        """The person's conversations with the items' AI, latest first (the chat's history)."""
        rows = self.messages.recent(None if actor.admin else actor.team_ids, actor.subject, mine=mine)
        directory = self.flow.teams.directory()
        result = []
        for r in rows:
            last = r["last_message"]
            result.append(
                {
                    "key": r["key"],
                    "title": r["title"],
                    "team_id": r["team_id"],
                    "stage": r["stage"],
                    "status_detail": r["status_detail"],
                    "messages": r["messages"] or 0,
                    "at": iso(r["activity"]),
                    "last": {
                        "author": last["author"],
                        "author_person": directory.view(last["author"]),
                        "body": " ".join(last["body"].split())[:160],
                    }
                    if last
                    else None,
                }
            )
        return {"data": result}

    @staticmethod
    def _turn_view(run: dict, versions: dict, directory) -> dict:
        applied = versions.get(run["id"])
        return {
            "type": "turn",
            "run_id": run["id"],
            "kind": run["kind"],
            "status": run["status"],
            "note": run["note"],
            "error": run["error"],
            "stopped": run["status"] == "cancelled",
            "document": applied,
            # A document that was written but not applied: stopped, failed or overtaken by the stage.
            "draft_chars": len(run["output"] or "") if not applied else 0,
            "model": run["model"],
            "provider_name": run["provider_name"],
            "requested_by": run["requested_by"],
            "requested_by_person": run["requested_by_person"],
            "messages": list(TurnInput.decode(run["input"]).messages),
            "steps": run["steps"],
            "at": run["started_at"],
            "finished_at": run["finished_at"],
            "tokens": (run["tokens_in"] or 0) + (run["tokens_out"] or 0),
            "cost_cents": run["cost_cents"],
        }

    def _live_turn(self, topic: str, run_id: int) -> dict:
        """The turn in progress rebuilt from its events: what it has written so far, and its steps."""
        note, document, steps, after = [], [], {}, 0
        while True:
            events = self.live.since(topic, after)
            if not events:
                break
            after = events[-1]["seq"]
            for event in events:
                data = event["data"]
                if data.get("run_id") != run_id:
                    continue
                kind = event["type"]
                if kind == "text.delta":
                    note.append(data["text"])
                elif kind == "document.delta":
                    document.append(data["text"])
                elif kind == "document.reset":
                    document = []
                elif kind in ("step.started", "step.finished"):
                    steps[data["step_id"]] = {**data, "status": data.get("status", "running")}
        return {"live_note": "".join(note), "live_document": "".join(document), "steps": list(steps.values())}

    def draft(self, actor: Actor, key: str, run_id: int) -> dict:
        """The document a turn wrote but did not apply (stopped, failed or overtaken)."""
        card = self.flow.visible_card(actor, key)
        run = next((r for r in self.flow.runs.card_runs(card["id"]) if r["id"] == run_id), None)
        if run is None or run["kind"] not in TURN_KINDS:
            raise NotFound("turn_not_found")
        return {"run_id": run_id, "kind": run["kind"], "content": run["output"] or ""}

    # Writing -----------------------------------------------------------------------------

    def send(self, actor: Actor, key: str, body: str, mode: str = "queue", model: dict | None = None) -> dict:
        card = self.flow.visible_card(actor, key)
        if not may_converse(actor, card):
            raise Forbidden("conversation_forbidden")
        text = clean_body(body)
        if mode not in MODES:
            mode = "queue"
        choice = self._choice(actor, card, model)
        active = self.turns.active_turn(card["id"])
        with self.uow.begin() as tx:
            card = self.repo.card(card["id"], tx)
            if active is None:
                message = self.messages.add(tx, card["id"], actor.subject, text, "sent")
                self._start(tx, card, actor.subject, [message["id"]], choice)
            else:
                message = self.messages.add(tx, card["id"], actor.subject, text, "queued")
            self.live.append(tx, card_topic(card["id"]), "message.created", self._message_event(message))
        if active is not None and mode == "interrupt":
            # The current turn ends now; its end hands the queue (this message included) to the next.
            self.turns.stop_turn(card["id"], "redirect")
        return {"id": message["id"], "status": message["status"]}

    def cancel(self, actor: Actor, key: str, message_id: int) -> None:
        card = self.flow.visible_card(actor, key)
        with self.uow.begin() as tx:
            message = self.messages.message(tx, message_id)
            if message is None or message["card_id"] != card["id"]:
                raise NotFound("message_not_found")
            if message["author"] != actor.subject:
                raise Forbidden("not_message_author")
            if not self.messages.cancel(tx, message_id):
                raise Conflict("message_already_sent")
            self.live.append(
                tx, card_topic(card["id"]), "message.updated", {"id": message_id, "status": "cancelled"}
            )

    def stop(self, actor: Actor, key: str, run_id: int | None) -> dict:
        card = self.flow.visible_card(actor, key)
        if not may_converse(actor, card):
            raise Forbidden("conversation_forbidden")
        active = self.turns.active_turn(card["id"])
        if active is None:
            raise Conflict("no_active_turn")
        if run_id is not None and active["id"] != run_id:
            # The turn the person saw has ended and another one started: stopping it would surprise.
            raise Conflict("turn_changed")
        stopped = self.turns.stop_turn(card["id"], "stop")
        if stopped is None:
            raise Conflict("no_active_turn")
        with self.uow.begin() as tx:
            self.audit.record(tx, actor.subject, "turn_stopped", {"run_id": stopped}, card_id=card["id"])
        return {"run_id": stopped}

    def resume(self, actor: Actor, key: str, model: dict | None = None) -> dict:
        """Hands the queue to a new turn now (after a stop or a failure kept it waiting)."""
        card = self.flow.visible_card(actor, key)
        if not may_converse(actor, card):
            raise Forbidden("conversation_forbidden")
        choice = self._choice(actor, card, model)
        if self.turns.active_turn(card["id"]) is not None:
            raise Conflict("turn_in_progress")
        with self.uow.begin() as tx:
            card = self.repo.card(card["id"], tx)
            queued = self.messages.queued(tx, card["id"])
            if not queued:
                raise Conflict("queue_empty")
            ids = self.messages.hand_over(tx, [m["id"] for m in queued])
            for message_id in ids:
                self.live.append(
                    tx, card_topic(card["id"]), "message.updated", {"id": message_id, "status": "sent"}
                )
            self._start(tx, card, actor.subject, ids, choice)
        return {"messages": ids}

    def record_review_comment(self, tx, card: dict, subject: str, comment: str) -> int:
        """ "Pedir ajustes" also speaks in the conversation: the comment is the turn's message."""
        message = self.messages.add(tx, card["id"], subject, clean_body(comment), "sent")
        self.live.append(tx, card_topic(card["id"]), "message.created", self._message_event(message))
        return message["id"]

    # After each turn ---------------------------------------------------------------------

    def after_turn(self, tx, card: dict, data: dict) -> None:
        """Called by the reaction to `run.finished`: apply what the turn wrote, then the queue."""
        stage = data.get("card_stage") or expected_stage(data["kind"])
        held = bool(self.messages.queued(tx, card["id"]))
        if data["status"] == "succeeded":
            if card["stage"] != stage:
                # Approved, rejected or moved while the AI wrote: the turn stays in the conversation.
                self.audit.record(
                    tx, "system", "run_discarded", {"run_id": data["run_id"]}, card_id=card["id"]
                )
                self._discarded(tx, card, data["run_id"], "stage_changed")
            else:
                self.flow.reactions.apply_turn(tx, card, data, hold=held)
        elif data["status"] == "failed":
            self.flow.reactions.turn_failed(tx, card, data)
        elif data["kind"] == "implementation":
            self.repo.touch(tx, card, status_detail="AI stopped while writing the code; click Retry.")
        elif card["stage"] in STOPPED:
            self.repo.touch(tx, card, status_detail=STOPPED[card["stage"]])
        self._card_updated(tx, card["id"])
        # The queue goes to the next turn, unless a person stopped this one or it failed.
        if not held or data["status"] == "failed" or data.get("cancel") == "stop":
            return
        card = self.repo.card(card["id"], tx)
        if card["stage"] in ("concluido", "cancelado"):
            return
        queued = self.messages.queued(tx, card["id"])
        ids = self.messages.hand_over(tx, [m["id"] for m in queued])
        if not ids:
            return
        for message_id in ids:
            self.live.append(
                tx, card_topic(card["id"]), "message.updated", {"id": message_id, "status": "sent"}
            )
        self._start(tx, card, queued[-1]["author"], ids, None)

    # Helpers -----------------------------------------------------------------------------

    def _start(self, tx, card: dict, subject: str, message_ids: list[int], choice: dict | None):
        kind, document = turn_for(card["stage"])
        turn = TurnInput(tuple(message_ids), card["stage"])
        self.flow.request_run(tx, card, kind, subject, turn.encode(), choice, card_stage=card["stage"])
        if card["stage"] == "refinamento":
            self.repo.touch(tx, card, status_detail="AI refinement in progress.")
        elif document == "spec" and card["stage"] == "revisao":
            self.repo.touch(tx, card, status_detail="AI revising the spec from conversation.")
        elif document == "plan":
            self.repo.touch(tx, card, status_detail="AI updating the execution plan from conversation.")
        # The item page refreshes its status line and actions (no approval of a moving spec).
        self._card_updated(tx, card["id"])

    def _choice(self, actor: Actor, card: dict, model: dict | None) -> dict | None:
        if not model:
            return None
        return self.models.check_choice(actor.subject, "engineering", model, team_id=card["team_id"])

    def _discarded(self, tx, card, run_id: int, reason: str):
        self.live.append(tx, card_topic(card["id"]), "turn.discarded", {"run_id": run_id, "reason": reason})

    def _card_updated(self, tx, card_id: int):
        card = self.repo.card(card_id, tx)
        self.live.append(
            tx,
            card_topic(card_id),
            "card.updated",
            {"stage": card["stage"], "status_detail": card["status_detail"]},
        )

    def _message_event(self, message: dict) -> dict:
        return {
            "id": message["id"],
            "author": message["author"],
            "author_person": self.flow.teams.directory().view(message["author"]),
            "body": message["body"],
            "status": message["status"],
            "at": iso(message["created_at"]),
        }
