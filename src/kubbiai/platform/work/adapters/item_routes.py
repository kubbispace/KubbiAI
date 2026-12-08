"""HTTP routes of work v3 (`/kubbi/platform/api/work`): items, transitions, rank, history, comments,
watchers, links, attachments, bulk edit, saved views and boards, and configuration.

Writes to an item answer with `ETag: "<version>"`; `PATCH` needs `If-Match` (428 without it,
412 with the current item when it is stale). Filters go in the body, never in the URL."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import DomainError, Invalid
from kubbiai.platform.work.adapters.item_schemas import (
    BulkIn,
    CommentBody,
    FieldIn,
    FieldPatch,
    ItemActionIn,
    ItemFields,
    ItemIn,
    LinkIn,
    MoveIn,
    OptionIn,
    RankIn,
    SearchIn,
    SettingsIn,
    SpaceTypesIn,
    TransitionIn,
    TypeIn,
    TypePatch,
    ViewDataIn,
    ViewIn,
    ViewPatch,
    WorkflowIn,
)
from kubbiai.platform.work.application.collaboration import MAX_ATTACHMENT, Collaboration
from kubbiai.platform.work.application.configuration import Configuration
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.application.saved_views import SavedViews

BASE = API + "/work"


def if_match(request: Request, required: bool = True) -> int | None:
    raw = request.headers.get("if-match", "").strip()
    if not raw:
        if required:
            raise DomainError("version_required", 428)
        return None
    value = raw.removeprefix("W/").strip('"')
    if not value.isdigit() or len(value) > 9:
        raise Invalid("invalid_if_match")
    return int(value)


def tagged(body: dict) -> JSONResponse:
    return JSONResponse(body, headers={"ETag": f'"{body["version"]}"'})


def install_item_routes(
    app, web: Web, items: ItemService, collab: Collaboration, config: Configuration, saved: SavedViews
):
    async def detail(actor, key):
        return tagged(await call(collab.detail, actor, key))

    async def stale(actor, key):
        """412 with the item as it is now, so the client can merge and retry."""
        current = await call(collab.detail, actor, key)
        return JSONResponse({"detail": "version_conflict", "current": current}, status_code=412)

    # Schema and search -------------------------------------------------------------------

    @app.get(BASE + "/schema")
    async def schema(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            config.schema,
            actor,
            number(q.get("team_id"), "team_id"),
            number(q.get("product_id"), "product_id"),
        )

    @app.post(BASE + "/items/search")
    async def search(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SearchIn)
        if body.view_id is not None:
            return await call(saved.data, actor, body.view_id, body.quick_filters, body.cursor, body.limit)
        return await call(items.search, actor, body.filter, body.sort, cursor=body.cursor, limit=body.limit)

    @app.post(BASE + "/items/bulk")
    async def bulk(request: Request):
        actor = await web.actor(request)
        body = await parse(request, BulkIn)
        patch = body.patch.model_dump(exclude_unset=True) if body.patch else None
        return await call(items.bulk, actor, body.keys, patch, body.to_status, body.comment)

    # Items -------------------------------------------------------------------------------

    @app.post(BASE + "/items", status_code=201)
    async def create(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ItemIn)
        created = await call(items.create, actor, body.model_dump(exclude_unset=True))
        response = await detail(actor, created["key"])
        response.status_code = 201
        return response

    @app.get(BASE + "/items/{key}")
    async def get_item(key: str, request: Request):
        return await detail(await web.actor(request), key)

    @app.patch(BASE + "/items/{key}")
    async def patch_item(key: str, request: Request):
        actor = await web.actor(request)
        version = if_match(request)
        body = await parse(request, ItemFields)
        try:
            await call(items.patch, actor, key, version, body.model_dump(exclude_unset=True))
        except VersionConflict:
            return await stale(actor, key)
        return await detail(actor, key)

    @app.get(BASE + "/items/{key}/transitions")
    async def list_transitions(key: str, request: Request):
        actor = await web.actor(request)

        def collect():
            return {"data": items.transitions(actor, items.visible(actor, key))}

        return await call(collect)

    @app.post(BASE + "/items/{key}/transitions")
    async def transition(key: str, request: Request):
        actor = await web.actor(request)
        version = if_match(request, required=False)
        body = await parse(request, TransitionIn)
        try:
            await call(
                items.transition, actor, key, body.to_status, body.comment, body.fields, version=version
            )
        except VersionConflict:
            return await stale(actor, key)
        return await detail(actor, key)

    @app.post(BASE + "/items/{key}/actions")
    async def act(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ItemActionIn)
        if body.action == "send_to_pipeline":
            await call(items.send_to_pipeline, actor, key)
        else:
            await call(items.pipeline_action, actor, key, body.action, body.comment, body.data)
        return await detail(actor, key)

    @app.post(BASE + "/items/{key}/rank")
    async def rank(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, RankIn)
        await call(items.rank, actor, key, body.before_key, body.after_key)
        return await detail(actor, key)

    @app.get(BASE + "/items/{key}/history")
    async def history(key: str, request: Request):
        actor = await web.actor(request)
        return await call(collab.history, actor, key, request.query_params.get("cursor") or None)

    # Comments and watchers ---------------------------------------------------------------

    @app.get(BASE + "/items/{key}/comments")
    async def comments(key: str, request: Request):
        return await call(collab.comments, await web.actor(request), key)

    @app.post(BASE + "/items/{key}/comments", status_code=201)
    async def add_comment(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, CommentBody)
        return await call(collab.add_comment, actor, key, body.body_md)

    @app.patch(BASE + "/comments/{comment_id}")
    async def edit_comment(comment_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, CommentBody)
        return await call(collab.edit_comment, actor, number(comment_id), body.body_md)

    @app.delete(BASE + "/comments/{comment_id}")
    async def delete_comment(comment_id: str, request: Request):
        return await call(collab.delete_comment, await web.actor(request), number(comment_id))

    @app.get(BASE + "/items/{key}/watchers")
    async def watchers(key: str, request: Request):
        return await call(collab.watchers, await web.actor(request), key)

    @app.put(BASE + "/items/{key}/watchers/me")
    async def watch(key: str, request: Request):
        return await call(collab.watch, await web.actor(request), key, True)

    @app.delete(BASE + "/items/{key}/watchers/me")
    async def unwatch(key: str, request: Request):
        return await call(collab.watch, await web.actor(request), key, False)

    # Links and attachments ---------------------------------------------------------------

    @app.get(BASE + "/items/{key}/links")
    async def links(key: str, request: Request):
        return await call(collab.links, await web.actor(request), key)

    @app.post(BASE + "/items/{key}/links", status_code=201)
    async def add_link(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, LinkIn)
        return await call(collab.add_link, actor, key, body.type, body.target_key, body.direction)

    @app.delete(BASE + "/links/{link_id}")
    async def delete_link(link_id: str, request: Request):
        return await call(collab.delete_link, await web.actor(request), number(link_id))

    @app.get(BASE + "/items/{key}/attachments")
    async def attachments(key: str, request: Request):
        return await call(collab.attachments, await web.actor(request), key)

    @app.post(BASE + "/items/{key}/attachments", status_code=201)
    async def upload(key: str, request: Request):
        actor = await web.actor(request)
        if not request.headers.get("content-type", "").startswith("multipart/form-data"):
            raise Invalid("multipart_required")
        form = await request.form(max_files=1, max_fields=2)
        file = form.get("file")
        if file is None or isinstance(file, str):
            raise Invalid("file_required")
        content = await file.read(MAX_ATTACHMENT + 1)
        return await call(collab.add_attachment, actor, key, file.filename or "", content)

    @app.get(BASE + "/attachments/{attachment_id}")
    async def download(attachment_id: str, request: Request):
        actor = await web.actor(request)
        row, content = await call(collab.download, actor, number(attachment_id))
        disposition = "attachment; filename*=UTF-8''" + quote(row["filename"], safe="")
        return Response(
            content,
            media_type=row["media_type"],
            headers={
                "Content-Disposition": disposition,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            },
        )

    @app.delete(BASE + "/attachments/{attachment_id}")
    async def delete_attachment(attachment_id: str, request: Request):
        return await call(collab.delete_attachment, await web.actor(request), number(attachment_id))

    # Views and boards --------------------------------------------------------------------

    @app.get(BASE + "/views")
    async def list_views(request: Request):
        actor = await web.actor(request)
        return await call(saved.list, actor, number(request.query_params.get("team_id"), "team_id"))

    @app.post(BASE + "/views", status_code=201)
    async def create_view(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ViewIn)
        return await call(saved.create, actor, body.model_dump())

    @app.get(BASE + "/views/{view_id}")
    async def get_view(view_id: str, request: Request):
        return await call(saved.get, await web.actor(request), number(view_id))

    @app.patch(BASE + "/views/{view_id}")
    async def patch_view(view_id: str, request: Request):
        actor = await web.actor(request)
        version = if_match(request)
        body = await parse(request, ViewPatch)
        try:
            return await call(
                saved.patch, actor, number(view_id), version, body.model_dump(exclude_unset=True)
            )
        except VersionConflict:
            current = await call(saved.get, actor, number(view_id))
            return JSONResponse({"detail": "version_conflict", "current": current}, status_code=412)

    @app.delete(BASE + "/views/{view_id}")
    async def delete_view(view_id: str, request: Request):
        return await call(saved.delete, await web.actor(request), number(view_id))

    @app.post(BASE + "/views/{view_id}/data")
    async def view_data(view_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ViewDataIn)
        return await call(saved.data, actor, number(view_id), body.quick_filters, body.cursor, body.limit)

    @app.post(BASE + "/views/{view_id}/move")
    async def move(view_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, MoveIn)
        await call(
            saved.move, actor, number(view_id), body.key, body.column_id, body.before_key, body.after_key
        )
        return await detail(actor, body.key)

    # Configuration -----------------------------------------------------------------------

    @app.get(BASE + "/config/types")
    async def types(request: Request):
        return await call(config.types, await web.actor(request))

    @app.post(BASE + "/config/types", status_code=201)
    async def create_type(request: Request):
        actor = await web.actor(request)
        body = await parse(request, TypeIn)
        return await call(config.put_type, actor, body.model_dump(), create=True)

    @app.patch(BASE + "/config/types/{key}")
    async def patch_type(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, TypePatch)
        return await call(
            config.put_type, actor, {"key": key, **body.model_dump(exclude_unset=True)}, create=False
        )

    @app.get(BASE + "/config/workflow")
    async def workflow(request: Request):
        await web.actor(request)
        return await call(config.workflow_view, number(request.query_params.get("team_id"), "team_id"))

    @app.put(BASE + "/config/workflow")
    async def put_workflow(request: Request):
        actor = await web.actor(request)
        version = if_match(request, required=False)
        body = await parse(request, WorkflowIn)
        values = body.model_dump()
        team_id = values.pop("team_id")
        try:
            return await call(config.put_workflow, actor, team_id, values, version)
        except VersionConflict:
            current = await call(config.workflow_view, team_id)
            return JSONResponse({"detail": "version_conflict", "current": current}, status_code=412)

    @app.get(BASE + "/config/fields")
    async def fields(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            config.fields,
            actor,
            number(q.get("team_id"), "team_id"),
            number(q.get("product_id"), "product_id"),
        )

    @app.post(BASE + "/config/fields", status_code=201)
    async def create_field(request: Request):
        actor = await web.actor(request)
        body = await parse(request, FieldIn)
        return await call(config.create_field, actor, body.model_dump())

    @app.patch(BASE + "/config/fields/{definition_id}")
    async def patch_field(definition_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, FieldPatch)
        return await call(
            config.patch_field, actor, number(definition_id), body.model_dump(exclude_unset=True)
        )

    @app.post(BASE + "/config/fields/{definition_id}/options")
    async def add_option(definition_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, OptionIn)
        return await call(config.add_option, actor, number(definition_id), body.label)

    # The team's categories and components: suggestions while typing, kept per team.
    @app.get(BASE + "/terms")
    async def terms(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        if team_id is None:
            raise Invalid("team_required")
        return await call(items.terms, actor, team_id, request.query_params.get("kind", "label"))

    @app.delete(BASE + "/terms", status_code=204)
    async def archive_term(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        name = (request.query_params.get("name") or "").strip()
        if team_id is None or not name or len(name) > 60:
            raise Invalid("invalid_term")
        await call(items.archive_term, actor, team_id, request.query_params.get("kind", "label"), name)

    @app.get(BASE + "/config/space-types")
    async def space_types(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        if team_id is None:
            raise Invalid("team_required")
        return await call(config.space_types, actor, team_id)

    @app.put(BASE + "/config/space-types")
    async def put_space_types(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SpaceTypesIn)
        return await call(config.put_space_types, actor, body.team_id, body.types, body.preset)

    @app.get(BASE + "/config/settings")
    async def settings(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        if team_id is None:
            raise Invalid("team_required")
        return await call(config.settings, actor, team_id)

    @app.put(BASE + "/config/settings")
    async def put_settings(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SettingsIn)
        return await call(config.put_settings, actor, body.team_id, body.key_prefix)
