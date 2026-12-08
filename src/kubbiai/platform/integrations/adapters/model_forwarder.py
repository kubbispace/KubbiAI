"""HTTP to model providers: the provider's own credential header, no redirects, no proxies from the
environment, bounded reads and streaming passed through chunk by chunk."""

from __future__ import annotations

import httpx

from kubbiai.platform.integrations.application.models import UpstreamError

CATALOG_BYTES = 10_000_000
READ_SECONDS = 600
TOKEN_BYTES = 64_000
ANTHROPIC_VERSION = "2023-06-01"
OPENROUTER_KEYS = "https://openrouter.ai/api/v1/auth/keys"


def credential_headers(provider: dict, credential: tuple[str, str | None], extra: dict | None = None) -> dict:
    """The provider's own authentication: a stored key in the vendor's header, or a short-lived
    workload identity token, which every vendor takes as `Authorization: Bearer`."""
    scheme, secret = credential
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    headers.update(provider.get("headers_extra") or {})
    headers.update(extra or {})
    if provider["kind"] == "anthropic":
        headers.setdefault("anthropic-version", ANTHROPIC_VERSION)
    if not secret:
        return headers
    if scheme == "bearer":
        headers["Authorization"] = "Bearer " + secret
    elif provider["kind"] == "anthropic":
        headers["x-api-key"] = secret
    elif provider["kind"] == "azure_openai":
        headers["api-key"] = secret
    else:
        headers["Authorization"] = "Bearer " + secret
    return headers


class Upstream:
    """A provider response being read; httpx errors become `UpstreamError` codes."""

    def __init__(self, response: httpx.Response):
        self.response = response
        self.status = response.status_code
        self.content_type = (
            response.headers.get("content-type", "application/json").split(";")[0] or "application/json"
        )

    async def chunks(self):
        if self.response.is_stream_consumed:
            # A response already in memory (an in-process transport) is passed as one chunk.
            yield self.response.content
            return
        try:
            async for chunk in self.response.aiter_raw():
                yield chunk
        except httpx.TimeoutException:
            raise UpstreamError("upstream_timeout") from None
        except httpx.HTTPError:
            raise UpstreamError("upstream_unavailable") from None

    async def read(self, limit: int) -> bytes:
        body = bytearray()
        try:
            async for chunk in self.chunks():
                body.extend(chunk)
                if len(body) > limit:
                    raise UpstreamError("upstream_too_large")
        finally:
            await self.close()
        return bytes(body)

    async def close(self):
        await self.response.aclose()


class ModelForwarder:
    def __init__(self, *, transport=None, verify=True):
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            trust_env=False,
            follow_redirects=False,
            # `read` bounds the wait for each piece of the answer: a non-streamed answer arrives whole,
            # after the model's thinking and writing (minutes for a reasoning model's long answer).
            timeout=httpx.Timeout(15, read=READ_SECONDS),
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        )

    async def open(self, provider: dict, credential: tuple, path: str, body: bytes, extra: dict) -> Upstream:
        headers = credential_headers(provider, credential, extra)
        # The body is read and relayed raw (bytes as sent): ask for it uncompressed, or a provider
        # that gzips its answers hands over bytes nobody can parse or meter.
        headers["Accept-Encoding"] = "identity"
        request = self.http.build_request("POST", provider["base_url"] + path, content=body, headers=headers)
        try:
            return Upstream(await self.http.send(request, stream=True))
        except httpx.TimeoutException:
            raise UpstreamError("upstream_timeout") from None
        except httpx.HTTPError:
            raise UpstreamError("upstream_unavailable") from None

    async def list_models(self, provider: dict, credential: tuple) -> dict:
        headers = credential_headers(provider, credential)
        headers.pop("Content-Type", None)
        try:
            response = await self.http.get(provider["base_url"] + "/models", headers=headers)
        except httpx.TimeoutException:
            raise UpstreamError("catalog_timeout") from None
        except httpx.HTTPError:
            raise UpstreamError("catalog_unavailable") from None
        if response.status_code >= 400:
            raise UpstreamError(f"catalog_http_{response.status_code}")
        if len(response.content) > CATALOG_BYTES:
            raise UpstreamError("catalog_too_large")
        try:
            return response.json()
        except ValueError:
            raise UpstreamError("catalog_invalid") from None

    async def exchange(self, url: str, body: dict) -> tuple[int, dict | None]:
        """A token request (workload identity): status and JSON answer, bounded, never logged."""
        try:
            response = await self.http.post(url, json=body, headers={"Accept": "application/json"})
        except httpx.TimeoutException:
            raise UpstreamError("exchange_timeout") from None
        except httpx.HTTPError:
            raise UpstreamError("exchange_unavailable") from None
        if len(response.content) > TOKEN_BYTES:
            raise UpstreamError("exchange_too_large")
        try:
            payload = response.json()
        except ValueError:
            payload = None
        return response.status_code, payload if isinstance(payload, dict) else None

    async def openrouter_key(self, code: str, verifier: str) -> str:
        """OpenRouter's PKCE exchange: the code and verifier for a key the person controls."""
        try:
            response = await self.http.post(
                OPENROUTER_KEYS,
                json={"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError:
            raise UpstreamError("openrouter_unavailable") from None
        if response.status_code != 200 or len(response.content) > TOKEN_BYTES:
            raise UpstreamError(f"openrouter_http_{response.status_code}")
        try:
            key = response.json().get("key")
        except (ValueError, AttributeError):
            key = None
        if not isinstance(key, str) or not 8 <= len(key) <= 4000 or any(c.isspace() for c in key):
            raise UpstreamError("openrouter_invalid")
        return key

    async def aclose(self):
        await self.http.aclose()
