"""HTTP routes of the Chat (ADR 0015), in the shape the investigation screen already reads.

`GET …/chat/events?session=<id>` sends a snapshot and then follows the session's live feed by
Server-Sent Events (`event: update`), each with its sequence as the SSE `id`: a client that reconnects
asks for what came after the last one it applied. The stream closes itself after a while and the
browser reconnects, which also re-checks that the session is still the person's.
"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import Request
from fastapi.responses import StreamingResponse

from kubbiai.platform.operations.application.chat import Chat, topic
from kubbiai.platform.shared.adapters.http import API, Web, call, number
from kubbiai.platform.shared.adapters.live import LiveFeed
from kubbiai.platform.shared.domain.errors import Invalid

POLL_SECONDS = 1.0
KEEPALIVE_SECONDS = 15.0
STREAM_SECONDS = 300.0


def frame(seq: int, data: dict) -> str:
    return (
        f"id: {seq}\nevent: update\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"
    )


async def _body(request: Request) -> dict:
    try:
        raw = await request.json()
    except ValueError:
        raise Invalid("invalid_json") from None
    if not isinstance(raw, dict):
        raise Invalid("invalid_request")
    return raw


def install_chat_routes(app, web: Web, chat: Chat, live: LiveFeed):
    base = API + "/chat"

    @app.get(base + "/sessions")
    async def sessions(request: Request):
        return await call(chat.sessions, await web.actor(request))

    @app.post(base + "/sessions", status_code=201)
    async def create(request: Request):
        return await call(chat.create, await web.actor(request))

    @app.get(base + "/sessions/{session_id}/context")
    async def context(session_id: str, request: Request):
        return await call(chat.context, await web.actor(request), session_id)

    @app.post(base + "/sessions/{session_id}/prompt", status_code=202)
    async def prompt(session_id: str, request: Request):
        actor = await web.actor(request)
        return await chat.prompt(actor, session_id, await _body(request))

    @app.post(base + "/sessions/{session_id}/interrupt")
    async def interrupt(session_id: str, request: Request):
        return await call(chat.interrupt, await web.actor(request), session_id)

    @app.get(base + "/events")
    async def events(request: Request):
        actor = await web.actor(request)
        session_id = request.query_params.get("session") or ""
        header = request.headers.get("last-event-id")
        resumed = number(header, "after") if header else None
        first, last = await call(chat.snapshot, actor, session_id)
        feed = topic(session_id)

        async def stream():
            after = resumed if resumed is not None else last
            yield "retry: 1500\n\n"
            if resumed is None:
                # A fresh connection starts from the whole transcript; a reconnect only from its seq.
                yield frame(last, first)
            started = last_sent = time.monotonic()
            while time.monotonic() - started < STREAM_SECONDS:
                if await request.is_disconnected():
                    return
                found = await asyncio.to_thread(live.since, feed, after)
                for event in found:
                    after = event["seq"]
                    yield frame(event["seq"], event["data"])
                if found:
                    last_sent = time.monotonic()
                    continue
                if time.monotonic() - last_sent > KEEPALIVE_SECONDS:
                    last_sent = time.monotonic()
                    yield ": keepalive\n\n"
                await live.wait(feed, POLL_SECONDS)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )
