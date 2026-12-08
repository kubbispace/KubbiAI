"""HTTP routes of the alert sources (ADR 0009). Secrets go in, never out."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import Request
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.integrations.application.alert_sources import AlertSources
from kubbiai.platform.integrations.domain.artex_webhook import MAX_WEBHOOK_BYTES
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Invalid

Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]
Value = Annotated[str, Field(max_length=2000)]
Kind = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")]
Severity = Literal["informational", "low", "medium", "high", "critical"]
ItemType = Literal["siem_alert", "incident"]


Zone = Annotated[str, Field(pattern=r"^$|^[a-z0-9][a-z0-9_-]{0,39}$")]


class SourceIn(Model):
    kind: Kind
    team_id: int
    zone: Zone | None = None
    edge: Zone | None = None
    read_alerts: bool | None = None
    name: Annotated[str, Field(max_length=120)] | None = None
    item_type: ItemType | None = None
    min_severity: Severity | None = None
    config: dict[Key, Value] = {}
    secrets: dict[Key, Value] = {}
    enabled: bool = True
    create_sla: bool = False


class SourcePatch(Model):
    zone: Zone | None = None
    edge: Zone | None = None
    read_alerts: bool | None = None
    name: Annotated[str, Field(max_length=120)] | None = None
    item_type: ItemType | None = None
    min_severity: Severity | None = None
    config: dict[Key, Value] = {}
    secrets: dict[Key, Value] = {}
    enabled: bool | None = None
    create_sla: bool = False
    version: int | None = None


class TestIn(Model):
    source_id: int | None = None
    kind: Kind | None = None
    team_id: int | None = None
    config: dict[Key, Value] = {}
    secrets: dict[Key, Value] = {}


def install_alert_routes(app, web: Web, service: AlertSources):
    base = API + "/integrations/alert-sources"

    @app.get(base)
    async def catalog(request: Request):
        return await call(service.catalog, await web.actor(request))

    @app.post(base, status_code=201)
    async def create(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SourceIn)
        return await call(service.create, actor, body.model_dump(exclude_none=True))

    @app.patch(base + "/{source_id}")
    async def patch(source_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, SourcePatch)
        return await call(
            service.patch, actor, number(source_id, "source_id"), body.model_dump(exclude_none=True)
        )

    @app.delete(base + "/{source_id}", status_code=204)
    async def delete(source_id: str, request: Request):
        actor = await web.actor(request)
        await call(service.delete, actor, number(source_id, "source_id"))

    @app.post(base + "/test")
    async def test(request: Request):
        actor = await web.actor(request)
        body = await parse(request, TestIn)
        return await service.test(actor, body.model_dump(exclude_none=True))

    @app.post(base + "/{source_id}/read")
    async def read_now(source_id: str, request: Request):
        actor = await web.actor(request)
        return await service.read_now(actor, number(source_id, "source_id"))

    @app.post(base + "/{source_id}/webhook")
    async def webhook(source_id: str, request: Request):
        sid = number(source_id, "source_id")
        raw = await request.body()
        if len(raw) > MAX_WEBHOOK_BYTES:
            raise Invalid("webhook_payload_too_large")
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            raise Invalid("invalid_json") from None
        return await call(
            service.ingest_webhook,
            sid,
            payload,
            header_secret=request.headers.get("x-webhook-secret"),
            authorization=request.headers.get("authorization"),
        )
