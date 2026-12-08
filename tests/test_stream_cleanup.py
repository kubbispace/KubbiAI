import asyncio

import anyio
import anyio.lowlevel
import pytest

from kubbiai.gateway_proxy import stream_upstream


@pytest.mark.asyncio
async def test_client_disconnect_releases_upstream_connection():
    class Upstream:
        headers = {"content-type": "text/event-stream"}
        closed = False

        async def aiter_bytes(self):
            yield b": connected\n\n"
            await asyncio.Event().wait()

        async def aclose(self):
            await anyio.lowlevel.checkpoint()  # A cancelled response scope must not skip cleanup here.
            self.closed = True

    upstream = Upstream()
    started = anyio.Event()

    async def consume():
        async for _ in stream_upstream(upstream, lambda: None):
            started.set()

    async with anyio.create_task_group() as group:
        group.start_soon(consume)
        await started.wait()
        group.cancel_scope.cancel()
    assert upstream.closed
