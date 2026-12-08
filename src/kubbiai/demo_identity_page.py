"""Account chooser of the synthetic OIDC identity provider for local demo mode.

Only served by --demo. It never asks for a password: each button signs in one synthetic user.
"""

import html
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from kubbiai.platform.shared.adapters.spa import APP_ROOT

AVATARS = Path(__file__).parent / "platform" / "demo_assets" / "avatars"
ACCOUNTS = (
    {
        "subject": "demo-po",
        "name": "Fernanda Lima",
        "email": "fernanda@demo.invalid",
        "detail": "Product Owner · Platform & Delivery",
        "photo": "fernanda-product",
    },
    {
        "subject": "demo-analyst",
        "name": "Alice Chen",
        "email": "alice@demo.invalid",
        "detail": "Tech Lead · Platform & Admin",
        "photo": "alice-chen",
    },
    {
        "subject": "demo-other",
        "name": "Bob Silva",
        "email": "bob@demo.invalid",
        "detail": "Software Engineer · Dev & AppSec",
        "photo": "bob-silva",
    },
    {
        "subject": "demo-secops",
        "name": "Diego Ferraz",
        "email": "diego@demo.invalid",
        "detail": "SecOps Engineer · Firewalls & Playbooks",
        "photo": "diego-secops",
    },
    {
        "subject": "demo-soc",
        "name": "Rafael Tanaka",
        "email": "rafael@demo.invalid",
        "detail": "SOC Analyst · 24x7 SIEM & EDR Triage",
        "photo": "rafael-secops",
    },
)
FONT_WEIGHTS = ("400", "700", "900")
# Inline styles only (no scripts); the post may redirect to either demo origin of the gateway.
CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; font-src 'self'; "
    "form-action 'self' http://127.0.0.1:8081 http://localhost:8081; frame-ancestors 'none'; base-uri 'none'"
)

STYLE = (Path(__file__).parent / "demo_identity.css").read_text()
CHEVRON = (
    '<svg class="go" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">'
    '<path d="m9 6 6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def account_chooser(fields: dict[str, str]) -> HTMLResponse:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">' for k, v in fields.items()
    )
    accounts = "".join(
        f'<button name="subject" value="{a["subject"]}" '
        f'aria-label="Sign in as {html.escape(a["name"])}, {html.escape(a["detail"])}">'
        f'<img src="/avatar/{a["photo"]}.jpg" alt="" width="44" height="44">'
        f'<span class="who"><strong>{html.escape(a["name"])}</strong>'
        f"<small>{html.escape(a['detail'])}</small></span>{CHEVRON}</button>"
        for a in ACCOUNTS
    )
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Sign in · KubbiAI (demo)</title>"
        f"<style>{STYLE}</style></head><body>"
        '<div class="badge">Local demo environment</div>'
        '<main><p class="brand">Kubbi<span>AI</span></p>'
        "<h1>Sign in</h1>"
        '<p class="lead">Choose a demo account to continue. In production, this step delegates to your '
        "organization's OIDC identity provider.</p>"
        f'<form method="post" action="/authorize">{hidden}{accounts}</form>'
        '<p class="note">Synthetic data only. No password is requested on this screen.</p></main>'
        "<footer>KubbiAI · Open-Source Agent Platform</footer>"
        "</body></html>"
    )
    return HTMLResponse(page, headers={"Content-Security-Policy": CSP, "Referrer-Policy": "no-referrer"})


def avatar(name: str) -> FileResponse:
    allowed = {a["photo"] for a in ACCOUNTS}
    path = AVATARS / f"{name}.jpg"
    if name not in allowed or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


def font(weight: str) -> FileResponse:
    # The SPA build ships Nunito Sans (OFL) with hashed names; reuse it instead of a CDN.
    if weight not in FONT_WEIGHTS:
        raise HTTPException(404)
    found = sorted((APP_ROOT / "assets").glob(f"nunito-sans-latin-{weight}-normal-*.woff2"))
    if not found:
        raise HTTPException(404)
    return FileResponse(found[0], media_type="font/woff2", headers={"Cache-Control": "public, max-age=86400"})
