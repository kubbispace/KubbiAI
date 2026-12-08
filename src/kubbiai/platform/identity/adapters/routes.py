"""HTTP routes of identity: /me, onboarding, teams and members, join requests, inbox and /org."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Request

from kubbiai.platform.identity.adapters.schemas import (
    JoinDecision,
    JoinIn,
    MemberIn,
    OnboardingIn,
    OrgContactIn,
    ProfileIn,
    RoleIn,
    TeamIn,
)
from kubbiai.platform.identity.application.service import IdentityService
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse


def install_identity_routes(app, web: Web, service: IdentityService, github_available: Callable[[], bool]):
    async def me_view(actor):
        return await call(service.me, actor, github_available=github_available())

    @app.get(API + "/me")
    async def me(request: Request):
        return await me_view(await web.actor(request))

    @app.put(API + "/me/profile")
    async def profile(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ProfileIn)
        await call(service.update_profile, actor, body.display_name, body.email, body.reach())
        return await me_view(await call(service.actor, actor.subject))

    @app.post(API + "/me/onboarding")
    async def onboarding(request: Request):
        actor = await web.actor(request)
        body = await parse(request, OnboardingIn)
        await call(service.onboarding_step, actor, body.step, body.done)
        return await me_view(actor)

    @app.post(API + "/me/onboarding/complete")
    async def onboarding_complete(request: Request):
        actor = await web.actor(request)
        await call(service.complete_onboarding, actor)
        return await me_view(actor)

    # Teams and members -------------------------------------------------------------------

    @app.get(API + "/teams")
    async def list_teams(request: Request):
        actor = await web.actor(request)
        mine = request.query_params.get("mine") in ("1", "true")
        return {"data": await call(service.teams_view, actor, mine=mine)}

    @app.post(API + "/teams", status_code=201)
    async def create_team(request: Request):
        actor = await web.actor(request)
        body = await parse(request, TeamIn)
        return await call(service.create_team, actor, body.name, body.description)

    @app.post(API + "/teams/{team_id}/members", status_code=201)
    async def add_member(team_id: str, request: Request):
        actor = await web.actor(request)
        team_id = number(team_id)
        body = await parse(request, MemberIn)
        return await call(service.add_member, actor, team_id, body.subject, body.display_name, body.role)

    @app.patch(API + "/teams/{team_id}/members/{subject:path}")
    async def change_role(team_id: str, subject: str, request: Request):
        actor = await web.actor(request)
        team_id = number(team_id)
        body = await parse(request, RoleIn)
        return await call(service.change_role, actor, team_id, subject, body.role)

    @app.delete(API + "/teams/{team_id}/members/{subject:path}")
    async def remove_member(team_id: str, subject: str, request: Request):
        actor = await web.actor(request)
        return await call(service.remove_member, actor, number(team_id), subject)

    # Join requests -----------------------------------------------------------------------

    @app.post(API + "/teams/{team_id}/join-requests", status_code=201)
    async def request_join(team_id: str, request: Request):
        actor = await web.actor(request)
        team_id = number(team_id)
        body = await parse(request, JoinIn)
        return await call(service.request_join, actor, team_id, body.message)

    @app.get(API + "/join-requests")
    async def join_requests(request: Request):
        actor = await web.actor(request)
        return {"data": await call(service.join_requests, actor)}

    async def decide(request_id: str, request: Request, status: str):
        actor = await web.actor(request)
        request_id = number(request_id)
        body = JoinDecision()
        if status == "approved" and (await request.body()).strip():
            body = await parse(request, JoinDecision)
        return await call(service.decide_join, actor, request_id, status, body.role)

    @app.post(API + "/join-requests/{request_id}/approve")
    async def approve_join(request_id: str, request: Request):
        return await decide(request_id, request, "approved")

    @app.post(API + "/join-requests/{request_id}/reject")
    async def reject_join(request_id: str, request: Request):
        return await decide(request_id, request, "rejected")

    # Inbox and organization chart --------------------------------------------------------

    @app.get(API + "/notifications")
    async def list_notifications(request: Request):
        actor = await web.actor(request)
        return await call(service.notifications, actor, request.query_params.get("state") or "all")

    @app.post(API + "/notifications/{notification_id}/archive")
    async def archive(notification_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.archive, actor, number(notification_id), True)

    @app.post(API + "/notifications/{notification_id}/unarchive")
    async def unarchive(notification_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.archive, actor, number(notification_id), False)

    @app.post(API + "/notifications/read-all")
    async def read_all(request: Request):
        actor = await web.actor(request)
        return {"updated": await call(service.mark_read, actor)}

    @app.post(API + "/notifications/{notification_id}/read")
    async def read_one(notification_id: str, request: Request):
        actor = await web.actor(request)
        return {"updated": await call(service.mark_read, actor, number(notification_id))}

    @app.get(API + "/org")
    async def organization(request: Request):
        actor = await web.actor(request)
        return await call(service.org_chart, actor)

    @app.get(API + "/org/contact")
    async def organization_contact(request: Request):
        return await call(service.organization_contact, await web.actor(request))

    @app.put(API + "/org/contact")
    async def set_organization_contact(request: Request):
        actor = await web.actor(request)
        body = await parse(request, OrgContactIn)
        return await call(service.set_organization_contact, actor, body.model_dump())

    @app.patch(API + "/org/contact")
    async def patch_organization_contact(request: Request):
        actor = await web.actor(request)
        body = await parse(request, OrgContactIn)
        values = body.model_dump(exclude_unset=True)
        return await call(service.set_organization_contact, actor, values, partial=True)
