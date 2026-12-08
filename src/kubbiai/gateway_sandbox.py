"""Calls from a running sandbox script back to the gateway, as the workspace owner.

Each execution gets a ticket that lives only while it runs. With it the `kubbi` SDK in the
sandbox runs the workspace's queries exactly as the MCP query tool would: same session,
grants, IAM and job ownership. The routes answer only in-cluster calls: a request that came
through the ingress carries forwarding headers and is refused, so a leaked ticket is useless
outside the cluster even before it expires.
"""

import asyncio

from fastapi import Request, Response

from kubbiai.catalog import tool_definition
from kubbiai.gateway_dashboards import store_dashboard
from kubbiai.gateway_store import hashed
from kubbiai.policy import Denied

FORWARDED = ("x-forwarded-for", "x-real-ip", "x-forwarded-host", "forwarded")
CALLS_PER_RUN = 50


def install_sandbox(app, gateway):
    calls = gateway.sandbox_calls

    def caller(request: Request):
        if any(header in request.headers for header in FORWARDED):
            raise Denied()
        ticket = request.headers.get("authorization", "").removeprefix("Bearer ")
        try:
            data = gateway.store.read("sandbox_ticket", ticket)
        except ValueError:
            raise Denied() from None
        workspace = next(
            (w for w in gateway.config.workspaces() if w.id == data["workspace"] and w.enabled), None
        )
        if workspace is None or workspace.subject != data["subject"] or not gateway.config.model_enabled:
            raise Denied()
        workspace, asset = gateway.workspace(workspace.id, workspace.subject)
        gateway.active_access(workspace)
        return workspace, asset, hashed(ticket)

    def spend(key):
        # A script loops faster than the model: bound the queries of one execution.
        calls[key] += 1
        if calls[key] > CALLS_PER_RUN:
            raise Denied()

    @app.get("/kubbi/sandbox/context")
    async def context(request: Request):
        workspace, asset, _ = await asyncio.to_thread(caller, request)
        names = await asyncio.to_thread(gateway.tools, workspace, asset)
        return {"asset": asset.model_dump(), "tools": [tool_definition(n).describe() for n in names]}

    @app.post("/kubbi/sandbox/query")
    async def query(request: Request):
        workspace, asset, key = await asyncio.to_thread(caller, request)
        body = await request.json()
        names = await asyncio.to_thread(gateway.tools, workspace, asset)
        if not isinstance(body, dict) or body.get("tool") not in names:
            raise Denied()
        spend(key)
        return await gateway.query(workspace, body)

    @app.get("/kubbi/sandbox/jobs/{job_id}")
    async def job(job_id: str, request: Request):
        workspace, _, _ = await asyncio.to_thread(caller, request)
        return await gateway.fetch_job(workspace, job_id)

    @app.post("/kubbi/sandbox/dashboards")
    async def dashboard(request: Request):
        workspace, _, key = await asyncio.to_thread(caller, request)
        body = await request.json()
        if not isinstance(body, dict):
            raise Denied()
        spend(key)
        return await asyncio.to_thread(
            store_dashboard, gateway, workspace, body.get("title"), body.get("html")
        )

    @app.get("/kubbi/sandbox/jobs/{job_id}/artifact")
    async def artifact(job_id: str, request: Request):
        workspace, _, _ = await asyncio.to_thread(caller, request)
        content = await gateway.fetch_artifact(workspace, job_id)
        # A parquet export, or the whole output of a read longer than the model's preview.
        kind = "application/vnd.apache.parquet" if content.startswith(b"PAR1") else "application/octet-stream"
        return Response(content, media_type=kind)
