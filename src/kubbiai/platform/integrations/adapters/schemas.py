"""Request bodies of the integrations routes."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, JsonValue, SecretStr, field_validator

from kubbiai.models import Model
from kubbiai.platform.shared.adapters.schema import Text

OperationId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,96}$")]
Scalar = str | int | float | bool


class ConnectorIn(Model):
    name: Text
    kind: Literal["openapi", "mcp"] = "openapi"
    base_url: Annotated[str, Field(min_length=8, max_length=500)]
    spec: Annotated[str, Field(max_length=1_000_000)] = ""
    docs: Annotated[str, Field(max_length=100_000)] = ""
    auth_scheme: Literal["bearer", "header", "basic", "none"]
    auth_header: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")] | None = None
    team_id: int | None = None
    # Published to the whole organization's catalog (admin only, without team).
    published: bool = False

    @field_validator("auth_header")
    @classmethod
    def not_hop_by_hop(cls, value):
        # Headers that the HTTP client or the proxy owns cannot carry the credential.
        if value is not None and value.lower() in ("host", "content-length", "connection", "cookie"):
            raise ValueError("invalid_auth_header")
        return value


class ConnectorPatchIn(Model):
    name: Text | None = None
    base_url: Annotated[str, Field(min_length=8, max_length=500)] | None = None
    docs: Annotated[str, Field(max_length=100_000)] | None = None


class CredentialIn(Model):
    scope: Literal["user", "team"]
    value: SecretStr = Field(min_length=1, max_length=4096)

    @field_validator("value")
    @classmethod
    def printable(cls, value):
        # A header value cannot carry line breaks or control characters.
        if re.search(r"[\x00-\x1f\x7f]", value.get_secret_value()):
            raise ValueError("invalid_credential")
        return value


class CallIn(Model):
    operation_id: OperationId
    path_params: Annotated[dict[str, Scalar], Field(max_length=20)] = {}
    query: Annotated[dict[str, Scalar | list[Scalar]], Field(max_length=40)] = {}
    body: JsonValue = None
    arguments: dict[str, JsonValue] | None = None


class GitHubAppIn(Model):
    """The App the admin creates through GitHub's manifest flow (docs/github.md)."""

    owner: Literal["personal", "organization"]
    org: Annotated[str, Field(max_length=39)] | None = None
    name: Annotated[str, Field(min_length=2, max_length=34)]
    public: bool = False


class TeamRepoIn(Model):
    repo: Annotated[str, Field(min_length=3, max_length=201, pattern=r"^[\w.-]+/[\w.-]+$")]
