"""HTTP of the task workspaces' network allowlist (docs/task-workspaces.md §6.1): people under
`/kubbi/platform/api/network` (session); the egress proxy under `/kubbi/platform/code-runners/egress`
(the code runner's token)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Request
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.operations.application.code import CodeRuns
from kubbiai.platform.operations.application.egress import EgressService
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse

BASE = API + "/network"
RUNNER = "/kubbi/platform/code-runners/egress"
Host = Annotated[str, Field(min_length=1, max_length=255)]
Repo = Annotated[str, Field(min_length=3, max_length=201)]
Reason = Annotated[str, Field(min_length=1, max_length=300)]


class PolicyIn(Model):
    preset: bool | None = None
    agent: Literal["off", "admin", "teams"] | None = None
    team_rules: Literal["yes", "approval", "no"] | None = None
    deny: Annotated[list[Host], Field(max_length=200)] | None = None
    max_days: Annotated[int, Field(ge=1, le=365)] | None = None
    learning: bool | None = None


class RuleIn(Model):
    scope: Literal["organization", "team", "repository"]
    team_id: int | None = None
    repo: Repo | None = None
    host: Host
    subdomains: bool = False
    path_prefix: Annotated[str, Field(max_length=301)] | None = None
    methods: Literal["read", "all"] = "read"
    phase: Literal["prepare", "agent", "both"] = "prepare"
    duration: Literal["run", "days", "permanent"] = "permanent"
    days: Annotated[int, Field(ge=1, le=365)] | None = None
    reason: Reason


class DecisionIn(Model):
    approve: bool
    note: Annotated[str, Field(max_length=300)] = ""
    host: Host | None = None
    subdomains: bool | None = None
    path_prefix: Annotated[str, Field(max_length=301)] | None = None
    methods: Literal["read", "all"] | None = None
    duration: Literal["run", "days", "permanent"] | None = None
    days: Annotated[int, Field(ge=1, le=365)] | None = None


class BlockedItem(Model):
    host: Host
    port: Annotated[int, Field(ge=1, le=65535)] = 443
    method: Annotated[str, Field(max_length=10)] = "CONNECT"
    path: Annotated[str, Field(max_length=2000)] | None = None
    phase: Literal["prepare", "agent"] = "agent"
    step: Annotated[str, Field(max_length=500)] | None = None


class BlockedIn(Model):
    team_id: int | None = None
    repo: Repo
    items: Annotated[list[BlockedItem], Field(max_length=100)]


def page_of(request: Request) -> int:
    return max(0, min(number(request.query_params.get("page"), "page") or 0, 10_000))


def install_egress_routes(app, web: Web, egress: EgressService, code: CodeRuns):
    @app.get(BASE + "/policy")
    async def policy(request: Request):
        await web.actor(request)
        return await call(egress.policy)

    @app.put(BASE + "/policy")
    async def put_policy(request: Request):
        actor = await web.actor(request)
        body = await parse(request, PolicyIn)
        version = request.headers.get("if-match", "").strip('"') or None
        return await call(
            egress.set_policy,
            actor,
            int(version) if version and version.isdigit() else None,
            body.model_dump(exclude_none=True),
        )

    @app.get(BASE + "/rules")
    async def rules(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(egress.list_rules, actor, q.get("scope") or None, q.get("q", ""), page_of(request))

    @app.post(BASE + "/rules", status_code=201)
    async def add_rule(request: Request):
        actor = await web.actor(request)
        return await call(egress.add_rule, actor, (await parse(request, RuleIn)).model_dump())

    @app.delete(BASE + "/rules/{rule_id}", status_code=204)
    async def remove_rule(rule_id: str, request: Request):
        from fastapi import Response

        await call(egress.remove_rule, await web.actor(request), number(rule_id))
        return Response(status_code=204)

    @app.get(BASE + "/effective")
    async def effective(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(egress.effective, actor, number(q.get("team_id"), "team_id"), q.get("repo") or None)

    @app.get(BASE + "/observed")
    async def observed(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            egress.observed, actor, number(q.get("team_id"), "team_id"), q.get("repo", ""), page_of(request)
        )

    @app.post(BASE + "/requests", status_code=201)
    async def request_access(request: Request):
        actor = await web.actor(request)
        return await call(egress.request, actor, (await parse(request, RuleIn)).model_dump())

    @app.get(BASE + "/requests")
    async def requests(request: Request):
        actor = await web.actor(request)
        return await call(
            egress.list_requests, actor, request.query_params.get("status") or None, page_of(request)
        )

    @app.post(BASE + "/requests/{request_id}/decision")
    async def decide(request_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, DecisionIn)
        changes = body.model_dump(exclude={"approve", "note"})
        return await call(egress.decide, actor, number(request_id), body.approve, changes, body.note)

    # The egress proxy (code runner token) ------------------------------------------------

    @app.get(RUNNER + "/rules")
    async def compiled(request: Request):
        await call(code.authenticate, request.headers.get("authorization", ""))
        q = request.query_params
        return await call(egress.compiled, number(q.get("team_id"), "team_id"), q.get("repo") or None)

    @app.post(RUNNER + "/blocked")
    async def blocked(request: Request):
        await call(code.authenticate, request.headers.get("authorization", ""))
        body = await parse(request, BlockedIn)
        items = [i.model_dump() for i in body.items]
        return {"recorded": await call(egress.report_blocked, body.team_id, body.repo, items)}


__all__ = ["install_egress_routes"]
