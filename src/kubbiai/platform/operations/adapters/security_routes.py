"""HTTP routes for KubbiAI's native Security Surface & Dual-Graph engine."""

from __future__ import annotations

from typing import Annotated

from fastapi import Request
from pydantic import Field

from kubbiai.models import Model
from kubbiai.platform.operations.application.security_surface import SecuritySurfaceService
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse


class ScopeIn(Model):
    team_id: int
    edge: Annotated[str, Field(max_length=40)] | None = None
    kind: Annotated[str, Field(max_length=16)]
    pattern: Annotated[str, Field(max_length=300)]
    effect: Annotated[str, Field(max_length=8)] = "allow"
    notes: Annotated[str, Field(max_length=300)] | None = None


class ScopeCheckIn(Model):
    team_id: int | None = None
    target: Annotated[str, Field(max_length=500)]


class AssetIn(Model):
    team_id: int
    edge: Annotated[str, Field(max_length=40)] | None = None
    type: Annotated[str, Field(max_length=16)]
    value: Annotated[str, Field(max_length=500)]
    source: Annotated[str, Field(max_length=40)] = "manual"
    attrs: dict = {}
    risk_score: int = 0
    parent_asset_id: int | None = None
    edge_kind: Annotated[str, Field(max_length=16)] = "related"


class EvidenceIn(Model):
    team_id: int
    asset_id: int | None = None
    investigation_id: int | None = None
    finding_id: int | None = None
    kind: Annotated[str, Field(max_length=24)] = "note"
    title: Annotated[str, Field(max_length=200)]
    summary: Annotated[str, Field(max_length=500)] | None = None
    payload: dict = {}


class FindingIn(Model):
    team_id: int
    asset_id: int | None = None
    investigation_id: int | None = None
    work_item_key: Annotated[str, Field(max_length=32)] | None = None
    external_source: Annotated[str, Field(max_length=40)] | None = None
    external_id: Annotated[str, Field(max_length=200)] | None = None
    title: Annotated[str, Field(max_length=240)]
    vuln_class: Annotated[str, Field(max_length=120)] | None = None
    severity: Annotated[str, Field(max_length=16)] = "medium"
    status: Annotated[str, Field(max_length=20)] = "open"
    poe_level: int = 1
    summary: Annotated[str, Field(max_length=4000)] = ""
    counterevidence: Annotated[str, Field(max_length=4000)] | None = None
    remediation_md: Annotated[str, Field(max_length=8000)] | None = None


class FindingPatch(Model):
    status: Annotated[str, Field(max_length=20)] | None = None
    severity: Annotated[str, Field(max_length=16)] | None = None
    poe_level: int | None = None
    counterevidence: Annotated[str, Field(max_length=4000)] | None = None
    remediation_md: Annotated[str, Field(max_length=8000)] | None = None
    work_item_key: Annotated[str, Field(max_length=32)] | None = None


class VerificationIn(Model):
    notes: Annotated[str, Field(max_length=500)] | None = None


class VerificationApproveIn(Model):
    outcome: Annotated[str, Field(max_length=20)] | None = None


class InvestigationIn(Model):
    team_id: int
    work_item_key: Annotated[str, Field(max_length=32)] | None = None
    kind: Annotated[str, Field(max_length=24)] = "soc_incident"
    title: Annotated[str, Field(max_length=200)]
    goal: Annotated[str, Field(max_length=2000)]
    asset_id: int | None = None


class InvestigationNodeIn(Model):
    kind: Annotated[str, Field(max_length=20)] = "fact"
    status: Annotated[str, Field(max_length=16)] | None = None
    title: Annotated[str, Field(max_length=200)]
    detail: Annotated[str, Field(max_length=4000)] | None = None
    asset_id: int | None = None
    evidence_id: int | None = None
    parent_node_id: int | None = None
    edge_kind: Annotated[str, Field(max_length=20)] = "supports"


class SideQuestionAnswerIn(Model):
    answer: Annotated[str, Field(max_length=4000)]


class ArtexSyncIn(Model):
    team_id: int


def _by_agent(request: Request) -> bool:
    return (request.headers.get("x-tool-caller") or "").strip().lower() == "agent"


