"""HTTP client of connector calls: one pooled client, no redirects (they would carry the credential),
30 s per call, response truncated at 64 KB and the credential removed from anything echoed back."""

from __future__ import annotations

import asyncio

import httpx

from kubbiai.platform.integrations.domain.mcp import (
    MAX_MCP_PAGES,
    MAX_MCP_TOOLS,
    MCP_DISCOVERY_BYTES,
    MCP_PROTOCOL_VERSION,
    format_mcp_result,
    parse_mcp_response,
)
from kubbiai.platform.integrations.domain.openapi import (
    CALL_SECONDS,
    RESPONSE_BYTES,
    ConnectorError,
    Prepared,
    auth_headers,
    redact,
)


class ConnectorClient:
    """One pooled client for every connector call; no redirects (they would carry the credential)."""

    def __init__(self, *, transport=None, verify=True):
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            timeout=httpx.Timeout(CALL_SECONDS),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=10),
        )

    async def send(self, connector: dict, prepared: Prepared, secret: str) -> tuple[int | None, str, bool]:
        """Returns (http status, redacted text truncated to 64 KB, succeeded)."""
        headers = {
            "Accept": "application/json",
            "User-Agent": "kubbiai-platform",
            **auth_headers(connector, secret),
        }
        kwargs = {"json": prepared.body} if prepared.body is not None else {}
        received = bytearray()
        truncated = False
        try:
            async with asyncio.timeout(CALL_SECONDS):
                async with self.http.stream(
                    prepared.operation.method,
                    connector["base_url"] + prepared.path,
                    params=list(prepared.query),
                    headers=headers,
                    **kwargs,
                ) as response:
                    async for chunk in response.aiter_bytes():
                        received.extend(chunk)
                        if len(received) > RESPONSE_BYTES:
                            truncated = True
                            del received[RESPONSE_BYTES:]
                            break
                    status = response.status_code
        except TimeoutError:
            return None, "timeout", False
        except httpx.HTTPError as error:
            return None, "connection_failed:" + type(error).__name__, False
        text = redact(received.decode("utf-8", "replace"), secret)
        if truncated:
            text += "\n[resposta truncada em 64 KB]"
        return status, text, 200 <= status < 400

    async def _mcp_post(
        self,
        connector: dict,
        payload: dict,
        secret: str,
        *,
        session_id: str | None = None,
        protocol_version: str | None = None,
        max_bytes: int = RESPONSE_BYTES,
    ) -> tuple[int | None, dict[str, str], str, bool]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "User-Agent": "kubbiai-platform",
            "MCP-Protocol-Version": protocol_version or MCP_PROTOCOL_VERSION,
            **auth_headers(connector, secret),
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        received = bytearray()
        truncated = False
        try:
            async with asyncio.timeout(CALL_SECONDS):
                async with self.http.stream(
                    "POST",
                    connector["base_url"],
                    headers=headers,
                    json=payload,
                ) as response:
                    async for chunk in response.aiter_bytes():
                        received.extend(chunk)
                        if len(received) > max_bytes:
                            truncated = True
                            del received[max_bytes:]
                            break
                    status = response.status_code
                    resp_headers = {k.lower(): v for k, v in response.headers.items()}
        except TimeoutError:
            return None, {}, "timeout", False
        except httpx.HTTPError as error:
            return None, {}, "connection_failed:" + type(error).__name__, False
        text = redact(received.decode("utf-8", "replace"), secret)
        return status, resp_headers, text, truncated

    async def _mcp_initialize(
        self, connector: dict, secret: str
    ) -> tuple[int | None, str | None, str, dict | None, str | None]:
        """Runs Streamable HTTP `initialize` + `notifications/initialized`.

        Returns `(http_status, session_id, protocol_version, server_info, error_code_or_text)`.
        """
        status, headers, body, _ = await self._mcp_post(
            connector,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "kubbiai", "version": "1.0.0"},
                },
            },
            secret,
            max_bytes=MCP_DISCOVERY_BYTES,
        )
        if status is None:
            return None, None, MCP_PROTOCOL_VERSION, None, body
        if status == 401:
            return status, None, MCP_PROTOCOL_VERSION, None, "mcp_auth_failed"
        if status == 403:
            return status, None, MCP_PROTOCOL_VERSION, None, "mcp_forbidden"
        if not 200 <= status < 300:
            return status, None, MCP_PROTOCOL_VERSION, None, f"mcp_http_{status}"
        try:
            parsed = parse_mcp_response(headers.get("content-type", ""), body, expected_id=1)
        except ConnectorError as error:
            return status, None, MCP_PROTOCOL_VERSION, None, error.code
        if "error" in parsed and parsed["error"] is not None:
            return status, None, MCP_PROTOCOL_VERSION, None, "mcp_initialize_failed"
        result = parsed.get("result") if isinstance(parsed.get("result"), dict) else {}
        session_id = headers.get("mcp-session-id")
        protocol_version = str(result.get("protocolVersion") or MCP_PROTOCOL_VERSION)
        server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else None
        # Best-effort initialized notification (spec allows 200/202/204; stateless servers may return 405).
        await self._mcp_post(
            connector,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            secret,
            session_id=session_id,
            protocol_version=protocol_version,
            max_bytes=4096,
        )
        return status, session_id, protocol_version, server_info, None

    async def discover_mcp(self, connector: dict, secret: str) -> tuple[int | None, dict | None, str | None]:
        """Discovers tools from a Remote MCP Server via `initialize` + `tools/list`.

        Returns `(http_status, discovery_payload | None, error_code | None)`.
        """
        status, session_id, protocol_version, server_info, err = await self._mcp_initialize(connector, secret)
        if err is not None:
            return status, None, err
        tools: list[dict] = []
        cursor: str | None = None
        for page in range(MAX_MCP_PAGES):
            request_id = page + 2
            params = {"cursor": cursor} if cursor else {}
            status, headers, body, truncated = await self._mcp_post(
                connector,
                {"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": params},
                secret,
                session_id=session_id,
                protocol_version=protocol_version,
                max_bytes=MCP_DISCOVERY_BYTES,
            )
            if status is None:
                return None, None, body
            if status == 401:
                return status, None, "mcp_auth_failed"
            if status == 403:
                return status, None, "mcp_forbidden"
            if not 200 <= status < 300:
                return status, None, f"mcp_http_{status}"
            if truncated:
                return status, None, "spec_too_large"
            try:
                parsed = parse_mcp_response(headers.get("content-type", ""), body, expected_id=request_id)
            except ConnectorError as error:
                return status, None, error.code
            if "error" in parsed and parsed["error"] is not None:
                return status, None, "mcp_tools_list_failed"
            result = parsed.get("result")
            if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
                return status, None, "mcp_invalid_tools"
            tools.extend(result["tools"])
            if len(tools) > MAX_MCP_TOOLS:
                return status, None, "too_many_operations"
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                break
            cursor = next_cursor
        return (
            status,
            {
                "protocol_version": protocol_version,
                "server_info": server_info,
                "tools": tools,
            },
            None,
        )

    async def call_mcp(
        self, connector: dict, operation_id: str, arguments: dict, secret: str
    ) -> tuple[int | None, str, bool]:
        """Executes a single MCP tool via Streamable HTTP `tools/call`."""
        status, session_id, protocol_version, _info, err = await self._mcp_initialize(connector, secret)
        if err is not None:
            return status, redact(err, secret), False
        status, headers, body, truncated = await self._mcp_post(
            connector,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": operation_id, "arguments": arguments},
            },
            secret,
            session_id=session_id,
            protocol_version=protocol_version,
            max_bytes=RESPONSE_BYTES,
        )
        if status is None:
            return None, redact(body, secret), False
        if not 200 <= status < 300:
            text = redact(body, secret)
            if truncated:
                text += "\n[response truncated at 64 KB]"
            return status, text, False
        try:
            parsed = parse_mcp_response(headers.get("content-type", ""), body, expected_id=2)
        except ConnectorError:
            text = redact(body, secret)
            if truncated:
                text += "\n[response truncated at 64 KB]"
            return status, text, False
        text, ok = format_mcp_result(parsed)
        text = redact(text, secret)
        if len(text.encode()) > RESPONSE_BYTES:
            text = (
                text.encode("utf-8")[:RESPONSE_BYTES].decode("utf-8", "ignore")
                + "\n[response truncated at 64 KB]"
            )
        elif truncated:
            text += "\n[response truncated at 64 KB]"
        return status, text, ok

    async def aclose(self):
        await self.http.aclose()
