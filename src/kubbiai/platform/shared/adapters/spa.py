"""The platform SPA at /kubbi/app: served only to a valid gateway session, with the contract CSP."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from kubbiai.auth import AuthenticationError
from kubbiai.policy import Denied

APP_ROOT = Path(__file__).resolve().parents[3] / "static" / "app"


def app_csp(*form_targets: str) -> str:
    """The contract CSP. Forms post to this origin, plus the origins given: GitHub's web origin, where
    the admin's browser posts the GitHub App manifest (docs/github.md)."""
    targets = " ".join(["'self'", *form_targets])
    return (
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
        f"connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action {targets}; "
        "frame-ancestors 'none'"
    )


APP_CSP = app_csp()
MEDIA_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
}


def install_spa(app, gateway, platform, form_targets: tuple[str, ...] = ()):
    """`platform.app_root` is read on each request so tests and builds can point it elsewhere.
    `form_targets`: URLs whose origins forms may post to."""
    origins = [f"{u.scheme}://{u.netloc}" for u in map(urlsplit, form_targets) if u.scheme and u.netloc]
    csp = app_csp(*origins)

    def app_file(path: str) -> Path | None:
        root = platform.app_root.resolve()
        if not path:
            return None
        candidate = (root / path).resolve()
        if not candidate.is_relative_to(root) or any(part.startswith(".") for part in Path(path).parts):
            return None
        return candidate if candidate.is_file() else None

    async def spa(request: Request, path: str = ""):
        try:
            await asyncio.to_thread(gateway.session, request, csrf=False)
        except (Denied, ValueError, AuthenticationError):
            if Path(path).suffix:
                return JSONResponse({"detail": "authentication_required"}, status_code=401)
            # Back to the same screen after login, if it is a plain SPA route.
            back = "/kubbi/app" + (
                "/" + path if re.fullmatch(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*", path) else ""
            )
            return RedirectResponse("/kubbi/login?" + urlencode({"next": back}), status_code=302)
        index = platform.app_root / "index.html"
        if not await asyncio.to_thread(index.is_file):
            return HTMLResponse(
                '<!doctype html><html lang="en"><meta charset="utf-8"><title>KubbiAI Platform</title>'
                "<main><h1>KubbiAI Platform</h1><p>The web frontend has not been built in this environment. "
                "Build it with <code>make web</code> (output in src/kubbiai/static/app).</p></main>",
                status_code=404,
                headers={
                    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
                },
            )
        found = await asyncio.to_thread(app_file, path)
        if found is None and Path(path).suffix:
            return JSONResponse({"detail": "not_found"}, status_code=404)
        target = found or index
        content = await asyncio.to_thread(target.read_bytes)
        media = MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
        headers = {"Content-Security-Policy": csp} if media.startswith("text/html") else {}
        return Response(content, media_type=media, headers=headers)

    @app.get("/kubbi/app")
    async def spa_root(request: Request):
        return await spa(request)

    @app.get("/kubbi/app/{path:path}")
    async def spa_path(path: str, request: Request):
        return await spa(request, path)
