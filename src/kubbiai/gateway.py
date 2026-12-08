"""OIDC entry point and authenticated proxy for dedicated OpenCode workspaces."""

import asyncio
import base64
import collections
import contextlib
import hashlib
import hmac
import html
import json
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from kubbiai.auth import AuthenticationError, Authenticator, caller_context
from kubbiai.errors import reason
from kubbiai.gateway_config import GatewaySettings
from kubbiai.gateway_store import GatewayStore, SessionLimit, hashed
from kubbiai.models import Model
from kubbiai.policy import Denied, PolicyStore, asset_by_id, fingerprint, identity, permits

COOKIE = "kubbiai_session"
# Dashboards from the sandbox carry their own inline scripts and data.
BODY_LIMITS = {
    "/kubbi/sandbox/dashboards": 8_500_000,
    "/kubbi/platform/api/connectors": 1_200_000,
    "/kubbi/platform/github/webhook": 5_000_000,
}
# Knowledge uploads: 20 MB files plus the multipart envelope.
KNOWLEDGE_UPLOAD = re.compile(r"/kubbi/platform/api/knowledge/resources(/\d{1,12}/versions)?")
WORK_ATTACHMENT = re.compile(r"/kubbi/platform/api/work/items/[A-Z][A-Z0-9]{0,15}-\d{1,9}/attachments")


# Model gateway (ADR 0006): long contexts; the proxy itself refuses above 8 MB with its own error.
MODEL_PROXY = "/kubbi/platform/model/"
PROMPT = re.compile(r"api/session/([A-Za-z0-9_-]{1,160})/prompt")


def body_limit(path: str) -> int:
    if KNOWLEDGE_UPLOAD.fullmatch(path) or WORK_ATTACHMENT.fullmatch(path):
        return 21_000_000
    if path.startswith(MODEL_PROXY):
        return 8_500_000
    # Edge executors (ADR 0010) send back a tool's answer, bounded by the runtime at 8 MB.
    if path.startswith("/kubbi/platform/executors/"):
        return 8_500_000
    # Code runners (ADR 0016) send stdout, stderr and up to 2 MB of ./saida files in base64.
    if path.startswith("/kubbi/platform/code-runners/jobs/"):
        return 3_200_000
    return BODY_LIMITS.get(path, 256_000)


async def prompt_model(app, subject: str, session_id: str, raw: bytes) -> tuple[bytes, dict]:
    """The `/prompt` of a Pi workspace: the person's `model_choice` comes out, and the model the
    gateway resolved (area SOC) goes in with a fresh run ticket. The runtime never sees a key."""
    from kubbiai.platform.shared.domain.errors import DomainError

    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(422, "invalid_json") from None
    if not isinstance(data, dict):
        raise HTTPException(422, "invalid_json")
    choice = data.pop("model_choice", None)
    if choice is not None and not (
        isinstance(choice, dict)
        and isinstance(choice.get("provider_id"), int)
        and isinstance(choice.get("model"), str)
        and len(choice["model"]) <= 160
    ):
        raise HTTPException(422, "invalid_model_choice")
    try:
        model = await asyncio.to_thread(app.state.platform.models.prompt_model, subject, session_id, choice)
    except DomainError as error:
        raise HTTPException(error.status, error.code) from None
    return json.dumps(data).encode(), model


SESSION_PATH = re.compile(r"api/session/([A-Za-z0-9_-]{1,160})(/[a-z]+)?")
TICKET_NEEDED = (b'"ticket":"required"', b'"ticket_required":true')


def sessions_needing_ticket(path: str, value) -> list[str]:
    """Sessions the runtime marks `ticket_required` in a list, a session or its `/context`."""
    items = value if isinstance(value, list) else (value.get("data") if isinstance(value, dict) else None)
    if not isinstance(items, list):
        items = [value]
    found = [
        i["id"]
        for i in items
        if isinstance(i, dict) and i.get("ticket_required") is True and isinstance(i.get("id"), str)
    ]
    own = SESSION_PATH.fullmatch(path)
    if own and isinstance(value, dict) and value.get("ticket_required") is True:
        found.append(own[1])
    return list(dict.fromkeys(found))


def listed_sessions(path: str, value) -> list[dict]:
    """The investigations in a runtime answer (`{data: [...]}` of the list, `{data: {...}}` of one
    session or its `/context`), to add `platform_model` to each."""
    own = SESSION_PATH.fullmatch(path)
    if path != "api/session" and not (own and own[2] in (None, "/context")):
        return []
    data = value.get("data") if isinstance(value, dict) else None
    items = data if isinstance(data, list) else [data]
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)]


async def watch_tickets(chunks, needed):
    """Passes an SSE stream through and calls `needed()` when the runtime asks for a ticket."""
    async for chunk in chunks:
        if any(marker in chunk.replace(b" ", b"") for marker in TICKET_NEEDED):
            needed()
        yield chunk


PRIVATE_CACHE = ("/kubbi/platform/api/avatars/", "/kubbi/platform/api/code/files/")
log = logging.getLogger("kubbiai.gateway")
FLOW_COOKIE = "kubbiai_login"


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def logout_csrf(token: str) -> str:
    return hmac.new(token.encode(), b"kubbiai-logout", hashlib.sha256).hexdigest()


