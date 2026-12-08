"""HTTP routes of an item's conversation with its AI (ADR 0008).

`GET …/conversation` is the snapshot (with the feed sequence `seq`); `GET …/conversation/events?after=seq`
follows the item's live feed by Server-Sent Events. Each event carries its sequence as the SSE `id`, so
a client that reconnects asks for what came after the last one it applied; the stream closes itself
after a while and the browser reconnects, which also re-checks that the person still sees the item.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Annotated, Literal

from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.adapters.live import LiveFeed
from kubbiai.platform.shared.application.ports import card_topic
from kubbiai.platform.work.application.conversation import Conversation

# Other replicas' events are seen within POLL_SECONDS; a comment keeps proxies from closing the stream.
POLL_SECONDS = 1.0
KEEPALIVE_SECONDS = 15.0
STREAM_SECONDS = 300.0


class ChoiceIn(Model):
    provider_id: int
    model: Annotated[str, Field(min_length=1, max_length=160)]


class MessageIn(Model):
    body: Annotated[str, Field(min_length=1, max_length=8000)]
    mode: Literal["queue", "interrupt"] = "queue"
    model: ChoiceIn | None = None


class StopIn(Model):
    run_id: int | None = None


class ResumeIn(Model):
    model: ChoiceIn | None = None


def frame(seq: int, kind: str, data: dict) -> str:
    return (
        f"id: {seq}\nevent: {kind}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"
    )


def install_conversation_routes(app, web: Web, conversation: Conversation, live: LiveFeed):
    base = API + "/cards/{key}/conversation"

    @app.get(API + "/conversations")
    async def recent(request: Request, mine: bool = False):
        """The chat's history: the items' conversations the person sees, latest first."""
        return await call(conversation.recent, await web.actor(request), mine=mine)

    @app.get(base)
    async def snapshot(key: str, request: Request):
        actor = await web.actor(request)
        return await call(conversation.snapshot, actor, key)

    @app.get(base + "/events")
    async def events(key: str, request: Request):
        actor = await web.actor(request)
        card = await call(conversation.flow.visible_card, actor, key)
        topic = card_topic(card["id"])
        header = request.headers.get("last-event-id")
        after = number(header if header else request.query_params.get("after"), "after") or 0

        async def stream():
            nonlocal after
            # The browser waits this long before reconnecting when the stream closes.
            yield "retry: 1500\n\n"
            started = last_sent = time.monotonic()
            while time.monotonic() - started < STREAM_SECONDS:
                if await request.is_disconnected():
                    return
                found = await asyncio.to_thread(live.since, topic, after)
                for event in found:
                    after = event["seq"]
                    yield frame(event["seq"], event["type"], event["data"])
                if found:
                    last_sent = time.monotonic()
                    continue
                if time.monotonic() - last_sent > KEEPALIVE_SECONDS:
                    last_sent = time.monotonic()
                    yield ": keepalive\n\n"
                await live.wait(topic, POLL_SECONDS)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )

    @app.post(base + "/messages", status_code=201)
    async def send(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, MessageIn)
        model = body.model.model_dump() if body.model else None
        return await call(conversation.send, actor, key, body.body, body.mode, model)

    @app.delete(base + "/messages/{message_id}", status_code=204)
    async def cancel(key: str, message_id: str, request: Request):
        actor = await web.actor(request)
        await call(conversation.cancel, actor, key, number(message_id, "message_id"))

    @app.post(base + "/stop")
    async def stop(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, StopIn)
        return await call(conversation.stop, actor, key, body.run_id)

    @app.post(base + "/resume")
    async def resume(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ResumeIn)
        return await call(conversation.resume, actor, key, body.model.model_dump() if body.model else None)

    @app.get(base + "/turns/{run_id}/draft")
    async def draft(key: str, run_id: str, request: Request):
        actor = await web.actor(request)
        return await call(conversation.draft, actor, key, number(run_id, "run_id"))
