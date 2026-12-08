"""HTTP of task workspaces (docs/task-workspaces.md) for the cluster runner and the egress proxy,
authenticated with the cluster pool's runner token, outbound only (long polls, like code jobs)."""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastapi import Request, Response
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.operations.application.code import CodeRuns
from kubbiai.platform.operations.application.workspace_code import WorkspaceCode
from kubbiai.platform.operations.application.workspaces import WorkspaceService, topic
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import NotFound

BASE = "/kubbi/platform/code-runners/workspaces"
QUEUE = "workspaces"
CLAIM_SECONDS = 20.0
POLL_SECONDS = 2.0


class ClaimIn(Model):
    isolation: Literal["kubernetes"]
    instance: Annotated[str, Field(min_length=1, max_length=80)] = "padrao"


class StateIn(Model):
    state: Literal["ready", "failed", "closed"]
    error: Annotated[str, Field(max_length=500)] | None = None
    pod: Annotated[str, Field(max_length=120)] | None = None
    head_sha: Annotated[str, Field(max_length=40)] | None = None


class ResultIn(Model):
    result: dict | None = None
    error: Annotated[str, Field(max_length=500)] | None = None


class SessionIn(Model):
    workspace: Annotated[str, Field(min_length=3, max_length=40)]
    secret: Annotated[str, Field(min_length=1, max_length=200)]


def install_workspace_routes(app, workspaces: WorkspaceService, code: CodeRuns, live):
    async def runner_of(request: Request) -> dict:
        return await call(code.authenticate, request.headers.get("authorization", ""))

    @app.post(BASE + "/claim")
    async def claim(request: Request):
        runner = await runner_of(request)
        body = (await parse(request, ClaimIn)).model_dump()
        started = time.monotonic()
        while True:
            found = await workspaces.claim(runner, body)
            if found is not None:
                return found
            left = CLAIM_SECONDS - (time.monotonic() - started)
            if left <= 0 or await request.is_disconnected():
                return Response(status_code=204)
            await live.wait(QUEUE, min(POLL_SECONDS, left))

    @app.post(BASE + "/{workspace_id}/state")
    async def state(workspace_id: str, request: Request):
        runner = await runner_of(request)
        body = (await parse(request, StateIn)).model_dump(exclude_none=True)
        return await call(workspaces.report_state, runner, number(workspace_id), body)

    @app.post(BASE + "/{workspace_id}/calls/next")
    async def next_call(workspace_id: str, request: Request):
        runner = await runner_of(request)
        number_id = number(workspace_id)
        started = time.monotonic()
        while True:
            found = await call(workspaces.next_call, runner, number_id)
            if found is not None:
                return found
            left = CLAIM_SECONDS - (time.monotonic() - started)
            if left <= 0 or await request.is_disconnected():
                return Response(status_code=204)
            await live.wait(topic(number_id), min(POLL_SECONDS, left))

    @app.post(BASE + "/{workspace_id}/calls/{call_id}")
    async def result(workspace_id: str, call_id: str, request: Request):
        runner = await runner_of(request)
        body = (await parse(request, ResultIn)).model_dump()
        await call(workspaces.report_call, runner, number(workspace_id), number(call_id), body)
        return {"stored": True}

    @app.get(BASE + "/owned")
    async def owned(request: Request):
        return await call(workspaces.owned, await runner_of(request))

    @app.post("/kubbi/platform/code-runners/egress/session")
    async def egress_session(request: Request):
        await runner_of(request)
        body = await parse(request, SessionIn)
        return await call(workspaces.egress_session, body.workspace, body.secret)


def install_environment_route(app, web: Web, code: WorkspaceCode, visible):
    """`visible(actor, repo)`: the person sees the repository (an admin, or one of its teams)."""

    @app.get(API + "/workspaces/environment")
    async def environment(request: Request):
        actor = await web.actor(request)
        repo = (request.query_params.get("repo") or "").strip()
        if repo.count("/") != 1 or len(repo) > 201 or not await call(visible, actor, repo):
            raise NotFound("repo_not_found")
        return await code.describe(repo)


__all__ = ["install_workspace_routes", "install_environment_route", "QUEUE"]