def loopback_callback(value):
    url = urlsplit(value)
    if (
        url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.path != "/callback"
        or url.query
        or url.fragment
        or url.username
        or url.password
    ):
        raise ValueError("invalid_loopback_callback")
    return value


# The page after "Sair": it does not send the person straight back to the SSO, which would sign them in
# again at once while the corporate SSO session lives. Inline style allowed only by its hash.
SIGNED_OUT_STYLE = (
    ":root{color-scheme:light dark;--bg:#f2f6f9;--card:#fff;--fg:#1a1a1a;--muted:#5e5e5e;"
    "--primary:#0897e9;--border:#bac0c6}"
    "@media (prefers-color-scheme:dark){:root{--bg:#0f1418;--card:#171d23;--fg:#e9eef2;--muted:#a9b3bd;"
    "--primary:#2aa6ee;--border:#3a454f}}"
    "body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--fg);"
    "font:15px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif}"
    "main{box-sizing:border-box;width:min(360px,calc(100vw - 32px));padding:32px;text-align:center;"
    "background:var(--card);border:1px solid var(--border);border-radius:12px}"
    "h1{margin:0 0 4px;font-size:20px}p{margin:0 0 24px;color:var(--muted)}"
    "a{display:inline-block;padding:10px 18px;border-radius:8px;background:var(--primary);color:#fff;"
    "font-weight:600;text-decoration:none}"
    "a:focus-visible{outline:2px solid var(--primary);outline-offset:2px}"
)
SIGNED_OUT_CSP = (
    "default-src 'none'; style-src 'sha256-"
    + base64.b64encode(hashlib.sha256(SIGNED_OUT_STYLE.encode()).digest()).decode()
    + "'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
)


def signed_out_page():
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>KubbiAI</title><style>{SIGNED_OUT_STYLE}</style>"
        "<main><h1>Signed out</h1><p>Your KubbiAI session has ended.</p>"
        '<a href="/kubbi/login?next=/kubbi/app">Sign in again</a></main></html>',
        headers={"Content-Security-Policy": SIGNED_OUT_CSP},
    )


def page(title, body, form_action=()):
    # form-action also governs the redirect that follows a submission.
    targets = " ".join(("'self'", *form_action))
    # base-uri and frame-ancestors have no default-src fallback: deny them explicitly.
    csp = f"default-src 'none'; form-action {targets}; frame-ancestors 'none'; base-uri 'none'"
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><main><h1>{html.escape(title)}</h1>{body}</main></html>",
        headers={"Content-Security-Policy": csp},
    )


