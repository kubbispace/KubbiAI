from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Literal

import httpx
from pydantic import Field, SecretStr, ValidationError

from kubbiai.errors import ToolError
from kubbiai.models import (
    AlertRecord,
    Asset,
    HexID,
    HostRecord,
    JobRequest,
    Model,
    ToolResult,
    VulnerabilityRecord,
)

REGIONS = {
    "us-1": "https://api.crowdstrike.com",
    "us-2": "https://api.us-2.crowdstrike.com",
    "eu-1": "https://api.eu-1.crowdstrike.com",
}
READ_ROUTES = {
    ("GET", "/devices/entities/devices/v2"),
    ("GET", "/alerts/queries/alerts/v2"),
    ("POST", "/alerts/entities/alerts/v2"),  # POST retrieves details; it is an Alerts:READ endpoint.
    ("GET", "/spotlight/combined/vulnerabilities/v1"),
}


class Credentials(Model):
    client_id: SecretStr = Field(min_length=1)
    client_secret: SecretStr = Field(min_length=1)


class Connection(Model):
    region: Literal["us-1", "us-2", "eu-1"]
    cid: HexID
    credential_file: Path


class ConnectionMap(Model):
    tenants: dict[str, Connection]


def short(value) -> str:
    return str(value or "")[:512]


def resources(payload: dict) -> list:
    result = payload.get("resources")
    if not isinstance(result, list) or len(result) > 100:
        raise ToolError("invalid_response")
    return result


class FalconClient:
    """REST-only client. Routes and FQL are constructed by code, never supplied by a model."""

    def __init__(self, connection: Connection, client: httpx.AsyncClient):
        self.connection = connection
        self.client = client
        self._token: str | None = None
        self._expires = 0.0
        self._credentials: Credentials | None = None
        self._lock = asyncio.Lock()

    async def _json(self, method: str, route: str, **kwargs) -> tuple[int, dict, dict]:
        try:
            async with self.client.stream(
                method, REGIONS[self.connection.region] + route, **kwargs
            ) as response:
                chunks = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 2_000_000:
                        raise ToolError("invalid_response")
                    chunks.append(chunk)
                # Never include upstream response/error bodies in logs or exceptions.
                if response.status_code not in (200, 201):
                    return response.status_code, {}, dict(response.headers)
                payload = json.loads(b"".join(chunks))
                if not isinstance(payload, dict):
                    raise ToolError("invalid_response")
                return response.status_code, payload, dict(response.headers)
        except httpx.TimeoutException:
            raise ToolError("upstream_timeout") from None
        except httpx.HTTPError:
            raise ToolError("upstream_error") from None
        except (ValueError, UnicodeError):
            raise ToolError("invalid_response") from None

    async def _access_token(self) -> str:
        async with self._lock:
            try:
                credentials = Credentials.model_validate_json(self.connection.credential_file.read_text())
            except (OSError, ValueError):
                raise ToolError("credentials_unavailable") from None
            if self._token and time.monotonic() < self._expires and credentials == self._credentials:
                return self._token
            status, payload, _ = await self._json(
                "POST",
                "/oauth2/token",
                data={
                    "client_id": credentials.client_id.get_secret_value(),
                    "client_secret": credentials.client_secret.get_secret_value(),
                },
            )
            token = payload.get("access_token")
            ttl = payload.get("expires_in")
            if status not in (200, 201) or not isinstance(token, str) or not token:
                raise ToolError("credentials_unavailable")
            if not isinstance(ttl, (int, float)) or ttl <= 0:
                raise ToolError("invalid_response")
            self._token = token
            self._credentials = credentials
            self._expires = time.monotonic() + ttl - min(30, ttl / 10)
            return token

    async def _read(self, method: str, route: str, **kwargs) -> dict:
        if (method, route) not in READ_ROUTES:
            raise ToolError("policy_denied")
        refreshed = False
        for attempt in range(3):
            token = await self._access_token()
            status, payload, headers = await self._json(
                method,
                route,
                headers={"Authorization": f"Bearer {token}"},
                **kwargs,
            )
            if status == 200:
                if payload.get("errors"):
                    raise ToolError("upstream_error")
                return payload
            if status == 401 and not refreshed:
                self._expires = 0
                refreshed = True
                continue
            if status == 429 or status in (500, 502, 503, 504):
                if attempt == 2:
                    raise ToolError("rate_limited" if status == 429 else "upstream_error")
                try:
                    delay = float(headers.get("retry-after", 2**attempt))
                except ValueError:
                    raise ToolError("rate_limited") from None
                if not 0 <= delay <= 5:
                    raise ToolError("rate_limited")
                await asyncio.sleep(delay)
                continue
            raise ToolError("upstream_error")
        raise ToolError("upstream_error")

    @staticmethod
    def _scope(asset: Asset, aid, cid):
        if aid != asset.aid or cid != asset.cid:
            raise ToolError("scope_mismatch")

    async def execute(self, asset: Asset, request: JobRequest) -> ToolResult:
        if self.connection.cid != asset.cid:
            raise ToolError("scope_mismatch")
        try:
            # Verify the host's actual CID before every query, including queries with zero results.
            payload = await self._read("GET", "/devices/entities/devices/v2", params={"ids": asset.aid})
            hosts = resources(payload)
            if len(hosts) != 1:
                raise ToolError("scope_mismatch")
            host = hosts[0]
            self._scope(asset, host.get("device_id"), host.get("cid"))
            if request.tool == "crowdstrike.host":
                return ToolResult(
                    source="crowdstrike",
                    observed_at=time.time(),
                    records=[
                        HostRecord(
                            aid=asset.aid,
                            cid=asset.cid,
                            hostname=short(host.get("hostname")),
                            platform=short(host.get("platform_name")),
                            status=short(host.get("status")),
                            last_seen=short(host.get("last_seen")),
                        )
                    ],
                )
            if request.tool == "crowdstrike.alerts":
                offset = int(request.cursor or "0")
                query = await self._read(
                    "GET",
                    "/alerts/queries/alerts/v2",
                    params={
                        "filter": f"device.device_id:'{asset.aid}'",
                        "limit": request.limit,
                        "offset": offset,
                    },
                )
                ids = resources(query)
                if any(not isinstance(value, str) or not value or len(value) > 512 for value in ids):
                    raise ToolError("invalid_response")
                if len(ids) > request.limit:
                    raise ToolError("invalid_response")
                records = []
                if ids:
                    details = await self._read(
                        "POST", "/alerts/entities/alerts/v2", json={"composite_ids": ids}
                    )
                    for alert in resources(details):
                        self._scope(asset, alert.get("device", {}).get("device_id"), alert.get("cid"))
                        alert_id = alert.get("composite_id")
                        if alert_id not in ids:
                            raise ToolError("invalid_response")
                        records.append(
                            AlertRecord(
                                aid=asset.aid,
                                cid=asset.cid,
                                id=alert_id,
                                name=short(alert.get("name")),
                                severity=short(alert.get("severity_name", alert.get("severity"))),
                                status=short(alert.get("status")),
                                timestamp=short(alert.get("timestamp")),
                            )
                        )
                    if len(records) != len(ids) or len({r.id for r in records}) != len(ids):
                        raise ToolError("invalid_response")
                total = query.get("meta", {}).get("pagination", {}).get("total", offset + len(ids))
                next_offset = offset + len(ids)
                cursor = str(next_offset) if ids and next_offset < int(total) else None
                return ToolResult(
                    source="crowdstrike", observed_at=time.time(), records=records, next_cursor=cursor
                )
            payload = await self._read(
                "GET",
                "/spotlight/combined/vulnerabilities/v1",
                params={
                    "filter": f"aid:'{asset.aid}'",
                    "limit": request.limit,
                    **({"after": request.cursor} if request.cursor else {}),
                    "facet": "cve",
                },
            )
            records = []
            for item in resources(payload):
                self._scope(asset, item.get("aid"), item.get("cid"))
                cve = item.get("cve") or {}
                records.append(
                    VulnerabilityRecord(
                        aid=asset.aid,
                        cid=asset.cid,
                        id=short(item["id"]),
                        cve=short(cve.get("id")),
                        severity=short(cve.get("severity")),
                        status=short(item.get("status")),
                        updated_at=short(item.get("updated_timestamp")),
                    )
                )
            cursor = payload.get("meta", {}).get("pagination", {}).get("after") or None
            if len(records) > request.limit or (cursor and cursor == request.cursor):
                raise ToolError("invalid_response")
            return ToolResult(
                source="crowdstrike", observed_at=time.time(), records=records, next_cursor=cursor
            )
        except (ValidationError, ValueError, TypeError, KeyError, AttributeError):
            raise ToolError("invalid_response") from None


