"""Running one manifest action against a tool (ADR 0010): shared by the platform and edge executors.

The platform runs it in its own process for central tools; an executor in the tool's network zone
runs the very same function for tools the central cluster cannot reach. Either way: one request,
the tool's own error inside a 2xx answer is a failure, a job the tool started (a PAN-OS commit) is
followed until it finishes, and only the declared parts of the answer come back.
"""

from __future__ import annotations

import asyncio
import time

from kubbiai.platform.integrations.domain import actions as rules
from kubbiai.platform.integrations.domain.manifest import Manifest
from kubbiai.platform.shared.domain.errors import DomainError

FOLLOW_UP_SECONDS = 30.0


class ToolFailed(DomainError):
    """The tool answered, but refused the request (a caller's mistake: it does not shrink the ceiling)."""

    status = 502

    def __init__(self, detail: str):
        super().__init__(f"tool_error:{detail}"[:240])
        self.detail = detail


def timeout(manifest: Manifest, action: rules.Action, guards: dict) -> float:
    return rules.timeout_seconds(action, guards, manifest.http.timeout_seconds) + 5


async def run_action(
    runtime,
    manifest: Manifest,
    action: rules.Action,
    source_id: int,
    config: dict,
    secrets: dict,
    params: dict,
    guards: dict,
    *,
    idempotency_key: str | None = None,
    sleep=asyncio.sleep,
    clock=time.time,
) -> dict:
    """{"result", "partial"}; tool errors raise `ToolFailed`, transport errors the runtime's own.

    `idempotency_key` is the write's own key (the gateway fixes it per approved call), sent in the
    manifest's `http.idempotency_header`; the follow-up polls are reads and carry none."""
    request = rules.request(action, params, guards, config)
    data = await runtime.request(
        manifest,
        source_id,
        config,
        secrets,
        request.method,
        request.path,
        request.body,
        seconds=timeout(manifest, action, guards),
        query=request.query,
        format=request.format,
        **({"idempotency": idempotency_key} if idempotency_key else {}),
    )
    error = rules.failed(action, data)
    if error is not None:
        raise ToolFailed(error)
    result, partial = rules.shape(action, data)
    if action.then is not None:
        follow = rules.follow_up(action, params, guards, config, data)
        if follow is not None:
            deadline = clock() + action.then.max_seconds
            while True:
                polled = await runtime.request(
                    manifest,
                    source_id,
                    config,
                    secrets,
                    follow.method,
                    follow.path,
                    None,
                    seconds=FOLLOW_UP_SECONDS,
                    query=follow.query,
                    format=follow.format,
                )
                error = rules.failed(action, polled)
                if error is not None:
                    raise ToolFailed(error)
                if rules.holds(action.then.until, polled):
                    result = {**result, "job": polled}
                    break
                if clock() > deadline:
                    raise ToolFailed("job_not_finished")
                await sleep(action.then.every_seconds)
    return {"result": result, "partial": partial}