class Gateway:
    def __init__(
        self,
        settings,
        config,
        *,
        api_transport=None,
        oidc_transport=None,
        upstream_transport=None,
        iam_transport=None,
        sandbox_transport=None,
        platform_model_transport=None,
        platform_connector_transport=None,
        platform_github_transport=None,
    ):
        self.settings, self.config = settings, config
        self.platform_transports = {
            "model_transport": platform_model_transport,
            "connector_transport": platform_connector_transport,
            "github_transport": platform_github_transport,
        }
        self.store = GatewayStore(config)
        self.policy = PolicyStore(settings.policy_file)
        self.auth = Authenticator(settings)
        id_config = {"audience": config.oidc_client_id, "auth_provider": "oidc"}
        self.id_auth = Authenticator(settings.model_copy(update=id_config))
        self.api = httpx.AsyncClient(
            base_url=settings.api_url,
            transport=api_transport,
            verify=settings.tls_context(mtls=True),
            timeout=httpx.Timeout(15, read=settings.job_wait_seconds + 10),
            limits=httpx.Limits(max_connections=220, max_keepalive_connections=100),
            trust_env=False,
        )
        self.oidc = httpx.AsyncClient(
            transport=oidc_transport, verify=settings.tls_context(), timeout=15, trust_env=False
        )
        self.upstream = httpx.AsyncClient(
            transport=upstream_transport,
            verify=settings.tls_context(),
            timeout=httpx.Timeout(15, read=config.upstream_timeout),
            trust_env=False,
            limits=httpx.Limits(max_connections=120, max_keepalive_connections=40),
        )
        self.upstream_streams = httpx.AsyncClient(
            transport=upstream_transport,
            verify=settings.tls_context(),
            timeout=httpx.Timeout(15, read=config.upstream_timeout),
            trust_env=False,
            limits=httpx.Limits(max_connections=220, max_keepalive_connections=20),
        )
        # The sandbox runs one script at a time; a queued call waits for the ones ahead of it.
        self.sandbox = httpx.AsyncClient(
            transport=sandbox_transport, timeout=httpx.Timeout(30, read=330), trust_env=False
        )
        # Queries made by the running sandbox script, per execution ticket.
        self.sandbox_calls = collections.Counter()

    def origin(self, request):
        origins = [self.config.public_url] + [w.public_url for w in self.config.workspaces()]
        for origin in origins:
            if request.headers.get("host", "").lower() == urlsplit(origin).netloc.lower():
                return origin.rstrip("/")
        raise Denied()

    def workspace(self, workspace_id, subject):
        workspace = next(
            (
                w
                for w in self.config.workspaces()
                if w.id == workspace_id and w.enabled and w.subject == subject
            ),
            None,
        )
        if workspace is None:
            raise Denied()
        policy = self.policy.load()
        if identity(policy, subject).kind != "human":
            raise Denied()
        asset = asset_by_id(policy, workspace.asset_id)
        if workspace.engine == "pi" and workspace.isolation_group != asset.tenant:
            raise Denied()
        if not permits(policy, subject, asset.tenant, asset.edge, "analyst"):
            raise Denied()
        from kubbiai.catalog import enabled_definitions

        available = [
            d.name
            for d in enabled_definitions(self.settings)
            if d.supports(asset) and permits(policy, subject, asset.tenant, asset.edge, "analyst", d.name)
        ]
        bound = self.store.binding(workspace.id, subject, fingerprint(asset), available)
        if (
            bound["subject"] != subject
            or bound["asset_fingerprint"] != fingerprint(asset)
            or not bound["tools"]
            or not set(bound["tools"]).issubset(available)
        ):
            raise Denied()
        return workspace, asset

    def tools(self, workspace, asset):
        return self.store.binding(workspace.id, workspace.subject, fingerprint(asset), [])["tools"]

    def authorize_workspace(self, principal, workspace, asset):
        return None

    def validate_session(self, data):
        principal = self.auth.verify(data["access_token"]).model_copy(update=data.get("caller", {}))
        if (
            principal.subject != data["subject"]
            or identity(self.policy.load(), principal.subject).kind != "human"
        ):
            raise Denied()
        if data.get("parent"):
            self.store.read("session", data["parent"], digest=True)
        if data.get("workspace"):
            workspace, asset = self.workspace(data["workspace"], principal.subject)
            if fingerprint(asset) != data["asset_fingerprint"]:
                raise Denied()
            self.authorize_workspace(principal, workspace, asset)
        return principal

    def session(self, request, *, csrf=True, validate=True):
        token = request.headers.get("authorization", "")
        cookie = False
        if token.startswith("Bearer "):
            token = token[7:]
        elif token.startswith("Basic "):
            decoded = base64.b64decode(token[6:], validate=True).decode()
            user, sep, token = decoded.partition(":")
            if user != "opencode" or not sep:
                raise Denied()
        else:
            token = request.cookies.get(COOKIE, "")
            cookie = True
        if not token or len(token) > 256:
            raise Denied()
        data = self.store.read("session", token)
        data["caller"] = caller_context(request)
        if validate:
            self.validate_session(data)
        if cookie and csrf and request.method not in ("GET", "HEAD"):
            if request.headers.get("origin") != self.origin(request):
                raise Denied()
        return token, data

    def new_session(self, access_token, workspace=None, parent=None, *, caller=None):
        principal = self.auth.verify(access_token).model_copy(update=caller or {})
        if identity(self.policy.load(), principal.subject).kind != "human":
            raise Denied()
        data = {"subject": principal.subject, "access_token": access_token, "workspace": workspace}
        data["caller"] = caller or {}
        if workspace:
            selected, asset = self.workspace(workspace, principal.subject)
            self.authorize_workspace(principal, selected, asset)
            data["asset_fingerprint"] = fingerprint(asset)
        expiry = min(principal.expires_at, time.time() + self.config.session_seconds)
        if parent:
            parent_session = self.store.read("session", parent)
            if parent_session["subject"] != principal.subject:
                raise Denied()
            data["parent"] = hashed(parent)
            expiry = min(expiry, parent_session["expires_at"])
        try:
            token = self.store.put_session(data, expiry, self.config.max_sessions_per_subject)
        except SessionLimit:
            raise HTTPException(429, "session_limit") from None
        return token, {"subject": principal.subject, "expires_at": expiry, "workspace": workspace}

    def workspace_for_origin(self, origin, subject):
        return next(
            (
                w.id
                for w in self.config.workspaces()
                if w.enabled and w.subject == subject and w.public_url.rstrip("/") == origin
            ),
            None,
        )

    def active_access(self, workspace):
        # The caller is a dedicated runtime, never an identity selected by model arguments.
        candidates = self.store.active_sessions(workspace.subject, workspace.id)
        data = None
        for _, candidate, _ in candidates:
            try:
                self.validate_session(candidate)
                data = candidate
                break
            except (ValueError, Denied, AuthenticationError):
                continue
        if data is None:
            raise Denied()
        return data

    async def query(self, workspace, arguments, *, operation_id=None):
        data = await asyncio.to_thread(self.active_access, workspace)
        from kubbiai.models import JobRequest

        request = JobRequest(asset_id=workspace.asset_id, **arguments)
        headers = {
            "Authorization": "Bearer " + data["access_token"],
            "Idempotency-Key": "agent:" + (operation_id or secrets.token_hex(20)),
        }
        response = await self.api.post("/v1/jobs", json=request.model_dump(mode="json"), headers=headers)
        response.raise_for_status()
        return await self.follow(data, response.json())

    async def wait_job(self, workspace, job_id):
        data = await asyncio.to_thread(self.active_access, workspace)
        response = await self.api.get(
            "/v1/jobs/" + job_id, headers={"Authorization": "Bearer " + data["access_token"]}
        )
        response.raise_for_status()
        return await self.follow(data, response.json())

    async def follow(self, data, job):
        headers = {"Authorization": "Bearer " + data["access_token"]}
        try:
            async with asyncio.timeout(self.config.upstream_timeout):
                while job["status"] in ("pending", "running"):
                    if (job.get("execution") or {}).get("status") == "awaiting_approval":
                        # Only the analyst can release it, outside the model's tools: return now.
                        job["notice"] = (
                            "Aguardando a aprovação do analista: ele aprova ou recusa na web ou na CLI "
                            "(/aprovar " + job["id"] + "). Depois consulte o mesmo job com a ferramenta job; "
                            "não reenvie a operação."
                        )
                        break
                    await asyncio.to_thread(self.validate_session, data)
                    response = await self.api.get("/v1/jobs/" + job["id"] + "/wait", headers=headers)
                    response.raise_for_status()
                    job = response.json()
        except TimeoutError:
            job["notice"] = (
                "The job is still running on the cluster worker. Follow the same job; do not resubmit."
            )
        await asyncio.to_thread(self.validate_session, data)
        return job

    async def fetch_job(self, workspace, job_id):
        data = await asyncio.to_thread(self.active_access, workspace)
        # The API authorizes each read as for the analyst: owner, grants and IAM per job.
        response = await self.api.get(
            "/v1/jobs/" + job_id, headers={"Authorization": "Bearer " + data["access_token"]}
        )
        response.raise_for_status()
        await asyncio.to_thread(self.validate_session, data)
        return response.json()

    async def fetch_artifact(self, workspace, job_id):
        data = await asyncio.to_thread(self.active_access, workspace)
        response = await self.api.get(
            "/v1/jobs/" + job_id + "/artifact", headers={"Authorization": "Bearer " + data["access_token"]}
        )
        response.raise_for_status()
        await asyncio.to_thread(self.validate_session, data)
        return response.content

    async def run_code(self, workspace, language, arguments):
        arguments = dict(arguments)
        if language == "bash":
            arguments["code"] = arguments.pop("command", None)
        call = CodeCall.model_validate(arguments)
        data = await asyncio.to_thread(self.active_access, workspace)
        files = []
        for job_id in dict.fromkeys(call.jobs):
            job = await self.fetch_job(workspace, job_id)
            if job.get("status") != "succeeded":
                raise ValueError("job_not_succeeded")
            encoded = base64.b64encode(json.dumps(job["result"], ensure_ascii=False).encode()).decode()
            files.append({"name": job_id + ".json", "content": encoded})
            if any(
                isinstance(r.get("data"), dict) and "artifact" in r["data"] for r in job["result"]["records"]
            ):
                content = await self.fetch_artifact(workspace, job_id)
                files.append({"name": job_id + ".parquet", "content": base64.b64encode(content).decode()})
        await asyncio.to_thread(self.validate_session, data)
        # The script calls the workspace queries back with a ticket that ends with the execution.
        ticket = await asyncio.to_thread(
            self.store.put,
            "sandbox_ticket",
            {"subject": workspace.subject, "workspace": workspace.id},
            time.time() + call.timeout + 30,
        )
        try:
            response = await self.sandbox.post(
                workspace.sandbox_url + "/run",
                json={
                    "code": call.code,
                    "language": language,
                    "files": files,
                    "timeout": call.timeout,
                    "token": ticket,
                },
                headers={"Authorization": "Bearer " + workspace.sandbox_key_file.read_text().strip()},
            )
            response.raise_for_status()
            outcome = response.json()
        finally:
            with contextlib.suppress(ValueError):
                await asyncio.to_thread(self.store.take, "sandbox_ticket", ticket)
            self.sandbox_calls.pop(hashed(ticket), None)
        # Who ran what, where: model-written code acts with the analyst's data and egress.
        await asyncio.to_thread(
            self.store.put,
            "sandbox_run",
            {
                "subject": workspace.subject,
                "workspace": workspace.id,
                "language": language,
                "code": call.code,
                "jobs": call.jobs,
                "exit_code": outcome.get("exit_code"),
                "timed_out": outcome.get("timed_out"),
                "at": time.time(),
            },
            time.time() + AUDIT_SECONDS,
        )
        log.info(
            "sandbox_run workspace=%s language=%s exit=%s timed_out=%s",
            workspace.id,
            language,
            outcome.get("exit_code"),
            outcome.get("timed_out"),
        )
        return outcome


