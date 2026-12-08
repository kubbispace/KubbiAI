"""HTTP routes of knowledge (`/kubbi/platform/api/knowledge`): library, reviews, search, read,
outline, browse, grep, retrieval tests and usage.

Uploads come as `multipart/form-data` (`file` plus the metadata fields; `tags` comma separated,
`metadata` as JSON); the editor sends JSON."""

from __future__ import annotations

import json

from fastapi import Request
from pydantic import ValidationError

from kubbiai.platform.knowledge.adapters.schemas import (
    DecisionIn,
    MemoryEditIn,
    MemoryIn,
    PromoteIn,
    ResourceIn,
    ResourceMeta,
    ResourcePatchIn,
    SearchTestIn,
    SkillStateIn,
    VersionIn,
)
from kubbiai.platform.knowledge.application.library import Library
from kubbiai.platform.knowledge.application.memory import Memory
from kubbiai.platform.knowledge.application.search import Search
from kubbiai.platform.knowledge.application.skills import UserSkills
from kubbiai.platform.knowledge.domain.formats import MAX_BYTES
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Invalid

BASE = API + "/knowledge"


async def upload(request: Request, model) -> tuple[object, bytes | None, str]:
    """(metadata, file bytes, file name) from JSON or multipart."""
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        return await parse(request, model), None, ""
    form = await request.form(max_files=1, max_fields=20)
    file = form.get("file")
    if file is None or isinstance(file, str):
        raise Invalid("file_required")
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise Invalid("too_large")
    fields = {k: v for k, v in form.items() if k != "file" and isinstance(v, str)}
    if "team_id" in fields:
        fields["team_id"] = number(fields["team_id"], "team_id")
    if "tags" in fields:
        fields["tags"] = [t for t in fields["tags"].split(",") if t.strip()]
    if "metadata" in fields:
        try:
            fields["metadata"] = json.loads(fields["metadata"])
        except ValueError:
            raise Invalid("invalid_request:metadata") from None
    meta_model = ResourceMeta if model is ResourceIn else None
    try:
        meta = meta_model.model_validate(fields) if meta_model else None
    except ValidationError as error:
        location = ".".join(str(part) for part in error.errors()[0]["loc"])
        raise Invalid("invalid_request:" + location) from None
    return meta, content, file.filename or ""


