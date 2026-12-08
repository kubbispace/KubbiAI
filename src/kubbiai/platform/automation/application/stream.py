"""A conversation turn's live output (ADR 0008).

Text pieces are coalesced and written to the item's live feed every `FLUSH_SECONDS` (one small
transaction each), so a screen that connects late replays them in order and one that is already open
sees them almost as the model writes. Steps (validation, rewriting) are written as they start and end.
Between pieces the stream asks whether a person stopped the turn: locally the runner cancels the task
at once; another replica's stop is seen here within `STOP_CHECK_SECONDS`.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import asynccontextmanager

from kubbiai.platform.shared.application.ports import Live

FLUSH_SECONDS = 0.1
STOP_CHECK_SECONDS = 1.0
DELTAS = {"note": "text.delta", "document": "document.delta"}


class Stopped(Exception):
    """A person stopped the turn ("stop") or stopped it to send a new message ("redirect")."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class RunStream:
    def __init__(self, live: Live, topic: str, run_id: int, stop_reason: Callable[[int], str | None]):
        self.live, self.topic, self.run_id, self.stop_reason = live, topic, run_id, stop_reason
        self.pending: list[tuple[str, dict]] = []
        self.flushed_at = self.checked_at = time.monotonic()
        self.note: list[str] = []
        self.document: list[str] = []
        self.steps = 0
        self.finished_steps: list[dict] = []

    # Text --------------------------------------------------------------------------------

    async def piece(self, kind: str, text: str):
        """A piece of the note or of the document, as the splitter decided it."""
        if not text:
            return
        (self.document if kind == "document" else self.note).append(text)
        name = DELTAS[kind]
        if self.pending and self.pending[-1][0] == name:
            last = self.pending[-1][1]
            self.pending[-1] = (name, {**last, "text": last["text"] + text})
        else:
            self.pending.append((name, {"run_id": self.run_id, "text": text}))
        now = time.monotonic()
        if now - self.flushed_at >= FLUSH_SECONDS:
            await self.flush()
        if now - self.checked_at >= STOP_CHECK_SECONDS:
            await self.check()

    async def reset_document(self):
        """The document starts over (a rewrite after the validation)."""
        self.document = []
        await self.event("document.reset", {})

    # Events ------------------------------------------------------------------------------

    async def event(self, kind: str, data: dict):
        self.pending.append((kind, {"run_id": self.run_id, **data}))
        await self.flush()

    async def flush(self):
        self.flushed_at = time.monotonic()
        if not self.pending:
            return
        events, self.pending = self.pending, []
        await asyncio.to_thread(self.live.publish_many, self.topic, events)

    async def check(self):
        self.checked_at = time.monotonic()
        reason = await asyncio.to_thread(self.stop_reason, self.run_id)
        if reason:
            raise Stopped(reason)

    @asynccontextmanager
    async def step(self, name: str, label: str, **extra):
        """A real step of the turn; the caller fills `outcome` ("ok" | "error") and `detail`. Extra
        fields (a code step's `tool` and `target`) let the screen word it in the person's language."""
        self.steps += 1
        step = {"step_id": self.steps, "name": name, "label": label, **extra}
        await self.event("step.started", step)
        started = time.monotonic()
        result = {"outcome": "ok", "detail": ""}
        try:
            yield result
        finally:
            ended = {
                **step,
                "status": result["outcome"],
                "detail": result["detail"][:500],
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
            self.finished_steps.append(ended)
            await self.event("step.finished", ended)

    @property
    def note_text(self) -> str:
        return "".join(self.note).strip()

    @property
    def document_text(self) -> str:
        return "".join(self.document).strip()
