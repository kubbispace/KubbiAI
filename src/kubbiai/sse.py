import asyncio
import json
import time

from kubbiai.policy import Denied
from kubbiai.stream_store import TERMINAL


def encode_event(kind: str, data: dict, sequence: int | None = None) -> str:
    prefix = f"id: {sequence}\n" if sequence is not None else ""
    return prefix + f"event: {kind}\ndata: " + json.dumps(data, ensure_ascii=False) + "\n\n"


async def event_stream(read, settings, after: int, initial, authorize=lambda: None):
    """DB reads are short-lived; no transaction is held while a slow client receives SSE."""
    deadline = time.monotonic() + settings.stream_connection_seconds
    heartbeat_at = time.monotonic() + settings.stream_heartbeat_seconds
    state, events = initial
    yield "retry: 1500\n\n"
    while True:
        for event in events:
            try:
                await asyncio.to_thread(authorize)
            except Denied:
                yield encode_event("stream.error", {"code": "access_revoked_or_expired"})
                return
            except Exception:
                yield encode_event("stream.error", {"code": "stream_unavailable"})
                return
            after = event["seq"]
            yield encode_event(event["kind"], {**event["data"], "at": event["at"]}, after)
        if state["status"] in TERMINAL and after >= state["next_seq"]:
            return
        now = time.monotonic()
        if now >= deadline:
            yield encode_event("stream.reconnect", {"after": after})
            return
        if now >= heartbeat_at:
            yield ": heartbeat\n\n"
            heartbeat_at = now + settings.stream_heartbeat_seconds
        await asyncio.sleep(settings.stream_poll_seconds)
        try:
            state, events = await asyncio.to_thread(read, after)
        except Denied:
            yield encode_event("stream.error", {"code": "access_revoked_or_expired"})
            return
        except Exception:
            yield encode_event("stream.error", {"code": "stream_unavailable"})
            return
