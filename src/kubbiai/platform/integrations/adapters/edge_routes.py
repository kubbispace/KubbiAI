"""HTTP routes of the edges (ADR 0011): the datacenters, their executors and connections."""

from __future__ import annotations

from typing import Annotated

from fastapi import Request
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.integrations.application.edges import Edges
from kubbiai.platform.shared.adapters.http import API, Web, call, parse

Key = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]


class EdgeIn(Model):
    key: Key
    name: Annotated[str, Field(min_length=1, max_length=60)]
    description: Annotated[str, Field(max_length=300)] | None = None
    central: bool = False


class EdgePatch(Model):
    name: Annotated[str, Field(min_length=1, max_length=60)] | None = None
    description: Annotated[str, Field(max_length=300)] | None = None
    central: bool | None = None
    enabled: bool | None = None


def install_edge_routes(app, web: Web, edges: Edges):
    base = API + "/integrations/edges"

    @app.get(base)
    async def listing(request: Request):
        return await call(edges.view, await web.actor(request))

    @app.post(base, status_code=201)
    async def create(request: Request):
        actor = await web.actor(request)
        body = await parse(request, EdgeIn)
        return await call(edges.create, actor, body.model_dump())

    @app.post(base + "/{key}/token")
    async def token(key: str, request: Request):
        # The token goes back once, in this answer; the platform keeps only its hash.
        return await call(edges.new_token, await web.actor(request), key)

    @app.patch(base + "/{key}")
    async def patch(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, EdgePatch)
        return await call(edges.patch, actor, key, body.model_dump(exclude_none=True))
