import asyncio
import json
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, SecretStr, field_validator, model_validator

from kubbiai.errors import ToolError
from kubbiai.models import Asset, Edge, Model, Name

FieldName = Annotated[str, Field(pattern=r"^[a-zA-Z@_][a-zA-Z0-9_.@-]{0,127}$")]
IndexName = Annotated[str, Field(pattern=r"^[a-z.][a-z0-9_.-]{0,254}$")]


class ServiceConnection(Model):
    provider: Literal["inventory", "cloudflare", "elasticsearch", "kibana"]
    tenant: Name
    edge: Edge
    base_url: str
    credential_file: Path
    indices: list[IndexName] = Field(default_factory=list)
    space: Name | None = None
    scope_tag: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")] | None = None
    tenant_field: FieldName = "labels.tenant_id"
    edge_field: FieldName = "labels.edge"
    host_field: FieldName = "host.name"
    tenant_value: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    edge_value: Annotated[str, Field(min_length=1, max_length=128)] | None = None

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value):
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or "%" in url.path
            or ".." in url.path.split("/")
        ):
            raise ValueError("integration base URL must be an operator-configured HTTPS origin/base path")
        return value.rstrip("/")

    @model_validator(mode="after")
    def complete_scope(self):
        if self.provider == "elasticsearch" and (
            not self.indices or any(i in (".", "..", "_all") for i in self.indices)
        ):
            raise ValueError("Elasticsearch requires explicit index/data-stream aliases without wildcards")
        if self.provider == "kibana" and (not self.space or not self.scope_tag):
            raise ValueError("Kibana requires a space and a scope tag")
        return self


class ServiceConnections(Model):
    bindings: list[ServiceConnection]

    @model_validator(mode="after")
    def unique_bindings(self):
        if len({(b.provider, b.tenant, b.edge) for b in self.bindings}) != len(self.bindings):
            raise ValueError("duplicate integration binding")
        return self


class HttpCredentials(Model):
    scheme: Literal["Bearer", "ApiKey", "Basic"]
    value: SecretStr = Field(min_length=1, max_length=16384)


def scope(asset: Asset) -> dict:
    return {"asset_id": asset.id, "tenant": asset.tenant, "edge": asset.edge}


def text(value) -> str:
    return str(value or "")[:512]


class ServiceClient:
    def __init__(self, connection: ServiceConnection, http: httpx.AsyncClient):
        self.connection = connection
        self.http = http

    async def read(self, method: str, path: str, **kwargs) -> dict:
        # This method is private to adapters. The agent cannot select method, path, or headers.
        if method not in ("GET", "POST") or not path.startswith("/") or path.startswith("//"):
            raise ToolError("policy_denied")
        try:
            credentials = HttpCredentials.model_validate_json(self.connection.credential_file.read_text())
        except (OSError, ValueError):
            raise ToolError("credentials_unavailable") from None
        headers = {
            "Authorization": f"{credentials.scheme} {credentials.value.get_secret_value()}",
            "Accept": "application/json",
            "kbn-xsrf": "kubbiai",
        }
        for attempt in range(3):
            try:
                async with self.http.stream(
                    method, self.connection.base_url + path, headers=headers, **kwargs
                ) as response:
                    if response.status_code == 429 or response.status_code in (500, 502, 503, 504):
                        code = "rate_limited" if response.status_code == 429 else "upstream_error"
                        if attempt == 2:
                            raise ToolError(code)
                        try:
                            delay = float(response.headers.get("Retry-After", 2**attempt))
                        except ValueError:
                            raise ToolError(code) from None
                        if not 0 <= delay <= 5:
                            raise ToolError(code)
                    elif response.status_code != 200:
                        raise ToolError("upstream_error")
                    else:
                        chunks, size = [], 0
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > 2_000_000:
                                raise ToolError("invalid_response")
                            chunks.append(chunk)
                        payload = json.loads(b"".join(chunks))
                        if not isinstance(payload, dict):
                            raise ToolError("invalid_response")
                        if payload.get("errors") or payload.get("error"):
                            raise ToolError("upstream_error")
                        return payload
            except httpx.TimeoutException:
                raise ToolError("upstream_timeout") from None
            except httpx.HTTPError:
                raise ToolError("upstream_error") from None
            except (ValueError, UnicodeError):
                raise ToolError("invalid_response") from None
            await asyncio.sleep(delay)
        raise ToolError("upstream_error")


class ServiceFactory:
    def __init__(self, path: Path, http: httpx.AsyncClient):
        self.path, self.http = path, http

    def for_asset(self, provider: str, asset: Asset) -> ServiceClient:
        try:
            configuration = ServiceConnections.model_validate_json(self.path.read_text())
        except (ValueError, OSError):
            raise ToolError("credentials_unavailable") from None
        binding = next(
            (
                b
                for b in configuration.bindings
                if (b.provider, b.tenant, b.edge) == (provider, asset.tenant, asset.edge)
            ),
            None,
        )
        if binding is None:
            raise ToolError("policy_denied")
        return ServiceClient(binding, self.http)