def install_knowledge_routes(
    app,
    web: Web,
    library: Library,
    search: Search,
    skills: UserSkills | None = None,
    memory: Memory | None = None,
):
    @app.get(BASE + "/resources")
    async def list_resources(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            library.list,
            actor,
            kind=q.get("kind") or None,
            scope=q.get("scope") or None,
            team_id=number(q.get("team_id"), "team_id"),
            status=q.get("status") or None,
            q=q.get("q") or None,
            limit=number(q.get("limit"), "limit"),
            offset=number(q.get("offset"), "offset"),
        )

    @app.post(BASE + "/resources", status_code=201)
    async def create(request: Request):
        actor = await web.actor(request)
        meta, content, filename = await upload(request, ResourceIn)
        return await call(library.create, actor, meta.model_dump(), file=content, filename=filename)

    @app.get(BASE + "/resources/{resource_id}")
    async def detail(resource_id: str, request: Request):
        return await call(library.detail, await web.actor(request), number(resource_id))

    @app.patch(BASE + "/resources/{resource_id}")
    async def patch_resource(resource_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, ResourcePatchIn)
        changes = body.model_dump(exclude_unset=True)
        if not changes:
            raise Invalid("no_changes")
        return await call(library.update_meta, actor, number(resource_id), changes)

    @app.get(BASE + "/resources/{resource_id}/versions/{version}")
    async def version(resource_id: str, version: str, request: Request):
        return await call(
            library.version, await web.actor(request), number(resource_id), number(version, "version")
        )

    @app.post(BASE + "/resources/{resource_id}/versions", status_code=201)
    async def new_version(resource_id: str, request: Request):
        actor = await web.actor(request)
        meta, content, filename = await upload(request, VersionIn)
        return await call(
            library.new_version,
            actor,
            number(resource_id),
            content_md=meta.content_md if content is None else None,
            file=content,
            filename=filename,
        )

    @app.post(BASE + "/resources/{resource_id}/promote", status_code=201)
    async def promote(resource_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, PromoteIn)
        return await call(library.promote, actor, number(resource_id), body.to_scope, body.team_id)

    @app.post(BASE + "/resources/{resource_id}/archive")
    async def archive(resource_id: str, request: Request):
        return await call(library.archive, await web.actor(request), number(resource_id))

    @app.get(BASE + "/reviews")
    async def reviews(request: Request):
        actor = await web.actor(request)
        return await call(library.reviews, actor, request.query_params.get("status") or None)

    async def decide(review_id: str, request: Request, approve: bool):
        actor = await web.actor(request)
        body = DecisionIn()
        if (await request.body()).strip():
            body = await parse(request, DecisionIn)
        return await call(library.decide, actor, number(review_id), approve, body.comment)

    @app.post(BASE + "/reviews/{review_id}/approve")
    async def approve(review_id: str, request: Request):
        return await decide(review_id, request, True)

    @app.post(BASE + "/reviews/{review_id}/reject")
    async def reject(review_id: str, request: Request):
        return await decide(review_id, request, False)

    if memory is not None:
        install_memory_routes(app, web, memory)

    def numbers(values: list[str], name: str) -> list[int]:
        return [number(v, name) for v in values[:50]]

    @app.get(BASE + "/search")
    async def search_route(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return {
            "data": await search.search(
                actor,
                q.get("q", ""),
                kind=q.get("kind") or None,
                scope=q.get("scope") or None,
                source=q.get("source") or None,
                tags=q.getlist("tag")[:20],
                resource_ids=numbers(q.getlist("resource_id"), "resource_id"),
                team_ids=numbers(q.getlist("team_id"), "team_id"),
                limit=number(q.get("limit"), "limit") or 10,
                mode=q.get("mode") or "hybrid",
                explain=q.get("explain") in ("1", "true"),
            )
        }

    @app.post(BASE + "/search/test")
    async def search_test(request: Request):
        actor = await web.actor(request)
        body = await parse(request, SearchTestIn)
        return await search.test(
            actor,
            body.q,
            mode=body.mode,
            filters=body.filters.model_dump(),
            as_=body.as_.model_dump() if body.as_ else None,
        )

    @app.get(BASE + "/read")
    async def read(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        resource_id = number(q.get("resource_id"), "resource_id")
        if resource_id is None:
            raise Invalid("resource_id_required")
        return await call(
            search.read,
            actor,
            resource_id,
            number(q.get("version"), "version"),
            q.get("anchor") or None,
            number(q.get("around"), "around") or 0,
            q.get("cursor") or None,
        )

    @app.get(BASE + "/outline")
    async def outline(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        resource_id = number(q.get("resource_id"), "resource_id")
        if resource_id is None:
            raise Invalid("resource_id_required")
        return await call(search.outline, actor, resource_id, number(q.get("version"), "version"))

    @app.get(BASE + "/browse")
    async def browse(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        data = await call(
            search.browse,
            actor,
            q.get("q", ""),
            kind=q.get("kind") or None,
            scope=q.get("scope") or None,
            tags=q.getlist("tag")[:20],
            limit=number(q.get("limit"), "limit") or 10,
        )
        return {"data": data}

    @app.get(BASE + "/grep")
    async def grep(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        data = await call(
            search.grep,
            actor,
            q.get("q", ""),
            regex=q.get("regex") in ("1", "true"),
            resource_ids=numbers(q.getlist("resource_id"), "resource_id"),
            limit=number(q.get("limit"), "limit") or 30,
        )
        return {"data": data}

    @app.get(BASE + "/resources/{resource_id}/usage")
    async def usage(resource_id: str, request: Request):
        return await call(search.usage, await web.actor(request), number(resource_id))

    @app.get(BASE + "/ingestion/{resource_id}")
    async def ingestion(resource_id: str, request: Request):
        return await call(library.ingestion, await web.actor(request), number(resource_id))

    if skills is None:
        return

    @app.get(BASE + "/skills/catalog")
    async def skill_catalog(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            skills.catalog_list,
            actor,
            category=q.get("category") or None,
            q=q.get("q") or None,
        )

    @app.get(BASE + "/skills/catalog/{slug}")
    async def skill_catalog_detail(slug: str, request: Request):
        return await call(skills.catalog_detail, await web.actor(request), slug)

    @app.post(BASE + "/skills/catalog/{slug}/install", status_code=201)
    async def skill_catalog_install(slug: str, request: Request):
        return await call(skills.install_from_catalog, await web.actor(request), slug)

    @app.get(BASE + "/skills/mine")
    async def my_skills(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        raw_enabled = q.get("enabled")
        enabled = None
        if raw_enabled in ("1", "true"):
            enabled = True
        elif raw_enabled in ("0", "false"):
            enabled = False
        return await call(
            skills.mine,
            actor,
            scope=q.get("scope") or None,
            enabled=enabled,
            q=q.get("q") or None,
            limit=number(q.get("limit"), "limit"),
            offset=number(q.get("offset"), "offset"),
        )

    @app.put(BASE + "/skills/{resource_id}/state")
    async def set_skill_state(resource_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, SkillStateIn)
        return await call(skills.set_state, actor, number(resource_id), body.enabled)

    @app.post(BASE + "/skills/{resource_id}/copy", status_code=201)
    async def copy_skill(resource_id: str, request: Request):
        return await call(skills.copy_to_personal, await web.actor(request), number(resource_id))


def install_memory_routes(app, web: Web, memory: Memory):
    """docs/memory.md: list (active or proposed), write, edit and forget memories; proposals are
    decided through the reviews above."""

    @app.get(BASE + "/memories")
    async def memories(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            memory.list,
            actor,
            status=q.get("status") or "active",
            scope=q.get("scope") or None,
            team_id=number(q.get("team_id"), "team_id"),
            product_id=number(q.get("product_id"), "product_id"),
            q=q.get("q") or None,
            limit=number(q.get("limit"), "limit"),
            offset=number(q.get("offset"), "offset"),
        )

    @app.post(BASE + "/memories", status_code=201)
    async def remember(request: Request):
        actor = await web.actor(request)
        body = await parse(request, MemoryIn)
        return await call(memory.remember, actor, body.model_dump(), {"kind": "person"})

    @app.put(BASE + "/memories/{resource_id}")
    async def edit(resource_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, MemoryEditIn)
        return await call(memory.edit, actor, number(resource_id), body.text)

    @app.delete(BASE + "/memories/{resource_id}")
    async def forget(resource_id: str, request: Request):
        return await call(memory.forget, await web.actor(request), number(resource_id))
