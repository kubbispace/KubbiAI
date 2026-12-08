"""An item's conversation with the team's AI (ADR 0008): who talks, and what each stage's turn writes.

- In refinement and review the AI writes the spec; in execution, the plan; afterwards both are frozen
  and the AI only answers.
- A message sent while the AI works waits in the queue and goes to the next turn, which starts as soon
  as the current one ends; "interrupt" stops the current turn and starts the next one at once.
- A plain stop leaves the queue alone: those messages go when someone sends again or resumes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.platform.work.domain.stages import TERMINAL

MESSAGE_CHARS = 8_000
MODES = ("queue", "interrupt")
# "implementation": the AI writing the approved plan's code (docs/task-workspaces.md).
TURN_KINDS = ("refinement", "execution", "reply", "implementation")


def turn_for(stage: str) -> tuple[str, str | None]:
    """The run kind of a turn in this stage and the document it may write."""
    if stage in ("refinamento", "revisao"):
        return "refinement", "spec"
    if stage == "execucao":
        return "execution", "plan"
    return "reply", None


def may_converse(actor, card: dict) -> bool:
    """The requester, the item's team and admins talk to its AI while the item is open."""
    if card["stage"] in TERMINAL:
        return False
    return actor.admin or card["requester"] == actor.subject or actor.member_of(card["team_id"])


def clean_body(body: str) -> str:
    text = body.replace("\r\n", "\n").strip()
    if not text:
        raise Invalid("message_required")
    if len(text) > MESSAGE_CHARS:
        raise Invalid("message_too_long")
    return text


@dataclass(frozen=True)
class TurnInput:
    """What a turn was asked: the messages handed to it and the item stage it answers in."""

    messages: tuple[int, ...] = ()
    card_stage: str | None = None
    comment: str | None = None

    def encode(self) -> str:
        return json.dumps(
            {"messages": list(self.messages), "card_stage": self.card_stage}, ensure_ascii=False
        )

    @staticmethod
    def decode(raw: str | None) -> TurnInput:
        """Older runs carry free text or `{"comment": ...}` (a review's request for changes)."""
        if not raw or not raw.startswith("{"):
            return TurnInput()
        try:
            data = json.loads(raw)
        except ValueError:
            return TurnInput()
        if not isinstance(data, dict):
            return TurnInput()
        ids = tuple(int(i) for i in data.get("messages") or () if isinstance(i, int))
        stage = data.get("card_stage") if isinstance(data.get("card_stage"), str) else None
        comment = data.get("comment") if isinstance(data.get("comment"), str) else None
        return TurnInput(ids, stage, comment)