def install_security_surface_routes(app, web: Web, service: SecuritySurfaceService):
    base = API + "/security"

    @app.get(base + "/summary")
    async def summary(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        return await call(service.summary, actor, team_id)

    @app.get(base + "/scopes")
    async def list_scopes(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        return await call(service.list_scopes, actor, team_id)

    @app.post(base + "/scopes", status_code=201)
    async def create_scope(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ScopeIn)
        return await call(service.create_scope, actor, body.model_dump())

    @app.delete(base + "/scopes/{scope_id}", status_code=204)
    async def delete_scope(scope_id: str, request: Request):
        actor = await web.actor(request)
        await call(service.delete_scope, actor, number(scope_id, "scope_id"))

    @app.post(base + "/scopes/check")
    async def check_scope(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ScopeCheckIn)
        return await call(service.check_scope, actor, body.model_dump())

    @app.get(base + "/assets")
    async def list_assets(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            service.list_assets,
            actor,
            team_id=number(q.get("team_id"), "team_id"),
            asset_type=q.get("type") or None,
            edge=q.get("edge") or None,
            q=q.get("q") or None,
        )

    @app.get(base + "/assets/graph")
    async def asset_graph(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        return await call(service.asset_graph, actor, team_id)

    @app.post(base + "/assets", status_code=201)
    async def create_asset(request: Request):
        actor = await web.actor(request)
        body = await parse(request, AssetIn)
        return await call(service.create_asset, actor, body.model_dump())

    @app.post(base + "/assets/{asset_id}/enrich")
    async def enrich_asset(asset_id: str, request: Request):
        actor = await web.actor(request)
        return await service.enrich_asset(actor, number(asset_id, "asset_id"))

    @app.get(base + "/evidence")
    async def list_evidence(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            service.list_evidence,
            actor,
            team_id=number(q.get("team_id"), "team_id"),
            asset_id=number(q.get("asset_id"), "asset_id"),
            finding_id=number(q.get("finding_id"), "finding_id"),
            investigation_id=number(q.get("investigation_id"), "investigation_id"),
        )

    @app.post(base + "/evidence", status_code=201)
    async def create_evidence(request: Request):
        actor = await web.actor(request)
        body = await parse(request, EvidenceIn)
        return await call(service.create_evidence, actor, body.model_dump())

    @app.get(base + "/findings")
    async def list_findings(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            service.list_findings,
            actor,
            team_id=number(q.get("team_id"), "team_id"),
            severity=q.get("severity") or None,
            status=q.get("status") or None,
            asset_id=number(q.get("asset_id"), "asset_id"),
            q=q.get("q") or None,
        )

    @app.post(base + "/findings", status_code=201)
    async def create_finding(request: Request):
        actor = await web.actor(request)
        body = await parse(request, FindingIn)
        return await call(service.create_finding, actor, body.model_dump())

    @app.get(base + "/findings/{finding_id}")
    async def get_finding(finding_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.get_finding, actor, number(finding_id, "finding_id"))

    @app.patch(base + "/findings/{finding_id}")
    async def patch_finding(finding_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, FindingPatch)
        return await call(
            service.patch_finding,
            actor,
            number(finding_id, "finding_id"),
            body.model_dump(exclude_unset=True),
        )

    @app.post(base + "/findings/{finding_id}/verifications", status_code=201)
    async def request_verification(finding_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, VerificationIn)
        return await call(
            service.request_verification,
            actor,
            number(finding_id, "finding_id"),
            body.model_dump(),
            by_agent=_by_agent(request),
        )

    @app.post(base + "/verifications/{verification_id}/approve")
    async def approve_verification(verification_id: str, request: Request):
        actor = await web.actor(request)
        raw = await request.body()
        body = (await parse(request, VerificationApproveIn)).model_dump() if raw.strip() else {}
        return await service.approve_verification(
            actor, number(verification_id, "verification_id"), body, by_agent=_by_agent(request)
        )

    @app.post(base + "/verifications/{verification_id}/reject")
    async def reject_verification(verification_id: str, request: Request):
        actor = await web.actor(request)
        return await call(
            service.reject_verification,
            actor,
            number(verification_id, "verification_id"),
            by_agent=_by_agent(request),
        )

    @app.get(base + "/investigations")
    async def list_investigations(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            service.list_investigations,
            actor,
            team_id=number(q.get("team_id"), "team_id"),
            status=q.get("status") or None,
        )

    @app.post(base + "/investigations", status_code=201)
    async def create_investigation(request: Request):
        actor = await web.actor(request)
        body = await parse(request, InvestigationIn)
        return await call(service.create_investigation, actor, body.model_dump())

    @app.get(base + "/investigations/{investigation_id}")
    async def get_investigation(investigation_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.get_investigation, actor, number(investigation_id, "investigation_id"))

    @app.post(base + "/investigations/{investigation_id}/nodes", status_code=201)
    async def add_node(investigation_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, InvestigationNodeIn)
        return await call(
            service.add_investigation_node,
            actor,
            number(investigation_id, "investigation_id"),
            body.model_dump(),
        )

    @app.post(base + "/investigations/{investigation_id}/nodes/{node_id}/answer")
    async def answer_side_question(investigation_id: str, node_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, SideQuestionAnswerIn)
        return await call(
            service.answer_side_question,
            actor,
            number(investigation_id, "investigation_id"),
            number(node_id, "node_id"),
            body.model_dump(),
        )

    @app.post(base + "/artex/sync")
    async def sync_artex(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ArtexSyncIn)
        return await service.sync_artex(actor, body.team_id)