class FalconFactory:
    def __init__(self, path: Path, client: httpx.AsyncClient):
        self.path = path
        self.client = client
        self._clients: dict[str, FalconClient] = {}

    def for_asset(self, asset: Asset) -> FalconClient:
        try:
            config = ConnectionMap.model_validate_json(self.path.read_text())
            connection = config.tenants[asset.tenant]
        except (OSError, ValueError, KeyError):
            raise ToolError("credentials_unavailable") from None
        if asset.tenant not in self._clients or self._clients[asset.tenant].connection != connection:
            self._clients[asset.tenant] = FalconClient(connection, self.client)
        return self._clients[asset.tenant]


async def demo_result(asset: Asset, request: JobRequest) -> ToolResult:
    """Synthetic, clearly labeled evidence; no fallback from production to this mode."""
    match request.tool:
        case "crowdstrike.host":
            records = [
                HostRecord(
                    aid=asset.aid,
                    cid=asset.cid,
                    hostname=asset.label,
                    platform="Linux",
                    status="normal",
                    last_seen="2026-10-08T12:00:00Z",
                )
            ]
        case "crowdstrike.alerts":
            records = [
                AlertRecord(
                    aid=asset.aid,
                    cid=asset.cid,
                    id="demo-alert-1",
                    name="Synthetic detection for demo",
                    severity="medium",
                    status="new",
                    timestamp="2026-10-08T12:00:00Z",
                )
            ]
        case "crowdstrike.vulnerabilities":
            records = [
                VulnerabilityRecord(
                    aid=asset.aid,
                    cid=asset.cid,
                    id="demo-vulnerability-1",
                    cve="DEMO-CVE",
                    severity="medium",
                    status="open",
                )
            ]
    return ToolResult(source="demo", observed_at=time.time(), records=[] if request.cursor else records)