AUDIT_SECONDS = 90 * 86400


class CodeCall(Model):
    code: Annotated[str, Field(min_length=1, max_length=20_000)]
    jobs: Annotated[list[Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]], Field(max_length=5)] = Field(
        default_factory=list
    )
    timeout: Annotated[int, Field(strict=True, ge=1, le=300)] = 60


def create_gateway(settings, config: GatewaySettings, **transports):
    gateway = Gateway(settings, config, **transports)

    @asynccontextmanager
    async def lifespan(_):
        config.workspaces()
        gateway.policy.load()
        # Explicitly created by gateway-migrate or demo bootstrap.
        with gateway.store.engine.connect() as conn:
            from sqlalchemy import text

            conn.execute(text("SELECT 1 FROM gateway_records LIMIT 1"))
            conn.execute(text("SELECT 1 FROM platform_cards LIMIT 1"))
        await app.state.platform.start()
        yield
        await app.state.platform.stop()
        await gateway.api.aclose()
        await gateway.oidc.aclose()
        await gateway.upstream.aclose()
        await gateway.upstream_streams.aclose()
        await gateway.sandbox.aclose()
        gateway.auth.close()
        gateway.id_auth.close()
        gateway.store.engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.gateway = gateway

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse({"error": "invalid_request"}, status_code=422)

    @app.middleware("http")
    async def boundary(request, call_next):
        try:
            if (
                not request.url.path.startswith(("/kubbi/mcp/", "/kubbi/sandbox/", MODEL_PROXY))
                and request.url.path != "/healthz"
            ):
                gateway.origin(request)
            if request.method in ("POST", "PUT", "PATCH"):
                body = bytearray()
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > body_limit(request.url.path):
                        return JSONResponse({"error": "request_too_large"}, status_code=413)
                request._body = bytes(body)
            result = await call_next(request)
        except (
            Denied,
            AuthenticationError,
            ValueError,
            KeyError,
            UnicodeError,
            TypeError,
            AttributeError,
        ) as error:
            log.info("boundary_rejected %s %s reason=%s", request.method, request.url.path, reason(error))
            result = JSONResponse({"error": "not_authorized_or_expired"}, status_code=401)
        except OSError as error:
            log.error("boundary_failed %s %s reason=%s", request.method, request.url.path, reason(error))
            result = JSONResponse({"error": "configuration_unavailable"}, status_code=503)
        except httpx.HTTPError as error:
            log.error("boundary_failed %s %s reason=%s", request.method, request.url.path, reason(error))
            result = JSONResponse({"error": "upstream_unavailable"}, status_code=502)
        except SQLAlchemyError as error:
            log.error("boundary_failed %s %s reason=%s", request.method, request.url.path, reason(error))
            result = JSONResponse({"error": "identity_state_unavailable"}, status_code=503)
        # Only people's photos may set their own (private) caching; everything else is no-store.
        if not request.url.path.startswith(PRIVATE_CACHE) or "cache-control" not in result.headers:
            result.headers["Cache-Control"] = "no-store"
        # Preserve the same-origin Origin on HTML POST forms; no-referrer makes some
        # browsers send Origin:null, which correctly fails the CSRF check.
        result.headers["Referrer-Policy"] = "same-origin"
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        result.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        result.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        # Pi and account pages load their resources from the same origin.
        if request.url.path.startswith("/kubbi") and "text/html" in result.headers.get("content-type", ""):
            result.headers["Cross-Origin-Embedder-Policy"] = "require-corp"
        return result

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/sw.js")
    def online_only_worker():
        # The upstream PWA caches its HTML and can intercept /kubbi login/account navigation.
        # This managed deployment keeps identity and protected pages online, including upgrades
        # from a browser that previously installed the upstream worker at this origin.
        script = """self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',event=>event.waitUntil((async()=>{
  for(const key of await caches.keys()) await caches.delete(key);
  await self.clients.claim();
  await self.registration.unregister();
})()));"""
        return Response(
            script,
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-store"},
        )

    @app.post("/kubbi/auth/start")
    async def start(request: Request):
        body = await request.json()
        redirect = loopback_callback(body["redirect_uri"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", body["code_challenge"]):
            raise ValueError("invalid_pkce")
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", body["state"]):
            raise ValueError("invalid_state")
        handoff = gateway.store.put(
            "handoff",
            {
                "redirect_uri": redirect,
                "challenge": body["code_challenge"],
                "client_state": body["state"],
            },
            time.time() + config.flow_seconds,
        )
        return {
            "authorization_url": gateway.origin(request) + "/kubbi/login?" + urlencode({"handoff": handoff})
        }

    @app.get("/kubbi/login")
    async def login(
        request: Request,
        handoff: str | None = None,
        next_path: Annotated[str | None, Query(alias="next")] = None,
    ):
        origin = gateway.origin(request)
        client = gateway.store.take("handoff", handoff) if handoff else {}
        # Only a path of the platform SPA on this origin: never an open redirect.
        if next_path and not handoff and re.fullmatch(r"/kubbi/app(/[A-Za-z0-9_-]+)*/?", next_path):
            client = {"next": next_path}
        verifier, nonce, browser = (secrets.token_urlsafe(32) for _ in range(3))
        flow = gateway.store.put(
            "oidc",
            {**client, "verifier": verifier, "nonce": nonce, "browser": hashed(browser), "origin": origin},
            time.time() + config.flow_seconds,
        )
        url = (
            config.authorization_url
            + "?"
            + urlencode(
                {
                    "client_id": config.oidc_client_id,
                    "response_type": "code",
                    "scope": config.scopes,
                    "redirect_uri": origin + "/kubbi/callback",
                    "state": flow,
                    "nonce": nonce,
                    "code_challenge": challenge(verifier),
                    "code_challenge_method": "S256",
                }
            )
        )
        result = RedirectResponse(url, status_code=302)
        result.set_cookie(
            FLOW_COOKIE,
            browser,
            httponly=True,
            secure=config.mode != "demo",
            samesite="lax",
            max_age=config.flow_seconds,
            path="/kubbi",
        )
        return result

    @app.get("/kubbi/callback")
    async def callback(request: Request, state: str, code: str):
        def validate(flow):
            if not secrets.compare_digest(
                flow["browser"], hashed(request.cookies.get(FLOW_COOKIE, ""))
            ) or flow["origin"] != gateway.origin(request):
                raise Denied()

        flow = gateway.store.take("oidc", state, validate)
        token_request = {
            "grant_type": "authorization_code",
            "client_id": config.oidc_client_id,
            "code": code,
            "redirect_uri": flow["origin"] + "/kubbi/callback",
            "code_verifier": flow["verifier"],
        }
        if config.oidc_client_secret_file:
            token_request["client_secret"] = config.oidc_client_secret_file.read_text().strip()
        response = await gateway.oidc.post(config.token_url, data=token_request)
        response.raise_for_status()
        if len(response.content) > 65536:
            raise ValueError("oversized_token_response")
        tokens = response.json()
        id_principal = await asyncio.to_thread(gateway.id_auth.verify, tokens["id_token"])
        claims = await asyncio.to_thread(gateway.id_auth.claims, tokens["id_token"])
        if not secrets.compare_digest(claims.get("nonce", ""), flow["nonce"]):
            raise Denied()
        principal = await asyncio.to_thread(gateway.auth.verify, tokens["access_token"])
        if principal.subject != id_principal.subject:
            raise Denied()
        return await finish_login(request, flow, tokens["access_token"])

    async def finish_login(request, flow, access_token):
        principal = await asyncio.to_thread(gateway.auth.verify, access_token)
        workspace = gateway.workspace_for_origin(flow["origin"], principal.subject)
        token, data = await asyncio.to_thread(
            gateway.new_session,
            access_token,
            None if flow.get("redirect_uri") else workspace,
            caller=caller_context(request),
        )
        if flow.get("redirect_uri"):
            code = gateway.store.put(
                "exchange",
                {"session_token": token, **data, "challenge": flow["challenge"]},
                min(data["expires_at"], time.time() + 60),
            )
            result = RedirectResponse(
                flow["redirect_uri"] + "?" + urlencode({"code": code, "state": flow["client_state"]}),
                status_code=302,
            )
        else:
            previous = request.cookies.get(COOKIE)
            if previous:
                gateway.store.revoke(previous)
            result = RedirectResponse(flow.get("next") or "/", status_code=302)
            result.set_cookie(
                COOKIE,
                token,
                httponly=True,
                secure=config.mode != "demo",
                samesite="lax",
                max_age=int(data["expires_at"] - time.time()),
            )
        result.delete_cookie(FLOW_COOKIE, path="/kubbi")
        return result

    @app.post("/kubbi/auth/exchange")
    async def exchange(request: Request):
        body = await request.json()

        def validate(record):
            verifier = body.get("code_verifier", "")
            if not re.fullmatch(r"[A-Za-z0-9_.~-]{43,128}", verifier) or not secrets.compare_digest(
                challenge(verifier), record["challenge"]
            ):
                raise Denied()

        data = gateway.store.take("exchange", body["code"], validate)
        session = gateway.store.read("session", data["session_token"])
        await asyncio.to_thread(gateway.validate_session, session)
        return {
            "access_token": data["session_token"],
            # OAuth scheme name, not a credential.
            "token_type": "Bearer",  # nosec B105
            "subject": session["subject"],
            "expires_at": session["expires_at"],
        }

    @app.get("/kubbi/me")
    async def me(request: Request):
        _, data = await asyncio.to_thread(gateway.session, request)
        return {k: data[k] for k in ("subject", "expires_at", "tenant", "role") if k in data}

    @app.get("/kubbi/workspaces")
    async def workspaces(request: Request):
        _, data = await asyncio.to_thread(gateway.session, request)
        principal = await asyncio.to_thread(gateway.validate_session, data)
        result = []
        for w in config.workspaces():
            try:
                _, asset = gateway.workspace(w.id, data["subject"])
                await asyncio.to_thread(gateway.authorize_workspace, principal, w, asset)
            except Denied:
                continue
            result.append(
                {
                    "id": w.id,
                    "asset_id": asset.id,
                    "tenant": asset.tenant,
                    "edge": asset.edge,
                    "url": w.public_url,
                }
            )
        return {"workspaces": result, "opencode_version": config.opencode_version}

    @app.post("/kubbi/connect")
    async def connect(request: Request):
        parent, data = await asyncio.to_thread(gateway.session, request)
        body = await request.json()
        w, _ = gateway.workspace(body["workspace"], data["subject"])
        token, meta = await asyncio.to_thread(
            gateway.new_session, data["access_token"], w.id, parent, caller=caller_context(request)
        )
        return {
            **meta,
            "access_token": token,
            "server": w.public_url,
            "opencode_version": config.opencode_version,
            "directory": w.directory,
            "engine": w.engine,
        }

    @app.post("/kubbi/logout")
    async def logout(request: Request):
        # Local revocation must also work when IAM has revoked access or is unavailable.
        # The opaque credential and same-origin CSRF checks still apply.
        token, _ = await asyncio.to_thread(gateway.session, request, validate=False)
        if request.headers.get("content-type", "").split(";")[0] == "application/x-www-form-urlencoded":
            form = dict(parse_qsl((await request.body()).decode(), max_num_fields=4))
            if not secrets.compare_digest(form.get("csrf_token", ""), logout_csrf(token)):
                raise Denied()
        gateway.store.revoke(token)
        response = (
            RedirectResponse("/kubbi/saiu", status_code=303)
            if "text/html" in request.headers.get("accept", "")
            else JSONResponse({"status": "signed_out"})
        )
        response.delete_cookie(COOKIE)
        response.headers["Clear-Site-Data"] = '"cache", "cookies", "storage"'
        return response

    @app.get("/kubbi/saiu")
    async def signed_out():
        return signed_out_page()

    @app.get("/kubbi")
    async def portal(request: Request):
        # The platform SPA replaced this page; it stays reachable with ?legado=1 (and without a build).
        modern = spa_built() and request.query_params.get("legado") != "1"
        try:
            token, data = await asyncio.to_thread(gateway.session, request)
        except (Denied, ValueError, AuthenticationError):
            if modern:
                return RedirectResponse("/kubbi/login?next=/kubbi/app", status_code=302)
            return page("KubbiAI", '<p><a href="/kubbi/login">Entrar com a conta corporativa</a></p>')
        if modern:
            return RedirectResponse("/kubbi/app", status_code=302)
        allowed = (await workspaces(request))["workspaces"]
        links = "".join(
            f'<li><a href="{html.escape(w["url"])}">{html.escape(w["id"])} — '
            f"{html.escape(w['asset_id'])}</a></li>"
            for w in allowed
        )
        return page(
            "KubbiAI",
            f"<p>{html.escape(data['subject'])}</p><ul>{links}</ul>"
            '<p><a href="/kubbi/app">Plataforma KubbiAI</a></p>'
            '<form method="post" action="/kubbi/logout">'
            f'<input type="hidden" name="csrf_token" value="{logout_csrf(token)}">'
            "<button>Sair</button></form>",
        )

    from kubbiai.gateway_approvals import install_approvals
    from kubbiai.gateway_dashboards import install_dashboards
    from kubbiai.gateway_mcp import install_mcp
    from kubbiai.gateway_sandbox import install_sandbox

    install_mcp(app, gateway)
    install_sandbox(app, gateway)
    install_dashboards(app, gateway)
    install_approvals(app, gateway)

    from kubbiai.platform.app import install_platform

    install_platform(app, gateway)

    @app.get("/kubbi/pi.js")
    async def pi_script():
        from kubbiai.pi_web import JS

        return Response(JS, media_type="application/javascript")

    @app.get("/kubbi/markdown.js")
    async def markdown_script():
        from kubbiai.pi_web import MARKDOWN

        return Response(MARKDOWN, media_type="application/javascript")

    @app.get("/kubbi/marked.js")
    async def marked_script():
        from kubbiai.pi_web import MARKED

        return Response(MARKED, media_type="application/javascript")

    @app.get("/kubbi/pi.css")
    async def pi_css():
        from kubbiai.pi_web import CSS

        return Response(CSS, media_type="text/css")

    def spa_built() -> bool:
        platform = getattr(app.state, "platform", None)
        return platform is not None and (platform.app_root / "index.html").is_file()

    renewals: dict[str, float] = {}
    renewing: set = set()

    def renew_ticket(workspace, subject: str, session_id: str):
        """A resumed turn waits for a ticket: send a new one for the same model (at most every 20 s)."""
        key = f"{workspace.id}:{session_id}"
        if workspace.engine != "pi" or time.monotonic() - renewals.get(key, -1e9) < 20:
            return
        renewals[key] = time.monotonic()

        async def send():
            try:
                model = await asyncio.to_thread(app.state.platform.models.renew_model, subject, session_id)
                password = workspace.password_file.read_text().strip()
                response = await gateway.upstream.post(
                    workspace.upstream_url.rstrip("/") + f"/api/session/{session_id}/ticket",
                    json={"model": model},
                    headers={
                        "Authorization": "Basic "
                        + base64.b64encode(("opencode:" + password).encode()).decode(),
                        "X-Harness-Workspace": workspace.id,
                    },
                )
                log.info("model_ticket_renewed status=%s", response.status_code)
            except Exception as error:  # noqa: BLE001 - the runtime asks again; the turn errors after 10 min
                log.info("model_ticket_renew_failed reason=%s", getattr(error, "code", type(error).__name__))

        task = asyncio.create_task(send())
        renewing.add(task)
        task.add_done_callback(renewing.discard)

    @app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(request: Request, path: str):
        try:
            token, data = await asyncio.to_thread(gateway.session, request)
        except (Denied, ValueError, AuthenticationError):
            if request.method == "GET" and not path.startswith(("api/", "kubbi/")):
                # The root of the site is the platform: come back to it after the login.
                login = "/kubbi/login?next=/kubbi/app" if path == "" and spa_built() else "/kubbi/login"
                return RedirectResponse(login, status_code=302)
            raise HTTPException(401, "authentication_required") from None
        workspace_id = data.get("workspace")
        if not workspace_id:
            return await portal(request) if not path.startswith("api/") else Response(status_code=403)
        workspace, _ = gateway.workspace(workspace_id, data["subject"])
        if gateway.origin(request) != workspace.public_url.rstrip("/"):
            raise Denied()
        if (
            workspace.engine == "pi"
            and path == ""
            and request.method == "GET"
            and spa_built()
            and request.query_params.get("legado") != "1"
        ):
            # The investigation became the platform's Chat (ADR 0015); the old page stays at /?legado=1.
            return RedirectResponse("/kubbi/app/chat", status_code=302)
        if workspace.engine == "pi" and path == "" and request.method == "GET":
            from kubbiai.pi_web import HTML

            return HTMLResponse(
                HTML,
                headers={
                    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "connect-src 'self'; frame-src 'self'; form-action 'self'; frame-ancestors 'none'; "
                    "base-uri 'none'",
                    "Cross-Origin-Embedder-Policy": "require-corp",
                },
            )
        if request.method == "GET" and path in ("api/fs/list", "api/fs/find"):
            # Let the stock UI select its managed workspace. No host filesystem is enumerated.
            selected = request.query_params.get("path", workspace.directory)
            if selected not in (workspace.directory, ".", ""):
                raise HTTPException(403, "directory_not_available")
            return {"location": {"directory": workspace.directory}, "data": []}
        if request.method == "GET" and path in (
            "api/shell",
            "api/reference",
            "api/integration",
            "api/vcs",
            "api/form",
        ):
            # Both stock clients load these catalogs before enabling their composer. These
            # features are not available in the managed SOC workspace; never expose host data.
            return {
                "location": {"directory": workspace.directory},
                "data": {"branch": {}} if path == "api/vcs" else [],
            }
        if (
            not config.model_enabled
            and request.method == "POST"
            and path.endswith(("/prompt", "/generate", "/compact"))
        ):
            raise HTTPException(503, "model_not_enabled")
        from kubbiai.gateway_proxy import prepare_request, public_json, stream_upstream

        raw, turn_model = await request.body(), None
        prompt = PROMPT.fullmatch(path)
        if request.method == "POST" and prompt and workspace.engine == "pi":
            raw, turn_model = await prompt_model(app, data["subject"], prompt[1], raw)
        body, query = prepare_request(request.method, "/" + path, request.url.query, raw, workspace)
        if turn_model is not None:
            body = json.dumps({**json.loads(body), "model": turn_model}).encode()
        client = gateway.upstream_streams if path == "api/event" else gateway.upstream
        upstream = await client.send(
            client.build_request(
                request.method,
                workspace.upstream_url.rstrip("/") + "/" + path,
                params=list(parse_qsl(query)),
                content=body,
                headers={
                    "Authorization": "Basic "
                    + base64.b64encode(
                        ("opencode:" + workspace.password_file.read_text().strip()).encode()
                    ).decode(),
                    "Accept": request.headers.get("accept", "*/*"),
                    "Accept-Encoding": "identity",
                    "Content-Type": request.headers.get("content-type", "application/json"),
                    "X-Harness-Workspace": workspace.id,
                    **(
                        {"Last-Event-ID": request.headers["last-event-id"][:256]}
                        if request.headers.get("last-event-id")
                        else {}
                    ),
                },
            ),
            stream=True,
        )
        if upstream.headers.get("content-type", "").startswith("application/json"):
            try:
                payload = await upstream.aread()
                if len(payload) > 8_000_000:
                    raise HTTPException(502, "upstream_response_too_large")
                await asyncio.to_thread(gateway.session, request, csrf=False)
                clean = public_json(json.loads(payload))
                for session_id in sessions_needing_ticket(path, clean):
                    renew_ticket(workspace, data["subject"], session_id)
                if (listed := listed_sessions(path, clean)) and workspace.engine == "pi":
                    # Provider and model of each investigation's last turn (ADR 0006), for the selector.
                    used = await asyncio.to_thread(
                        app.state.platform.models.session_models, data["subject"], [i["id"] for i in listed]
                    )
                    for item in listed:
                        item["platform_model"] = used.get(item["id"])
                if path == "api/info" and isinstance(clean, dict):
                    clean["urls"] = [workspace.public_url]
                    clean["capabilities"] = {"persistentPty": False}
                return JSONResponse(clean, status_code=upstream.status_code)
            finally:
                await upstream.aclose()
        if upstream.headers.get("content-type", "").startswith("text/html"):
            try:
                payload = await upstream.aread()
                if len(payload) > 8_000_000:
                    raise HTTPException(502, "upstream_response_too_large")
                await asyncio.to_thread(gateway.session, request, csrf=False)
                account_link = (
                    '<a id="kubbiai-account-link" href="/kubbi" style="position:fixed;top:9px;'
                    "right:16px;z-index:10000;color:#315a9c;background:#fff;padding:4px 8px;"
                    'border-radius:4px;font:12px system-ui">Conta KubbiAI</a>'
                )
                document = payload.decode()
                document = (
                    document.replace("</body>", account_link + "</body>")
                    if "</body>" in document
                    else document + account_link
                )
                csp = upstream.headers.get("content-security-policy", "default-src 'self'")
                csp = csp.replace("connect-src * data: blob:", "connect-src 'self' data: blob:")
                csp = csp.replace("img-src 'self' data: https: blob:", "img-src 'self' data: blob:")
                return HTMLResponse(
                    document, status_code=upstream.status_code, headers={"Content-Security-Policy": csp}
                )
            finally:
                await upstream.aclose()
        streamed = stream_upstream(upstream, lambda: gateway.session(request, csrf=False))
        own = SESSION_PATH.fullmatch(path)
        if own:
            streamed = watch_tickets(streamed, lambda: renew_ticket(workspace, data["subject"], own[1]))
        return StreamingResponse(
            streamed,
            status_code=upstream.status_code,
            headers={
                k: v
                for k, v in upstream.headers.items()
                if k.lower() in ("content-type", "content-security-policy", "x-accel-buffering")
            },
        )

    return app
