"""HTTP routes of the tool gateway (ADR 0010): the admin's limits screen and the tools' actions."""

from __future__ import annotations

import asyncio
import re
from typing import Annotated, Literal

from fastapi import Request, Response
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.integrations.application import tool_simulation
from kubbiai.platform.integrations.application.tool_gateway import ToolGateway
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Forbidden, Invalid, NotFound

Kind = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,23}$")]
LimitKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]


class LimitsIn(Model):
    preset: Literal["conservador", "padrao", "alto", "custom"] = "custom"
    values: dict[LimitKey, int] = {}
    shadow: bool = False
    version: int | None = None


EdgeKey = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]


class ActionIn(Model):
    # One connection, or the person's connections on several edges (ADR 0011): "todos" = every edge.
    source_id: int | None = None
    edges: Annotated[list[EdgeKey], Field(min_length=1, max_length=20)] | Literal["todos"] | None = None
    params: dict = {}


class SimulateIn(Model):
    source_id: int


class AnswerIn(Model):
    """An edge executor's answer: the tool's result, its refusal, or why it could not be reached."""

    ok: bool
    result: dict | list | str | None = None
    partial: bool = False
    tool_error: Annotated[str, Field(max_length=240)] | None = None
    code: Annotated[str, Field(max_length=80)] | None = None
    status: int | None = None
    retry_after: float | None = None


ZONE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
EXECUTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


def is_agent(request: Request) -> bool:
    return request.headers.get("x-tool-caller", "").strip().lower() == "agent"


def install_tool_routes(app, web: Web, gateway: ToolGateway, teams, *, demo: bool, edges):
    base = API + "/integrations/tool-limits"
    tools = API + "/integrations/tools"

    @app.get(base)
    async def limits(request: Request):
        return await call(gateway.catalog, await web.actor(request))

    @app.put(base + "/{kind}")
    async def put_limits(kind: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, LimitsIn)
        return await call(gateway.put, actor, kind, body.model_dump())

    @app.get(tools + "/actions")
    async def actions(request: Request):
        actor = await web.actor(request)
        return {"data": await call(gateway.actions_for, actor)}

    @app.get(tools + "/calls/pending")
    async def pending(request: Request):
        return await call(gateway.pending, await web.actor(request))

    @app.post(tools + "/calls/{call_id}/approve")
    async def approve(call_id: str, request: Request):
        actor = await web.actor(request)
        return await gateway.approve(actor, number(call_id, "call_id"), agent=is_agent(request))

    @app.post(tools + "/calls/{call_id}/reject")
    async def reject(call_id: str, request: Request):
        actor = await web.actor(request)
        return await call(gateway.reject, actor, number(call_id, "call_id"), agent=is_agent(request))

    @app.post(tools + "/{kind}/{action}")
    async def run(kind: str, action: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ActionIn)
        # An agent acting for the person says so and queues behind people; nobody can rise above
        # their own lane (the detections lane is the platform's).
        if body.edges is not None:
            return await gateway.call_edges(actor, kind, action, body.model_dump(), agent=is_agent(request))
        if body.source_id is None:
            raise Invalid("source_required")
        return await gateway.call(actor, kind, action, body.model_dump(), agent=is_agent(request))

    # Edge executors (ADR 0010/0011): the platform's own processes inside an edge. Each holds its
    # edge's token, takes the granted calls of that edge only and sends back the tool's answer.

    def executor(request: Request, zone: str) -> str:
        edges.authenticate(zone, request.headers.get("authorization", ""))
        name = request.headers.get("x-executor-name", "")
        if not ZONE.fullmatch(zone) or not EXECUTOR.fullmatch(name):
            raise Invalid("invalid_executor")
        return name

    @app.post("/kubbi/platform/executors/{zone}/claim")
    async def claim(zone: str, request: Request):
        name = await asyncio.to_thread(executor, request, zone)
        work = await asyncio.to_thread(gateway.executor_claim, zone, name)
        return work if work is not None else Response(status_code=204)

    @app.post("/kubbi/platform/executors/{zone}/calls/{call_id}")
    async def answer(zone: str, call_id: str, request: Request):
        name = await asyncio.to_thread(executor, request, zone)
        body = await parse(request, AnswerIn)
        if not await asyncio.to_thread(
            gateway.executor_answer, zone, name, number(call_id, "call_id"), body.model_dump()
        ):
            raise Forbidden("call_not_yours")
        return {"stored": True}

    if demo:

        @app.post(base + "/{kind}/simulate")
        async def simulate(kind: str, request: Request):
            actor = await web.actor(request)
            body = await parse(request, SimulateIn)
            if gateway.spec(kind) is None:
                raise NotFound("tool_limits_not_found")
            return await tool_simulation.simulate(gateway, teams, actor, kind, body.source_id)
