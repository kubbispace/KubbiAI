"""Unit of work and outbox ports. Use cases see an opaque transaction handle, never SQL."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Protocol

from kubbiai.platform.shared.domain.events import DomainEvent


class Transaction(Protocol):
    """Opaque handle passed back to the repositories of the same unit of work."""


class UnitOfWork(Protocol):
    def begin(self) -> AbstractContextManager[Transaction]: ...

    def read(self) -> AbstractContextManager[Transaction]: ...


class Outbox(Protocol):
    def publish(self, tx: Transaction, event: DomainEvent) -> None: ...

    def done(self, tx: Transaction, event) -> None:
        """Marks a consumed event processed in the same transaction as the reaction's effects."""


class Audit(Protocol):
    def record(self, tx: Transaction, actor: str, kind: str, data: dict, *, card_id=None) -> None: ...

    def timeline(self, card_id: int) -> list[dict]: ...


class Live(Protocol):
    """The live feed the screens follow (ADR 0008): persisted, ordered events per topic."""

    def append(self, tx: Transaction, topic: str, kind: str, data: dict) -> int: ...

    def publish_many(self, topic: str, events: list[tuple[str, dict]]) -> int: ...

    def since(self, topic: str, after: int, limit: int = 500) -> list[dict]: ...

    def last(self, topic: str) -> int: ...

    async def wait(self, topic: str, seconds: float) -> bool: ...


def card_topic(card_id: int) -> str:
    return f"card:{card_id}"
