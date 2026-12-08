"""The model forwarder reads provider answers raw (to relay and meter them as sent), so it asks for
them uncompressed: a provider that gzips when allowed would otherwise hand over unreadable bytes."""

import json

import httpx
import pytest

from kubbiai.platform.integrations.adapters.model_forwarder import ModelForwarder

ANSWER = {"choices": [{"message": {"content": "ok"}}]}


@pytest.mark.asyncio
async def test_provider_answers_are_asked_uncompressed():
    seen = []

    def provider(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("accept-encoding"))
        return httpx.Response(200, json=ANSWER)

    forwarder = ModelForwarder(transport=httpx.MockTransport(provider))
    target = {"kind": "openai_compatible", "base_url": "https://models.example.com/v1"}
    # Even when the caller's own headers would allow compression.
    upstream = await forwarder.open(
        target, ("key", "secret"), "/chat/completions", b"{}", {"Accept-Encoding": "gzip"}
    )
    assert json.loads(await upstream.read(1_000_000)) == ANSWER
    assert seen == ["identity"]
    await forwarder.http.aclose()
