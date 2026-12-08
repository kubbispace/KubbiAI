"""Write approvals: the requester approves (the integrations context executes it once) or rejects."""

from __future__ import annotations

import asyncio
from typing import Protocol

from kubbiai.platform.operations.domain.approvals import decidable
from kubbiai.platform.shared.domain.actor import Actor


class PendingWrites(Protocol):
    """Integrations: the stored call, its connector's visibility and the execution."""

    def pending_call(self, call_id: int) -> dict | None: ...

    def visible(self, actor: Actor, connector_id: int) -> dict: ...

    async def execute_approved(self, actor: Actor, call: dict) -> dict: ...

    def settle_rejected(self, actor: Actor, call_id: int) -> dict: ...


class WriteApprovals:
    def __init__(self, writes: PendingWrites):
        self.writes = writes

    def _own(self, actor: Actor, call_id: int) -> dict:
        call = decidable(actor, self.writes.pending_call(call_id))
        self.writes.visible(actor, call["connector_id"])
        return call

    async def approve(self, actor: Actor, call_id: int) -> dict:
        call = await asyncio.to_thread(self._own, actor, call_id)
        return await self.writes.execute_approved(actor, call)

    def reject(self, actor: Actor, call_id: int) -> dict:
        self._own(actor, call_id)
        return self.writes.settle_rejected(actor, call_id)
