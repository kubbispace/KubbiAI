"""HTTP of model providers: management under `/kubbi/platform/api/models` (session) and the proxy
under `/kubbi/platform/model/{openai,anthropic}/v1` (run ticket only, no session)."""

from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.integrations.application.models import ModelService, ProxyError, UpstreamError
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Invalid

BASE = API + "/models"
PROXY = "/kubbi/platform/model"
ERROR_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    413: "request_too_large",
    429: "rate_limit_error",
}


ID = Annotated[str, Field(min_length=1, max_length=120)]


class TargetIn(Model):
    workspace_id: ID | None = None
    service_account_id: ID | None = None


class ProviderIn(Model):
    scope: Literal["personal", "team", "organization"]
    team_id: int | None = None
    name: Annotated[str, Field(min_length=1, max_length=80)]
    # With a keyless connection the vendor and URL come from the connection.
    kind: Literal["openai_compatible", "openrouter", "anthropic", "openai", "azure_openai"] | None = None
    base_url: Annotated[str, Field(min_length=8, max_length=300)] | None = None
    credential: Annotated[str, Field(min_length=1, max_length=4000)] | None = None
    headers_extra: dict[str, Annotated[str, Field(max_length=300)]] = Field(default_factory=dict)
    connection_id: int | None = None
    target: TargetIn | None = None


class ConnectionConfigIn(Model):
    organization_id: ID | None = None
    federation_rule_id: ID | None = None
    service_account_id: ID | None = None
    identity_provider_id: ID | None = None


class ConnectionIn(Model):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    kind: Literal["anthropic_wif", "openai_wif"]
    config: ConnectionConfigIn
    audience: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    token_url: Annotated[str, Field(min_length=8, max_length=300)] | None = None
    base_url: Annotated[str, Field(min_length=8, max_length=300)] | None = None


class ConnectionPatch(Model):
    name: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    config: ConnectionConfigIn | None = None
    audience: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    token_url: Annotated[str, Field(min_length=8, max_length=300)] | None = None
    base_url: Annotated[str, Field(min_length=8, max_length=300)] | None = None
    status: Literal["active", "disabled"] | None = None


class KeysIn(Model):
    jwks: Annotated[str, Field(min_length=2, max_length=64_000)]


class TestIn(Model):
    target: TargetIn | None = None


class ProviderPatch(Model):
    name: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    base_url: Annotated[str, Field(min_length=8, max_length=300)] | None = None
    headers_extra: dict[str, Annotated[str, Field(max_length=300)]] | None = None
    status: Literal["active", "disabled"] | None = None
    target: TargetIn | None = None


class CredentialIn(Model):
    credential: Annotated[str, Field(min_length=1, max_length=4000)]


class CurateIn(Model):
    hidden: bool | None = None
    default: bool | None = None
    context_window: Annotated[int, Field(ge=1, le=10_000_000)] | None = None
    max_output: Annotated[int, Field(ge=1, le=10_000_000)] | None = None
    input_price: Annotated[float, Field(ge=0, le=10_000)] | None = None
    output_price: Annotated[float, Field(ge=0, le=10_000)] | None = None
    capabilities: list[Literal["tools", "vision", "reasoning"]] | None = None


class ChoiceIn(Model):
    provider_id: int
    model: Annotated[str, Field(min_length=1, max_length=160)]


class SelectionIn(Model):
    team_id: int | None = None
    choice: ChoiceIn | None = None


class ResolveIn(Model):
    area: Literal["personal", "engineering", "soc"]
    team_id: int | None = None
    choice: ChoiceIn | None = None


class PolicyIn(Model):
    areas: dict[str, list[str]] | None = None
    allowed_domains: Annotated[list[str], Field(max_length=50)] | None = None
    auth_kinds: dict[str, list[str]] | None = None
    key_max_age_days: Annotated[int, Field(ge=1, le=3650)] | None = None


class BudgetIn(Model):
    scope_key: Annotated[str, Field(min_length=3, max_length=300)]
    monthly_usd: Annotated[float, Field(ge=0, le=10_000_000)] | None = None


def version_of(request: Request) -> int | None:
    raw = request.headers.get("if-match", "").strip().removeprefix("W/").strip('"')
    if not raw:
        return None
    if not raw.isdigit():
        raise Invalid("invalid_if_match")
    return int(raw)


