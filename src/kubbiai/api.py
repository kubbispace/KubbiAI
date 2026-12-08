import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from kubbiai.auth import AuthenticationError, Authenticator, caller_context
from kubbiai.catalog import enabled_definitions, tool_definition
from kubbiai.config import Settings
from kubbiai.errors import ToolError
from kubbiai.models import ApprovalDecision, ClaimRequest, Completion, JobRequest, Principal
from kubbiai.policy import Denied, PolicyStore, asset_by_id, identity, permits
from kubbiai.sse import event_stream
from kubbiai.store import Conflict, Store
from kubbiai.stream_models import FinishRun, InvestigationRequest, PublishEvent, QueryTool, RunLease
from kubbiai.stream_store import StreamStore

log = logging.getLogger("kubbiai.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    if not settings.jwks_file and not settings.jwks_url:
        raise ValueError("configure JWKS before starting the API")
    store = Store(settings)
    policy_store = PolicyStore(settings.policy_file)
    auth = Authenticator(settings)
    streams = StreamStore(store)

    @asynccontextmanager
    async def lifespan(_app):
        policy_store.load()  # Configuration errors fail startup.
        store.ping()  # Schema is created explicitly by `kubbiai migrate`.
        yield
        auth.close()
        store.engine.dispose()

    app = FastAPI(
        title="KubbiAI",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.mode == "demo" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.mode == "demo" else None,
    )
    app.state.store = store
    app.state.settings = settings
    app.state.streams = streams
    app.state.auth = auth

    @app.middleware("http")
    async def bounded_body(request: Request, call_next):
        # Enforce the bound even for chunked bodies, before JSON validation.
        if request.method in ("POST", "PUT", "PATCH"):
            chunks = []
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > 256_000:
                    return JSONResponse({"detail": "request_too_large"}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        # Pydantic's default errors include raw input, potentially including tokens.
        return JSONResponse({"detail": "invalid_request"}, status_code=422)

    @app.exception_handler(Denied)
    async def denied(_request, _error):
        return JSONResponse({"detail": "not_found_or_not_authorized"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request, _error):
        return JSONResponse({"detail": "conflicting_request_or_stale_lease"}, status_code=409)

    @app.exception_handler(ToolError)
    async def provider_error(request, error):
        log.warning("provider_error %s %s code=%s", request.method, request.url.path, error.code)
        return JSONResponse({"detail": error.code}, status_code=503)

    @app.exception_handler(AuthenticationError)
    async def credentials_expired(_request, _error):
        return JSONResponse({"detail": "invalid_credentials"}, status_code=401)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request, _error):
        log.error("database_unavailable")
        return JSONResponse({"detail": "service_unavailable"}, status_code=503)

    def current(request: Request, authorization: Annotated[str | None, Header()] = None) -> Principal:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "invalid_credentials", headers={"WWW-Authenticate": "Bearer"})
        try:
            principal = auth.verify(authorization[7:])
            identity(policy_store.load(), principal.subject)
            return principal.model_copy(update=caller_context(request))
        except (AuthenticationError, Denied):
            raise HTTPException(401, "invalid_credentials", headers={"WWW-Authenticate": "Bearer"}) from None
        except (ValueError, OSError):
            raise HTTPException(503, "policy_unavailable") from None

    User = Annotated[Principal, Depends(current)]

    def policy():
        try:
            return policy_store.load()
        except (ValueError, OSError):
            raise HTTPException(503, "policy_unavailable") from None

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/readyz")
    def ready():
        store.ping()
        policy()
        return {"status": "ready"}

    @app.get("/v1/tools")
    def tools(principal: User):
        current_policy = policy()
        definitions = []
        for definition in enabled_definitions(settings):
            if any(
                asset.enabled
                and definition.supports(asset)
                and any(
                    permits(
                        current_policy, principal.subject, asset.tenant, asset.edge, role, definition.name
                    )
                    for role in ("analyst", "auditor", "worker")
                )
                for asset in current_policy.assets
            ):
                schema = JobRequest.model_json_schema()
                schema["properties"]["tool"] = {"type": "string", "const": definition.name}
                schema["properties"]["parameters"] = definition.parameters.model_json_schema()
                definitions.append({**definition.describe(), "input_schema": schema})
        return {"tools": definitions}

    @app.get("/v1/assets")
    def assets(principal: User):
        current_policy = policy()
        return {
            "assets": [
                a.model_dump()
                for a in current_policy.assets
                if a.enabled
                and any(
                    permits(current_policy, principal.subject, a.tenant, a.edge, role)
                    for role in ("analyst", "auditor")
                )
            ]
        }

    @app.post("/v1/jobs", status_code=202)
    async def submit(
        body: JobRequest,
        principal: User,
        idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
    ):
        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", idempotency_key):
            raise HTTPException(422, "invalid_idempotency_key")
        current_policy = policy()
        asset = asset_by_id(current_policy, body.asset_id)
        try:
            tool_definition(body.tool).validate_request(body, asset)
        except ValueError:
            raise HTTPException(422, "invalid_tool_request") from None
        if body.tool not in {d.name for d in enabled_definitions(settings)}:
            raise Denied()
        if not permits(current_policy, principal.subject, asset.tenant, asset.edge, "analyst", body.tool):
            raise Denied()
        return await asyncio.to_thread(store.create, principal, asset, body, idempotency_key)

    @app.get("/v1/jobs/{job_id}/artifact")
    async def get_artifact(job_id: str, principal: User):
        current_policy = policy()
        content = await asyncio.to_thread(store.artifact, current_policy, principal, job_id)
        return Response(content, media_type="application/vnd.apache.parquet")

    @app.get("/v1/jobs/{job_id}")
    async def get_job(job_id: str, principal: User):
        return await asyncio.to_thread(store.get, policy(), principal, job_id)

    @app.get("/v1/approvals")
    async def approvals(principal: User):
        jobs = await asyncio.to_thread(store.awaiting_approval, policy(), principal)
        return {"data": jobs}

    @app.post("/v1/jobs/{job_id}/approval")
    async def approval(job_id: str, body: ApprovalDecision, principal: User):
        # The gateway exposes this only to the analyst's own web or CLI session, never to the model.
        current_policy = policy()
        await asyncio.to_thread(store.decide, current_policy, principal, job_id, body.decision == "approve")
        return await asyncio.to_thread(store.get, current_policy, principal, job_id)

    @app.get("/v1/jobs/{job_id}/wait")
    async def wait_job(job_id: str, principal: User):
        deadline = time.monotonic() + settings.job_wait_seconds
        while True:
            if time.time() >= principal.expires_at:
                raise HTTPException(401, "credentials_expired")
            result = await get_job(job_id, principal)
            if result["status"] not in ("pending", "running") or time.monotonic() >= deadline:
                return result
            await asyncio.sleep(min(0.25, max(0.01, deadline - time.monotonic())))

    @app.get("/v1/jobs/{job_id}/events")
    def get_events(job_id: str, principal: User):
        return {"events": store.get(policy(), principal, job_id, audit=True)}

    @app.post("/v1/worker/claim")
    def claim(body: ClaimRequest, principal: User):
        result = store.claim(policy(), principal, body.edge)
        return result if result is not None else Response(status_code=204)

    @app.post("/v1/worker/jobs/{job_id}/complete")
    def complete(job_id: str, body: Completion, principal: User):
        return store.complete(policy(), principal, job_id, body)

    @app.post("/v1/investigations", status_code=202)
    def investigate(
        body: InvestigationRequest,
        principal: User,
        idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
    ):
        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", idempotency_key):
            raise HTTPException(422, "invalid_idempotency_key")
        try:
            return streams.create(policy(), principal, body, idempotency_key)
        except ValueError:
            raise HTTPException(503, "agent_runtime_disabled") from None

    @app.get("/v1/investigations/{run_id}")
    def investigation(run_id: str, principal: User):
        return streams.read(policy(), principal, run_id)[0]

    @app.get("/v1/investigations/{run_id}/events")
    def stream(
        run_id: str, principal: User, after: int = 0, last_event_id: Annotated[str | None, Header()] = None
    ):
        try:
            cursor = int(last_event_id) if last_event_id is not None else after
            initial = streams.read(policy(), principal, run_id, cursor)
        except ValueError:
            raise HTTPException(422, "invalid_event_cursor") from None
        return StreamingResponse(
            event_stream(
                lambda seq: streams.read(policy_store.load(), principal, run_id, seq),
                settings,
                cursor,
                initial,
                lambda: streams.authorize_reader(policy_store.load(), principal, run_id),
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/v1/investigations/{run_id}/cancel")
    def cancel(run_id: str, principal: User):
        return streams.cancel(policy(), principal, run_id)

    @app.post("/v1/agent/claim")
    def agent_claim(body: ClaimRequest, principal: User):
        result = streams.claim(policy(), principal, body.edge)
        return result if result is not None else Response(status_code=204)

    @app.post("/v1/agent/{run_id}/heartbeat")
    def heartbeat(run_id: str, body: RunLease, principal: User):
        return streams.heartbeat(policy(), principal, run_id, body.lease_token.get_secret_value())

    @app.post("/v1/agent/{run_id}/events")
    def publish(run_id: str, body: PublishEvent, principal: User):
        try:
            return streams.publish(policy(), principal, run_id, body)
        except ValueError:
            raise HTTPException(413, "stream_event_budget_exceeded") from None

    @app.post("/v1/agent/{run_id}/query")
    def agent_query(run_id: str, body: QueryTool, principal: User):
        try:
            return streams.query(policy(), principal, run_id, body)
        except ValueError:
            raise HTTPException(422, "invalid_tool_request_or_budget_exceeded") from None

    @app.post("/v1/agent/{run_id}/jobs/{job_id}")
    def agent_job(run_id: str, job_id: str, body: RunLease, principal: User):
        return streams.query_status(policy(), principal, run_id, job_id, body.lease_token.get_secret_value())

    @app.post("/v1/agent/{run_id}/finish")
    def finish(run_id: str, body: FinishRun, principal: User):
        return streams.finish(policy(), principal, run_id, body)

    return app
