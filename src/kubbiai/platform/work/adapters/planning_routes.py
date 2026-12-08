"""HTTP routes of work's Onda B (`/kubbi/platform/api/work`): backlog and sprints, reports, intake,
automation rules, SLA, templates and recurrences."""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from kubbiai.platform.shared.adapters.http import Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.platform.work.adapters.item_routes import BASE, if_match
from kubbiai.platform.work.adapters.planning_schemas import (
    AcceptIn,
    CompleteIn,
    FormIn,
    FormPatch,
    InstantiateIn,
    MergeIn,
    PolicyIn,
    PolicyPatch,
    RecurrenceIn,
    RecurrencePatch,
    RejectIn,
    RuleIn,
    RulePatch,
    RuleTestIn,
    SprintIn,
    SprintPatch,
    SubmitIn,
    TemplateIn,
    TemplatePatch,
)
from kubbiai.platform.work.application.automations import Automations
from kubbiai.platform.work.application.intake import Intake
from kubbiai.platform.work.application.items import VersionConflict
from kubbiai.platform.work.application.planning import Planning
from kubbiai.platform.work.application.sla import Sla
from kubbiai.platform.work.application.templates import Templates


def team_param(request: Request) -> int:
    team_id = number(request.query_params.get("team_id"), "team_id")
    if team_id is None:
        raise Invalid("team_required")
    return team_id


