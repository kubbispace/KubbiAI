"""HTTP routes of the saved dashboards (ADR 0012)."""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import Response

from kubbiai.platform.operations.application.dashboards import Dashboards
from kubbiai.platform.shared.adapters.http import API, Web, call, number
from kubbiai.platform.shared.domain.errors import Invalid


async def _body(request: Request) -> dict:
    try:
        raw = await request.json()
    except ValueError:
        raise Invalid("invalid_json") from None
    if not isinstance(raw, dict):
        raise Invalid("invalid_request")
    return raw


def install_dashboard_routes(app, web: Web, dashboards: Dashboards):
    base = API + "/dashboards"

    @app.get(base)
    async def listing(request: Request):
        return await call(dashboards.list, await web.actor(request))

    @app.post(base, status_code=201)
    async def create(request: Request):
        actor = await web.actor(request)
        return await call(dashboards.create, actor, await _body(request))

    @app.get(base + "/{dashboard_id}")
    async def get(dashboard_id: str, request: Request):
        return await call(dashboards.get, await web.actor(request), dashboard_id)

    @app.patch(base + "/{dashboard_id}")
    async def patch(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        return await call(dashboards.patch, actor, dashboard_id, await _body(request))

    @app.put(base + "/{dashboard_id}/definition")
    async def change(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        return await call(dashboards.change, actor, dashboard_id, await _body(request))

    @app.delete(base + "/{dashboard_id}", status_code=204)
    async def delete(dashboard_id: str, request: Request):
        await call(dashboards.delete, await web.actor(request), dashboard_id)
        return Response(status_code=204)

    @app.post(base + "/{dashboard_id}/data")
    async def data(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        return await dashboards.data(actor, dashboard_id, await _body(request))

    @app.post(base + "/{dashboard_id}/export")
    async def export(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        body = await _body(request)
        name, text = await dashboards.export_csv(actor, dashboard_id, body.get("filters"))
        return Response(
            "﻿" + text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
        )

    @app.put(base + "/{dashboard_id}/shares")
    async def share(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        return await call(dashboards.share, actor, dashboard_id, await _body(request))

    @app.get(base + "/{dashboard_id}/versions")
    async def versions(dashboard_id: str, request: Request):
        return await call(dashboards.versions, await web.actor(request), dashboard_id)

    @app.post(base + "/{dashboard_id}/versions/{version}/restore")
    async def restore(dashboard_id: str, version: str, request: Request):
        actor = await web.actor(request)
        return await call(dashboards.restore, actor, dashboard_id, number(version, "version"))

    @app.post(base + "/{dashboard_id}/duplicate", status_code=201)
    async def duplicate(dashboard_id: str, request: Request):
        return await call(dashboards.duplicate, await web.actor(request), dashboard_id)

    @app.post(base + "/{dashboard_id}/ask")
    async def ask(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        return await call(dashboards.ask, actor, dashboard_id, await _body(request))

    @app.post(base + "/{dashboard_id}/snapshots", status_code=201)
    async def snapshot(dashboard_id: str, request: Request):
        actor = await web.actor(request)
        return await dashboards.snapshot(actor, dashboard_id, await _body(request))

    @app.get(base + "/{dashboard_id}/snapshots")
    async def snapshots(dashboard_id: str, request: Request):
        return await call(dashboards.snapshots, await web.actor(request), dashboard_id)

    @app.get(API + "/dashboard-snapshots")
    async def inventory(request: Request):
        return await call(dashboards.all_snapshots, await web.actor(request))

    @app.get(API + "/dashboard-snapshots/{snapshot_id}")
    async def open_snapshot(snapshot_id: str, request: Request):
        return await call(dashboards.open_snapshot, await web.actor(request), snapshot_id)

    @app.delete(API + "/dashboard-snapshots/{snapshot_id}", status_code=204)
    async def delete_snapshot(snapshot_id: str, request: Request):
        await call(dashboards.delete_snapshot, await web.actor(request), snapshot_id)
        return Response(status_code=204)
