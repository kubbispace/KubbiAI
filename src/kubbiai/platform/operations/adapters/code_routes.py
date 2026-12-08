"""HTTP routes of the code runners (ADR 0016).

People and admins use the platform API (their session): register a computer, see the pool, the switch
for personal runners. Runners use their own token at `/kubbi/platform/code-runners/…`: `claim` holds the
request up to CLAIM_SECONDS until a job they may take appears (a long poll, like GitHub's self-hosted
runners), so a runner behind any NAT gets work at once without an inbound port.
"""

from __future__ import annotations

import time

from fastapi import Request
from fastapi.responses import Response

from kubbiai.platform.operations.application.code import QUEUE_TOPIC, CodeRuns
from kubbiai.platform.operations.domain import code as rules
from kubbiai.platform.shared.adapters.http import API, Web, call, number
from kubbiai.platform.shared.adapters.live import LiveFeed
from kubbiai.platform.shared.domain.errors import Invalid

CLAIM_SECONDS = 20.0
POLL_SECONDS = 2.0


async def _body(request: Request) -> dict:
    try:
        raw = await request.json()
    except ValueError:
        raise Invalid("invalid_json") from None
    if not isinstance(raw, dict):
        raise Invalid("invalid_request")
    return raw


def install_code_routes(app, web: Web, code: CodeRuns, live: LiveFeed):
    base = API + "/code"

    @app.get(base + "/runners")
    async def mine(request: Request):
        return await call(code.mine, await web.actor(request))

    @app.get(base + "/pool")
    async def pool(request: Request):
        return await call(code.pool, await web.actor(request))

    @app.post(base + "/runners", status_code=201)
    async def register(request: Request):
        actor = await web.actor(request)
        return await call(code.register, actor, await _body(request))

    @app.delete(base + "/runners/{runner_id}", status_code=204)
    async def revoke(runner_id: str, request: Request):
        await call(code.revoke, await web.actor(request), number(runner_id, "runner_id"))
        return Response(status_code=204)

    @app.get(base + "/files/{file_id}")
    async def file(file_id: str, request: Request):
        found = await call(code.file, await web.actor(request), number(file_id, "file_id"))
        inline = found["media_type"] in rules.INLINE
        # Shown as an image or downloaded; never run in the page (an SVG or HTML file is a download).
        disposition = "inline" if inline else f'attachment; filename="{found["name"]}"'
        return Response(
            found["content"],
            media_type=found["media_type"]
            if inline or found["media_type"] in rules.TEXT
            else "application/octet-stream",
            headers={
                "Content-Disposition": disposition,
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=300",
            },
        )

    @app.put(base + "/settings")
    async def settings(request: Request):
        actor = await web.actor(request)
        return await call(code.change_settings, actor, await _body(request))

    # Runners -------------------------------------------------------------------------------

    @app.post("/kubbi/platform/code-runners/claim")
    async def claim(request: Request):
        runner = await call(code.authenticate, request.headers.get("authorization", ""))
        body = await _body(request)
        started = time.monotonic()
        while True:
            job = await call(code.claim, runner, body)
            if job is not None:
                return job
            left = CLAIM_SECONDS - (time.monotonic() - started)
            if left <= 0 or await request.is_disconnected():
                return Response(status_code=204)
            await live.wait(QUEUE_TOPIC, min(POLL_SECONDS, left))

    @app.post("/kubbi/platform/code-runners/jobs/{job_id}")
    async def report(job_id: str, request: Request):
        runner = await call(code.authenticate, request.headers.get("authorization", ""))
        body = await _body(request)
        await call(code.report, runner, number(job_id, "job_id"), body)
        return {"stored": True}

    @app.get("/kubbi/platform/code-runners/health")
    async def health(request: Request):
        """The runner's `doctor`: its token is valid and the platform answers."""
        runner = await call(code.authenticate, request.headers.get("authorization", ""))
        return {"ok": True, "kind": runner["kind"], "name": runner["name"]}
