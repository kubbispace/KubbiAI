"""Dashboards the agent builds in the sandbox, shown beside the chat to their owner only.

The `kubbi` SDK posts a self-contained HTML page (inline scripts, styles and data). The gateway
keeps it for the owner's workspace and serves it inside a sandboxed iframe: an opaque origin,
so its scripts never reach the session cookie, the gateway API or the parent page, and a CSP
without network access, so model-written HTML cannot send investigation data anywhere.
"""

import asyncio
import secrets
import time

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

from kubbiai.policy import Denied

DASHBOARD_SECONDS = 7 * 86400
DASHBOARD_BYTES = 8_000_000
DASHBOARDS_PER_OWNER = 50
CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; "
    "style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; "
    "connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
)


def store_dashboard(gateway, workspace, title, html):
    if not isinstance(title, str) or not 1 <= len(title) <= 120:
        raise HTTPException(422, "invalid_title")
    if not isinstance(html, str) or not html.strip() or len(html.encode()) > DASHBOARD_BYTES:
        raise HTTPException(422, "invalid_html")
    owned = gateway.store.owned("dashboard", workspace.subject, workspace.id, DASHBOARDS_PER_OWNER)
    if len(owned) >= DASHBOARDS_PER_OWNER:
        raise HTTPException(429, "dashboard_limit")
    dashboard = secrets.token_urlsafe(24)
    gateway.store.put(
        "dashboard",
        {
            "subject": workspace.subject,
            "workspace": workspace.id,
            "id": dashboard,
            "title": title,
            "html": html,
            "created_at": time.time(),
        },
        time.time() + DASHBOARD_SECONDS,
        key=dashboard,
    )
    return {"id": dashboard, "url": workspace.public_url.rstrip("/") + "/kubbi/dashboards/" + dashboard}


def install_dashboards(app, gateway):
    def owner(request: Request):
        _, data = gateway.session(request)
        if not data.get("workspace"):
            raise Denied()
        workspace, _ = gateway.workspace(data["workspace"], data["subject"])
        if gateway.origin(request) != workspace.public_url.rstrip("/"):
            raise Denied()
        return workspace

    @app.get("/kubbi/dashboards")
    async def dashboards(request: Request):
        workspace = await asyncio.to_thread(owner, request)
        owned = await asyncio.to_thread(gateway.store.owned, "dashboard", workspace.subject, workspace.id)
        return {
            "data": [
                {"id": d["id"], "title": d["title"], "created_at": d["created_at"]}
                for d in sorted(owned, key=lambda d: d["created_at"], reverse=True)
            ]
        }

    @app.get("/kubbi/dashboards/{dashboard}")
    async def dashboard(dashboard: str, request: Request):
        workspace = await asyncio.to_thread(owner, request)
        try:
            data = await asyncio.to_thread(gateway.store.read, "dashboard", dashboard)
        except ValueError:
            raise Denied() from None
        if (data["subject"], data["workspace"]) != (workspace.subject, workspace.id):
            raise Denied()
        return HTMLResponse(data["html"], headers={"Content-Security-Policy": CSP})
