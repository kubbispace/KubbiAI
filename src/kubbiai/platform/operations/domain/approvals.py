"""Approval of writes (anything but GET/HEAD on a connector): the AI proposes, the person decides.

Only the person who asked decides on their pending write; for anyone else it does not exist.
No model path reaches these rules: agent runs never request writes.
"""

from __future__ import annotations

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, NotFound
from kubbiai.platform.shared.domain.policy import Policy


class OperationsPolicy(Policy):
    rules = {
        # Not admins, not the team's PO: only the requester.
        "write.decide": lambda actor, call: call["subject"] == actor.subject,
    }


policy = OperationsPolicy()


def decidable(actor: Actor, call: dict | None) -> dict:
    if call is None or not policy.can(actor, "write.decide", call):
        raise NotFound("call_not_found")
    if call["status"] != "pending_approval":
        raise Conflict("call_not_pending")
    return call
