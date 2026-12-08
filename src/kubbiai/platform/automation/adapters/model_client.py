"""The platform agents' model: through the model gateway (ADR 0006) when it is wired — the run's
resolved provider and model, the policy, the budget and the usage — or, without it, the
configured OpenAI-compatible endpoint (`/chat/completions`) on one pooled async HTTP client.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from kubbiai.platform.automation.application.ports import RUN_MODEL, Completion, ModelError
from kubbiai.platform.automation.domain.drafts import SYNTHETIC_MODEL
from kubbiai.platform.shared.domain.chat_stream import ChatDeltas
from kubbiai.platform.shared.domain.errors import DomainError

# The demo's synthetic models: drafts are built locally from the requirement.
SYNTHETIC = (SYNTHETIC_MODEL, "demo/alternativo")

RESPONSE_BYTES = 2_000_000


class ModelClient:
    def __init__(
        self, url: str, model: str, key_file: Path | None, *, demo: bool, transport=None, verify=True
    ):
        self.url, self.model, self.key_file, self.demo = url.rstrip("/"), model, key_file, demo
        # Wired by the composition root: `via(context, messages, model=, tools=, max_tokens=)` and its
        # streamed form `via_stream(context, messages, model=, max_tokens=)`.
        self.via = None
        self.via_stream = None
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            timeout=httpx.Timeout(15, read=120),
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=5),
        )

    @property
    def configured(self) -> bool:
        return bool(self.url and self.model)

    @property
    def synthetic(self) -> bool:
        """In the demo, the synthetic models write drafts locally (the run's resolved one decides)."""
        context = RUN_MODEL.get()
        current = (context or {}).get("resolved", {}).get("model") or self.model
        return self.demo and current in SYNTHETIC

    async def chat(self, messages: list[dict], *, model=None, tools=None, max_tokens=4096) -> Completion:
        if self.via is not None:
            try:
                found = await self.via(
                    RUN_MODEL.get(), messages, model=model, tools=tools, max_tokens=max_tokens
                )
            except DomainError as error:
                raise ModelError(error.code) from None
            return Completion(**found)
        if not self.configured:
            raise ModelError("model_not_configured")
        headers = {"Content-Type": "application/json"}
        if self.key_file is not None:
            key = (await asyncio.to_thread(self.key_file.read_text)).strip()
            headers["Authorization"] = "Bearer " + key
        payload = {
            "model": model or self.model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
        try:
            response = await self.http.post(self.url + "/chat/completions", json=payload, headers=headers)
        except httpx.HTTPError as error:
            raise ModelError("model_unavailable:" + type(error).__name__) from None
        if response.status_code >= 400:
            raise ModelError(f"model_http_{response.status_code}")
        if len(response.content) > RESPONSE_BYTES:
            raise ModelError("model_response_too_large")
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            return Completion(
                content=message.get("content") or "",
                tool_calls=list(message.get("tool_calls") or []),
                tokens_in=int(usage.get("prompt_tokens") or 0),
                tokens_out=int(usage.get("completion_tokens") or 0),
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ModelError("model_invalid_response") from None

    async def stream(self, messages: list[dict], *, model=None, max_tokens=4096):
        """Yields ("text", piece) as the model writes, then ("usage", (input, output))."""
        if self.via_stream is not None:
            try:
                async for item in self.via_stream(
                    RUN_MODEL.get(), messages, model=model, max_tokens=max_tokens
                ):
                    yield item
            except DomainError as error:
                raise ModelError(error.code) from None
            return
        if not self.configured:
            raise ModelError("model_not_configured")
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.key_file is not None:
            key = (await asyncio.to_thread(self.key_file.read_text)).strip()
            headers["Authorization"] = "Bearer " + key
        payload = {
            "model": model or self.model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        deltas, received = ChatDeltas(), 0
        try:
            async with self.http.stream(
                "POST", self.url + "/chat/completions", json=payload, headers=headers
            ) as response:
                if response.status_code >= 400:
                    raise ModelError(f"model_http_{response.status_code}")
                if not response.headers.get("content-type", "").startswith("text/event-stream"):
                    # An endpoint that ignores `stream` answers in one piece.
                    body = await response.aread()
                    if len(body) > RESPONSE_BYTES:
                        raise ModelError("model_response_too_large")
                    try:
                        data = json.loads(body)
                        text = data["choices"][0]["message"].get("content") or ""
                        usage = data.get("usage") or {}
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                        raise ModelError("model_invalid_response") from None
                    if text:
                        yield "text", text
                    yield (
                        "usage",
                        (int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)),
                    )
                    return
                async for chunk in response.aiter_bytes():
                    received += len(chunk)
                    if received > RESPONSE_BYTES:
                        raise ModelError("model_response_too_large")
                    text = deltas.feed(chunk)
                    if text:
                        yield "text", text
        except httpx.HTTPError as error:
            raise ModelError("model_unavailable:" + type(error).__name__) from None
        yield "usage", deltas.tokens

    async def aclose(self):
        await self.http.aclose()