def install_planning_routes(
    app, web: Web, plan: Planning, intake: Intake, rules: Automations, sla: Sla, templates: Templates, collab
):
    async def versioned(function, read, actor, record_id, request, body):
        """`PATCH` with `If-Match`; a stale version answers 412 with the current record."""
        version = if_match(request)
        try:
            return await call(function, actor, record_id, version, body)
        except VersionConflict:
            return JSONResponse(
                {"detail": "version_conflict", "current": await call(read, record_id)}, status_code=412
            )

    # Backlog and sprints -----------------------------------------------------------------

    @app.get(BASE + "/backlog")
    async def backlog(request: Request):
        return await call(plan.backlog, await web.actor(request), team_param(request))

    @app.get(BASE + "/sprints")
    async def list_sprints(request: Request):
        actor = await web.actor(request)
        return await call(plan.sprints, actor, team_param(request), request.query_params.get("state") or None)

    @app.post(BASE + "/sprints", status_code=201)
    async def create_sprint(request: Request):
        actor = await web.actor(request)
        return await call(plan.create, actor, (await parse(request, SprintIn)).model_dump())

    @app.patch(BASE + "/sprints/{sprint_id}")
    async def patch_sprint(sprint_id: str, request: Request):
        actor = await web.actor(request)
        body = (await parse(request, SprintPatch)).model_dump(exclude_unset=True)
        return await versioned(
            plan.patch,
            lambda i: plan.sprint_view(plan.repo.sprint(i)),
            actor,
            number(sprint_id),
            request,
            body,
        )

    @app.post(BASE + "/sprints/{sprint_id}/start")
    async def start_sprint(sprint_id: str, request: Request):
        return await call(plan.start, await web.actor(request), number(sprint_id))

    @app.post(BASE + "/sprints/{sprint_id}/complete")
    async def complete_sprint(sprint_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, CompleteIn)
        return await call(plan.complete, actor, number(sprint_id), body.model_dump())

    # Reports -----------------------------------------------------------------------------

    @app.get(BASE + "/reports/burndown")
    async def burndown(request: Request):
        actor = await web.actor(request)
        sprint_id = number(request.query_params.get("sprint_id"), "sprint_id")
        if sprint_id is None:
            raise Invalid("sprint_required")
        return await call(plan.burndown, actor, sprint_id)

    @app.get(BASE + "/reports/velocity")
    async def velocity(request: Request):
        actor = await web.actor(request)
        count = number(request.query_params.get("sprints"), "sprints") or 6
        return await call(plan.velocity, actor, team_param(request), count)

    @app.get(BASE + "/reports/cycle-time")
    async def cycle_time(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(plan.cycle_time, actor, team_param(request), q.get("from"), q.get("to"))

    @app.get(BASE + "/reports/cfd")
    async def cfd(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(plan.cfd, actor, team_param(request), q.get("from"), q.get("to"))

    @app.get(BASE + "/reports/throughput")
    async def throughput(request: Request):
        actor = await web.actor(request)
        q = request.query_params
        return await call(
            plan.throughput, actor, team_param(request), q.get("from"), q.get("to"), q.get("bucket") or "week"
        )

    # Intake ------------------------------------------------------------------------------

    @app.get(BASE + "/intake/forms")
    async def forms(request: Request):
        actor = await web.actor(request)
        return await call(intake.forms, actor, number(request.query_params.get("team_id"), "team_id"))

    @app.post(BASE + "/intake/forms", status_code=201)
    async def create_form(request: Request):
        actor = await web.actor(request)
        return await call(intake.create_form, actor, (await parse(request, FormIn)).model_dump())

    @app.patch(BASE + "/intake/forms/{form_id}")
    async def patch_form(form_id: str, request: Request):
        actor = await web.actor(request)
        body = (await parse(request, FormPatch)).model_dump(exclude_unset=True)
        return await versioned(
            intake.patch_form,
            lambda i: intake.form_view(intake.repo.form(i)),
            actor,
            number(form_id),
            request,
            body,
        )

    @app.post(BASE + "/intake/forms/{form_id}/submit", status_code=201)
    async def submit(form_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, SubmitIn)
        created = await call(intake.submit, actor, number(form_id), body.model_dump(exclude_unset=True))
        return await call(collab.detail, actor, created["key"])

    @app.get(BASE + "/intake")
    async def queue(request: Request):
        actor = await web.actor(request)
        return await call(
            intake.queue, actor, team_param(request), request.query_params.get("state") or "pending"
        )

    @app.post(BASE + "/intake/{key}/accept")
    async def accept(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, AcceptIn)
        await call(intake.accept, actor, key, body.model_dump(exclude_unset=True))
        return await call(collab.detail, actor, key)

    @app.post(BASE + "/intake/{key}/reject")
    async def reject(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, RejectIn)
        await call(intake.reject, actor, key, body.reason)
        return await call(collab.detail, actor, key)

    @app.post(BASE + "/intake/{key}/merge")
    async def merge(key: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, MergeIn)
        await call(intake.merge, actor, key, body.target_key, body.comment)
        return await call(collab.detail, actor, key)

    # Rules -------------------------------------------------------------------------------

    @app.get(BASE + "/rules")
    async def list_rules(request: Request):
        return await call(rules.rules, await web.actor(request), team_param(request))

    @app.post(BASE + "/rules", status_code=201)
    async def create_rule(request: Request):
        actor = await web.actor(request)
        return await call(rules.create, actor, (await parse(request, RuleIn)).model_dump())

    @app.patch(BASE + "/rules/{rule_id}")
    async def patch_rule(rule_id: str, request: Request):
        actor = await web.actor(request)
        body = (await parse(request, RulePatch)).model_dump(exclude_unset=True)
        return await versioned(
            rules.patch, lambda i: rules.rule_view(rules.repo.rule(i)), actor, number(rule_id), request, body
        )

    @app.post(BASE + "/rules/{rule_id}/test")
    async def test_rule(rule_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, RuleTestIn)
        return await call(rules.test, actor, number(rule_id), body.key)

    @app.get(BASE + "/rules/{rule_id}/runs")
    async def rule_runs(rule_id: str, request: Request):
        return await call(rules.runs, await web.actor(request), number(rule_id))

    # SLA ---------------------------------------------------------------------------------

    @app.get(BASE + "/sla/policies")
    async def policies(request: Request):
        return await call(sla.policies, await web.actor(request), team_param(request))

    @app.post(BASE + "/sla/policies", status_code=201)
    async def create_policy(request: Request):
        actor = await web.actor(request)
        return await call(sla.create, actor, (await parse(request, PolicyIn)).model_dump(exclude_none=True))

    @app.patch(BASE + "/sla/policies/{policy_id}")
    async def patch_policy(policy_id: str, request: Request):
        actor = await web.actor(request)
        body = (await parse(request, PolicyPatch)).model_dump(exclude_unset=True)
        return await versioned(
            sla.patch, lambda i: sla.policy_view(sla.repo.policy(i)), actor, number(policy_id), request, body
        )

    @app.get(BASE + "/sla")
    async def sla_board(request: Request):
        actor = await web.actor(request)
        state = request.query_params.get("state")
        states = (state,) if state else ("running", "paused", "breached")
        return await call(sla.board, actor, team_param(request), states)

    # Templates and recurrences -----------------------------------------------------------

    @app.get(BASE + "/templates")
    async def list_templates(request: Request):
        return await call(templates.templates, await web.actor(request), team_param(request))

    @app.post(BASE + "/templates", status_code=201)
    async def create_template(request: Request):
        actor = await web.actor(request)
        return await call(templates.create, actor, (await parse(request, TemplateIn)).model_dump())

    @app.patch(BASE + "/templates/{template_id}")
    async def patch_template(template_id: str, request: Request):
        actor = await web.actor(request)
        body = (await parse(request, TemplatePatch)).model_dump(exclude_unset=True)
        return await versioned(
            templates.patch,
            lambda i: templates.template_view(templates.repo.template(i)),
            actor,
            number(template_id),
            request,
            body,
        )

    @app.post(BASE + "/templates/{template_id}/instantiate", status_code=201)
    async def instantiate(template_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, InstantiateIn)
        created = await call(templates.instantiate, actor, number(template_id), body.parent_key)
        return await call(collab.detail, actor, created["key"])

    @app.get(BASE + "/recurrences")
    async def list_recurrences(request: Request):
        return await call(templates.recurrences, await web.actor(request), team_param(request))

    @app.post(BASE + "/recurrences", status_code=201)
    async def create_recurrence(request: Request):
        actor = await web.actor(request)
        return await call(
            templates.create_recurrence, actor, (await parse(request, RecurrenceIn)).model_dump()
        )

    @app.patch(BASE + "/recurrences/{recurrence_id}")
    async def patch_recurrence(recurrence_id: str, request: Request):
        actor = await web.actor(request)
        body = (await parse(request, RecurrencePatch)).model_dump(exclude_unset=True)
        return await call(templates.patch_recurrence, actor, number(recurrence_id), body)