def ticket_of(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key", "").strip() or None


def protocol_error(protocol: str, status: int, code: str) -> JSONResponse:
    kind = ERROR_TYPES.get(status, "api_error")
    if protocol == "anthropic":
        return JSONResponse({"type": "error", "error": {"type": kind, "message": code}}, status_code=status)
    return JSONResponse({"error": {"message": code, "type": kind, "code": code}}, status_code=status)


def dumped(model: Model | None) -> dict | None:
    return {k: v for k, v in model.model_dump().items() if v is not None} if model else None


def install_model_routes(app, web: Web, models: ModelService, identity=None, public_url: str = ""):
    # Proxy (run ticket) ------------------------------------------------------------------

    async def relay(request: Request, protocol: str):
        try:
            status, content_type, payload = await models.forward(
                ticket_of(request), protocol, await request.body(), dict(request.headers), request.url.query
            )
        except ProxyError as error:
            return protocol_error(protocol, error.status, error.code)
        except UpstreamError as error:
            return protocol_error(protocol, 504 if error.code.endswith("timeout") else 502, error.code)
        if isinstance(payload, bytes):
            return Response(payload, status_code=status, media_type=content_type)
        return StreamingResponse(
            payload, status_code=status, media_type=content_type, headers={"X-Accel-Buffering": "no"}
        )

    @app.post(PROXY + "/openai/v1/chat/completions")
    async def openai_chat(request: Request):
        return await relay(request, "openai")

    @app.post(PROXY + "/anthropic/v1/messages")
    async def anthropic_messages(request: Request):
        return await relay(request, "anthropic")

    @app.get(PROXY + "/openai/v1/models")
    async def openai_models(request: Request):
        try:
            return await call(models.model_list, ticket_of(request), "openai")
        except ProxyError as error:
            return protocol_error("openai", error.status, error.code)

    # Management (session) ----------------------------------------------------------------

    @app.get(BASE + "/providers")
    async def providers(request: Request):
        return await call(models.providers, await web.actor(request))

    @app.post(BASE + "/providers", status_code=201)
    async def create_provider(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ProviderIn)
        values = body.model_dump(exclude={"target"})
        values["target"] = dumped(body.target)
        return await call(models.create, actor, {k: v for k, v in values.items() if v is not None})

    @app.patch(BASE + "/providers/{provider_id}")
    async def patch_provider(provider_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ProviderPatch)
        values = body.model_dump(exclude_unset=True, exclude={"target"})
        if body.target is not None:
            values["target"] = dumped(body.target)
        return await call(models.patch, actor, number(provider_id), version_of(request), values)

    @app.put(BASE + "/providers/{provider_id}/credential")
    async def put_credential(provider_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, CredentialIn)
        return await call(models.set_credential, actor, number(provider_id), body.credential)

    @app.delete(BASE + "/providers/{provider_id}/credential")
    async def delete_credential(provider_id: str, request: Request):
        return await call(models.set_credential, await web.actor(request), number(provider_id), None)

    @app.post(BASE + "/providers/{provider_id}/test")
    async def test_provider(provider_id: str, request: Request):
        return await models.test(await web.actor(request), number(provider_id))

    @app.post(BASE + "/providers/{provider_id}/refresh")
    async def refresh_provider(provider_id: str, request: Request):
        return await models.refresh_one(await web.actor(request), number(provider_id))

    @app.patch(BASE + "/providers/{provider_id}/models/{model:path}")
    async def curate(provider_id: str, model: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, CurateIn)
        return await call(
            models.curate, actor, number(provider_id), model, body.model_dump(exclude_unset=True)
        )

    @app.get(BASE + "/catalog")
    async def catalog(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(models.catalog, actor, q.get("area") or None, number(q.get("team_id"), "team_id"))

    @app.get(BASE + "/preferences/me")
    async def preference(request: Request):
        return {"choice": await call(models.preference, await web.actor(request))}

    @app.put(BASE + "/preferences/me")
    async def set_preference(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SelectionIn)
        choice = body.choice.model_dump() if body.choice else None
        return {"choice": await call(models.set_preference, actor, choice)}

    @app.get(BASE + "/defaults")
    async def defaults(request: Request):
        actor = await web.actor(request)
        return {
            "choice": await call(
                models.defaults, actor, number(request.query_params.get("team_id"), "team_id")
            )
        }

    @app.put(BASE + "/defaults")
    async def set_default(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SelectionIn)
        choice = body.choice.model_dump() if body.choice else None
        return {"choice": await call(models.set_default, actor, body.team_id, choice)}

    @app.post(BASE + "/resolve")
    async def resolve(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ResolveIn)
        choice = body.choice.model_dump() if body.choice else None
        return await call(models.resolve_for, actor, body.area, body.team_id, choice)

    @app.get(BASE + "/policy")
    async def get_policy(request: Request):
        await web.actor(request)
        return await call(models.policy)

    @app.put(BASE + "/policy")
    async def put_policy(request: Request):
        actor = await web.actor(request)
        body = await parse(request, PolicyIn)
        return await call(models.set_policy, actor, version_of(request), body.model_dump(exclude_unset=True))

    # Keyless connections (docs/model-credentials.md) ---------------------------------------

    if identity is not None:

        @app.get(BASE + "/identity")
        async def identity_setup(request: Request):
            return await call(identity.setup, await web.actor(request))

        @app.get(BASE + "/connections")
        async def connections(request: Request):
            return await call(identity.connections, await web.actor(request))

        @app.post(BASE + "/connections", status_code=201)
        async def create_connection(request: Request):
            actor = await web.actor(request)
            body = await parse(request, ConnectionIn)
            values = body.model_dump(exclude={"config"})
            values["config"] = dumped(body.config)
            return await call(identity.create, actor, values)

        @app.patch(BASE + "/connections/{connection_id}")
        async def patch_connection(connection_id: str, request: Request):
            actor = await web.actor(request)
            body = await parse(request, ConnectionPatch)
            values = body.model_dump(exclude_unset=True, exclude={"config"})
            if body.config is not None:
                values["config"] = dumped(body.config)
            return await call(identity.patch, actor, number(connection_id), version_of(request), values)

        @app.delete(BASE + "/connections/{connection_id}", status_code=204)
        async def delete_connection(connection_id: str, request: Request):
            await call(identity.remove, await web.actor(request), number(connection_id))
            return Response(status_code=204)

        @app.put(BASE + "/connections/{connection_id}/keys")
        async def put_keys(connection_id: str, request: Request):
            actor = await web.actor(request)
            body = await parse(request, KeysIn)
            return await call(identity.set_keys, actor, number(connection_id), body.jwks)

        @app.post(BASE + "/connections/{connection_id}/test")
        async def test_connection(connection_id: str, request: Request):
            actor = await web.actor(request)
            body = await parse(request, TestIn)
            return await identity.test(actor, number(connection_id), dumped(body.target))

    # OpenRouter: the person creates a key for KubbiAI on OpenRouter's site --------------------

    callback = public_url.rstrip("/") + BASE + "/openrouter/callback"

    @app.post(BASE + "/openrouter/start")
    async def openrouter_start(request: Request):
        return await call(models.openrouter_start, await web.actor(request), callback)

    @app.get(BASE + "/openrouter/callback")
    async def openrouter_callback(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        try:
            await models.openrouter_finish(actor, q.get("code", ""), q.get("state", ""))
            outcome = "connected"
        except Exception as error:  # noqa: BLE001 - the browser always lands back on the page
            outcome = quote(str(getattr(error, "code", None) or getattr(error, "detail", None) or "failed"))[
                :80
            ]
        return RedirectResponse(f"/kubbi/app/preferencias?openrouter={outcome}", status_code=303)

    @app.get(BASE + "/usage")
    async def usage(request: Request):
        actor = await web.actor(request)
        return await call(models.usage, actor, number(request.query_params.get("team_id"), "team_id"))

    @app.get(BASE + "/budgets")
    async def budgets(request: Request):
        return await call(models.budgets, await web.actor(request))

    @app.put(BASE + "/budgets")
    async def put_budget(request: Request):
        actor = await web.actor(request)
        body = await parse(request, BudgetIn)
        return await call(models.set_budget, actor, body.scope_key, body.monthly_usd)


__all__ = ["install_model_routes"]
