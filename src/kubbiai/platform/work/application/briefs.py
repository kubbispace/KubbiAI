"""What the automation context reads about a card to run the AI, and the rules its output follows."""

from __future__ import annotations

from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.reactions import WorkReactions
from kubbiai.platform.work.domain.cards import suggest_team
from kubbiai.platform.work.domain.conversation import TurnInput
from kubbiai.platform.work.domain.spec import validate_plan, validate_spec

DOCUMENTS = {"refinement": "spec", "execution": "plan"}


class CardBriefs:
    def __init__(self, reactions: WorkReactions):
        self.reactions = reactions
        self.flow = reactions.flow
        self.repo = reactions.repo
        self.messages = None  # SqlConversation (ADR 0008), wired by the composition root

    def brief(self, card_id: int, kind: str, run_input: str, run_id: int | None = None) -> dict:
        card = self.repo.card(card_id)
        product = self.repo.product(card["product_id"]) if card["product_id"] else None
        team = self.flow.teams.team(card["team_id"]) if card["team_id"] else None
        catalog = self.reactions.team_catalog()
        spec = self.repo.latest_artifact(card["id"], "spec")
        plan = self.repo.latest_artifact(card["id"], "plan")
        turn = TurnInput.decode(run_input)
        history, handed = self._conversation(card, turn, run_id)
        approved = spec["content"] if spec and kind != "refinement" else None
        return {
            "key": card["key"],
            "title": card["title"],
            "requirement": card["requirement"],
            "product": product,
            "team": team,
            "catalog": catalog if team is None else [],
            "suggested_team": suggest_team(card["title"] + " " + card["requirement"], catalog)
            if team is None
            else None,
            "previous_spec": spec["content"] if spec and kind == "refinement" else None,
            "comment": turn.comment if kind == "refinement" else None,
            "spec": approved,
            "criteria": [
                {"id": c.id, "text": c.text, "verification": c.verification}
                for c in (validate_spec(approved).criteria if approved else [])
            ],
            "previous_plan": plan["content"] if plan and kind != "refinement" else None,
            "repos": list(product["repos"]) if product else ([card["repo"]] if card["repo"] else []),
            "repo": card["repo"],
            "document_kind": DOCUMENTS.get(kind),
            "card_stage": turn.card_stage or card["stage"],
            "history": history,
            "messages": handed,
        }

    def _conversation(self, card: dict, turn: TurnInput, run_id: int | None) -> tuple[list[dict], list[dict]]:
        """Earlier exchanges (people's messages and the AI's notes, by time) and this turn's messages."""
        if self.messages is None:
            return [], []
        directory = self.flow.teams.directory()

        def author(subject):
            return (directory.view(subject) or {}).get("display_name") or subject

        rows = [m for m in self.messages.messages(card["id"]) if m["status"] == "sent"]
        handed = [
            {"author": author(m["author"]), "text": m["body"]} for m in rows if m["id"] in turn.messages
        ]
        entries = [
            (m["created_at"], {"role": "user", "author": author(m["author"]), "text": m["body"]})
            for m in rows
            if m["id"] not in turn.messages
        ]
        for run in self.flow.runs.card_runs(card["id"]):
            if run_id is not None and run["id"] >= run_id:
                continue
            if run["note"] and run["status"] in ("succeeded", "cancelled"):
                entries.append(
                    (
                        run["finished_at"] or run["started_at"] or "",
                        {"role": "assistant", "text": run["note"]},
                    )
                )
        entries.sort(key=lambda item: str(item[0]) if isinstance(item[0], str) else iso(item[0]))
        return [entry for _at, entry in entries], handed

    def has_document(self, card_id: int, kind: str) -> bool:
        document = DOCUMENTS.get(kind)
        return document is not None and self.repo.latest_artifact(card_id, document) is not None

    @staticmethod
    def output_errors(kind: str, text: str) -> list[str]:
        """A refinement must deliver a valid spec.md, an execution a valid plan.md."""
        if kind == "refinement":
            return (
                [f"invalid_spec:{','.join(validate_spec(text).errors[:5])}"]
                if not validate_spec(text).valid
                else []
            )
        if kind == "execution":
            errors = validate_plan(text)
            return [f"invalid_plan:{','.join(errors[:5])}"] if errors else []
        return []

    @staticmethod
    def spec_errors(text: str) -> list[str]:
        return validate_spec(text).errors

    @staticmethod
    def plan_errors(text: str) -> list[str]:
        return validate_plan(text)
