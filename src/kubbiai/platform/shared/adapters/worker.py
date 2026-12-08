"""The platform's worker loop inside the gateway: outbox consumption and periodic sweeps.

Outbox events are handled as soon as the transaction that wrote them commits (and every few
seconds as a fallback); sweeps (stale runs, due heartbeats) run every 30 s. Everything stops
before the database engine is disposed.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from kubbiai.errors import reason
from kubbiai.platform.shared.adapters.outbox import OutboxConsumer

log = logging.getLogger("kubbiai.platform")
SWEEP_SECONDS = 30


class Worker:
    def __init__(self, outbox: OutboxConsumer, interval: float = SWEEP_SECONDS):
        self.outbox, self.interval = outbox, interval
        self.sweeps: list[Callable[[], Awaitable[object]]] = []
        self.tasks: list[asyncio.Task] = []

    def every(self, sweep: Callable[[], Awaitable[object]]):
        self.sweeps.append(sweep)

    async def _sweep(self):
        while True:
            await asyncio.sleep(self.interval)
            for sweep in self.sweeps:
                try:
                    await sweep()
                except Exception as error:  # noqa: BLE001 - the loop outlives one failed sweep
                    log.error("platform_sweep_failed reason=%s", reason(error))

    def start(self, *, sweeps: bool = True):
        self.outbox.start()
        self.tasks.append(asyncio.create_task(self.outbox.run()))
        if sweeps:
            self.tasks.append(asyncio.create_task(self._sweep()))

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.tasks = []
