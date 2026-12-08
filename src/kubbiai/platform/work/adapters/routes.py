"""HTTP routes of work: pipeline, stats, products and cards."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Request

from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.platform.work.adapters.schemas import ActionIn, CardIn, CommentIn, ProductIn
from kubbiai.platform.work.application.views import WorkViews
from kubbiai.platform.work.application.workflow import Workflow
from kubbiai.platform.work.domain.stages import STAGE_IDS, STAGES


def install_work_routes(app, web: Web, flow: Workflow, views: WorkViews, extra_stats: Callable):
    """`extra_stats(actor)` adds the counters other contexts own (unread, heartbeats)."""

    async def detail(actor, key):
        card = await call(flow.visible_card, actor, key)
        return await call(views.detail, actor, card)

    @app.get(API + "/pipeline")
    async def pipeline(request: Request):
        await web.actor(request)
        return {"stages": list(STAGES)}

    @app.get(API + "/stats")
    async def stats(request: Request):
        actor = await web.actor(request)

        def compute():
            return {**views.stats(actor), **extra_stats(actor)}

        return await call(compute)

    @app.get(API + "/products")
    async def list_products(request: Request):
        await web.actor(request)
        return await call(views.products)

    @app.post(API + "/products", status_code=201)
    async def create_product(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ProductIn)

        def apply():
            product = flow.create_product(actor, body.model_dump())
            return views.product(product, {t["id"]: t for t in flow.teams.teams(archived=True)})

        return await call(apply)

    @app.get(API + "/cards")
    async def list_cards(request: Request):
        actor = await web.actor(request)
        query = request.query_params
        stage = query.get("stage") or None
        if stage is not None and stage not in STAGE_IDS:
            raise Invalid("invalid_stage")
        return await call(
            views.cards,
            actor,
            stage=stage,
            product_id=number(query.get("product_id"), "product_id"),
            team_id=number(query.get("team_id"), "team_id"),
            mine=query.get("mine") in ("1", "true"),
        )

    @app.post(API + "/cards", status_code=201)
    async def create_card(request: Request):
        actor = await web.actor(request)
        body = await parse(request, CardIn)
        card = await call(
            flow.create_card, actor, body.title, body.requirement, body.product_id, body.team_id, body.repo
        )
        return await call(views.detail, actor, card)

    @app.get(API + "/cards/{key}")
    async def get_card(key: str, request: Request):
        return await detail(await web.actor(request), key)

    @app.post(API + "/cards/{key}/actions")
    async def act(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ActionIn)
        await call(flow.act, actor, key, body.action, body.comment, body.data)
        return await detail(actor, key)

    @app.post(API + "/cards/{key}/comments", status_code=201)
    async def comment(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, CommentIn)
        await call(flow.comment, actor, key, body.body)
        return await detail(actor, key)
