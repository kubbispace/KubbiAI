"""HTTP routes of integrations: connectors and keys, the GitHub organization integration, the
person's GitHub link, repositories, photos and the GitHub webhook (the only route without session:
its HMAC signature is the authentication)."""

from __future__ import annotations

import secrets
import time
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from kubbiai.auth import AuthenticationError
from kubbiai.gateway_store import hashed
from kubbiai.platform.integrations.adapters.schemas import (
    CallIn,
    ConnectorIn,
    ConnectorPatchIn,
    CredentialIn,
    GitHubAppIn,
    TeamRepoIn,
)
from kubbiai.platform.integrations.application.accounts import GitHubAccounts
from kubbiai.platform.integrations.application.avatars import Avatars
from kubbiai.platform.integrations.application.connectors import ConnectorService
from kubbiai.platform.integrations.application.github import GitHubAutomation
from kubbiai.platform.integrations.application.github_setup import GitHubSetup
from kubbiai.platform.integrations.application.ports import GitHubError
from kubbiai.platform.integrations.domain.policy import policy
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Conflict, Invalid, NotFound, Unauthenticated
from kubbiai.platform.shared.domain.time import iso
from kubbiai.policy import Denied

LINK_SECONDS = 600
RETURNS = ("boas-vindas", "integracoes")


def install_connector_routes(app, web: Web, service: ConnectorService):
    @app.get(API + "/connectors")
    async def list_connectors(request: Request):
        return await call(service.list, await web.actor(request))

    @app.get(API + "/connectors/catalog")
    async def catalog(request: Request):
        return await call(service.catalog, await web.actor(request))

    @app.post(API + "/connectors", status_code=201)
    async def create_connector(request: Request):
        actor = await web.actor(request)
        body = await parse(request, ConnectorIn)
        return await call(service.create, actor, body.model_dump())

    @app.get(API + "/connectors/{connector_id}")
    async def get_connector(connector_id: str, request: Request):
        actor = await web.actor(request)
        connector_id = number(connector_id)

        def collect():
            return service.view(actor, service.visible(actor, connector_id), detail=True)

        return await call(collect)

    @app.patch(API + "/connectors/{connector_id}")
    async def patch_connector(connector_id: str, request: Request):
        actor = await web.actor(request)
        connector_id = number(connector_id)
        body = await parse(request, ConnectorPatchIn)
        return await call(service.update, actor, connector_id, body.model_dump(exclude_unset=True))

    @app.delete(API + "/connectors/{connector_id}", status_code=204)
    async def delete_connector(connector_id: str, request: Request):
        actor = await web.actor(request)
        await call(service.delete, actor, number(connector_id))
        return Response(status_code=204)

    @app.put(API + "/connectors/{connector_id}/credential")
    async def put_credential(connector_id: str, request: Request):
        actor = await web.actor(request)
        connector_id = number(connector_id)
        body = await parse(request, CredentialIn)
        return await call(
            service.put_credential, actor, connector_id, body.scope, body.value.get_secret_value()
        )

    @app.delete(API + "/connectors/{connector_id}/credential")
    async def delete_credential(connector_id: str, request: Request):
        actor = await web.actor(request)
        connector_id = number(connector_id)
        scope = request.query_params.get("scope", "user")
        return await call(service.delete_credential, actor, connector_id, scope)

    @app.post(API + "/connectors/{connector_id}/discover")
    async def discover_connector(connector_id: str, request: Request):
        actor = await web.actor(request)
        return await service.discover(actor, number(connector_id))

    @app.get(API + "/connector-calls/pending")
    async def pending_connector_calls(request: Request):
        actor = await web.actor(request)
        return await call(service.pending_approvals, actor)

    @app.post(API + "/connectors/{connector_id}/call", status_code=201)
    async def call_connector(connector_id: str, request: Request):
        actor = await web.actor(request)
        connector_id = number(connector_id)
        body = await parse(request, CallIn)
        arguments = body.model_dump(mode="json", exclude={"operation_id"})
        return await service.call(actor, connector_id, body.operation_id, arguments)

    @app.get(API + "/connectors/{connector_id}/calls")
    async def list_calls(connector_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.calls, actor, number(connector_id))


def install_github_routes(
    app,
    gateway,
    web: Web,
    automation: GitHubAutomation,
    accounts: GitHubAccounts,
    avatars: Avatars,
    setup_service: GitHubSetup,
):
    github = automation.github

    # The person's GitHub account ---------------------------------------------------------

    @app.get(API + "/github/connect")
    async def connect(request: Request):
        await web.actor(request)  # first access also creates the person

        def start():
            try:
                token, data = gateway.session(request)
            except (Denied, ValueError, AuthenticationError):
                raise Unauthenticated() from None
            if not github.user_auth:
                raise NotFound("github_not_configured")
            back = request.query_params.get("return", "boas-vindas")
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            # State and PKCE verifier bound to this session and origin, used once.
            gateway.store.put(
                "github_link",
                {
                    "subject": data["subject"],
                    "session": hashed(token),
                    "verifier": verifier,
                    "return": back if back in RETURNS else "boas-vindas",
                    "origin": gateway.origin(request),
                },
                time.time() + LINK_SECONDS,
                key=state,
            )
            return github.authorize_url(
                gateway.origin(request) + "/kubbi/platform/github/callback", state, verifier
            )

        return RedirectResponse(await call(start), status_code=302)

    @app.get("/kubbi/platform/github/callback")
    async def github_callback(request: Request, code: str = "", state: str = ""):
        try:
            token, data = await call(gateway.session, request, csrf=False)
        except (Denied, ValueError, AuthenticationError):
            return RedirectResponse("/kubbi/login?next=/kubbi/app/boas-vindas", status_code=302)

        def validate(record):
            # The state works once, for the same person, session and origin that started it.
            if (
                record["subject"] != data["subject"]
                or not secrets.compare_digest(record["session"], hashed(token))
                or record["origin"] != gateway.origin(request)
            ):
                raise Denied()

        try:
            record = await call(gateway.store.take, "github_link", state, validate)
        except (ValueError, Denied):
            return RedirectResponse("/kubbi/app/boas-vindas?" + urlencode({"github": "invalid_state"}), 302)
        back = "/kubbi/app/" + record["return"]
        try:
            await accounts.link(
                data["subject"],
                code,
                record["verifier"],
                record["origin"] + "/kubbi/platform/github/callback",
            )
        except GitHubError as error:
            return RedirectResponse(back + "?" + urlencode({"github": error.code}), 302)
        except Conflict:
            return RedirectResponse(back + "?" + urlencode({"github": "already_linked"}), 302)
        return RedirectResponse(back + "?github=connected", 302)

    @app.get(API + "/me/github")
    async def my_github(request: Request):
        actor = await web.actor(request)
        person = await call(accounts.teams.person, actor.subject)
        result = {
            "connected": bool(person and person["github_id"]),
            "login": person and person["github_login"],
        }
        if result["connected"]:
            try:
                result["teams"] = await github.user_teams(await accounts.user_token(actor.subject))
            except GitHubError as error:
                result.update(teams=[], error=error.code)
        return result

    @app.delete(API + "/me/github")
    async def disconnect(request: Request):
        actor = await web.actor(request)
        await call(accounts.unlink, actor.subject)
        return {"connected": False}

    # Organization integration ------------------------------------------------------------

    @app.get(API + "/integrations/github")
    async def integration(request: Request):
        actor = await web.actor(request)

        def collect():
            teams = automation.teams.teams()
            present = automation.repo.repos_for()
            rows = [
                {
                    "id": item["id"],
                    "org": item["account"],
                    "repos": len([r for r in present if r["installation_id"] == item["id"]]),
                    "teams": len([t for t in teams if t["installation_id"] == item["id"]]),
                    "status": item["status"],
                    "synced_at": iso(item["synced_at"]),
                    "sync_error": item["sync_error"],
                }
                for item in automation.repo.installations()
            ]
            return {
                "configured": github.configured,
                "user_auth": github.user_auth,
                "install_url": setup_service.install_url(actor),
                "app": setup_service.view(),
                "can_create_app": actor.admin and not github.configured,
                "installations": rows,
            }

        return await call(collect)

    @app.post(API + "/integrations/github/{installation_id}/sync", status_code=202)
    async def sync(installation_id: str, request: Request):
        actor = await web.actor(request)
        policy.require(actor, "integration.sync")
        installation_id = number(installation_id)
        if await call(automation.repo.installation, installation_id) is None:
            raise NotFound("installation_not_found")
        await call(
            automation.audit.record_now,
            actor.subject,
            "github_sync_requested",
            {"installation_id": installation_id},
        )
        automation.request_sync(installation_id)
        return {"status": "queued"}

    @app.get("/kubbi/platform/github/setup")
    async def setup(request: Request):
        """GitHub's post-install redirect: an admin's installation anywhere, a person's on their own
        account; the App JWT confirms what GitHub says."""
        actor = await web.actor(request)
        installation_id = number(request.query_params.get("installation_id"), "installation_id")
        if installation_id is None:
            raise Invalid("invalid_installation")
        await setup_service.installed(actor, installation_id)
        return RedirectResponse("/kubbi/app/integracoes?github=installed", status_code=302)

    # Creating the GitHub App through the platform (GitHub's manifest flow) ----------------------

    @app.post(API + "/integrations/github/app")
    async def create_app(request: Request):
        actor = await web.actor(request)
        body = (await parse(request, GitHubAppIn)).model_dump()

        def start():
            try:
                token, data = gateway.session(request)
            except (Denied, ValueError, AuthenticationError):
                raise Unauthenticated() from None
            state = secrets.token_urlsafe(32)
            target = setup_service.manifest(actor, body, gateway.origin(request), state)
            # The state works once, for this person, session and origin (like the account link).
            gateway.store.put(
                "github_app_manifest",
                {
                    "subject": data["subject"],
                    "session": hashed(token),
                    "origin": gateway.origin(request),
                    "public": bool(body.get("public")),
                },
                time.time() + LINK_SECONDS,
                key=state,
            )
            return target

        return await call(start)

    @app.get("/kubbi/platform/github/app/created")
    async def app_created(request: Request, code: str = "", state: str = ""):
        back = "/kubbi/app/integracoes"
        try:
            token, data = await call(gateway.session, request, csrf=False)
        except (Denied, ValueError, AuthenticationError):
            return RedirectResponse("/kubbi/login?next=" + back, status_code=302)

        def validate(record):
            if (
                record["subject"] != data["subject"]
                or not secrets.compare_digest(record["session"], hashed(token))
                or record["origin"] != gateway.origin(request)
            ):
                raise Denied()

        try:
            record = await call(gateway.store.take, "github_app_manifest", state, validate)
        except (ValueError, Denied):
            return RedirectResponse(back + "?" + urlencode({"github": "invalid_state"}), 302)
        try:
            await setup_service.created(data["subject"], code, record["public"])
        except GitHubError as error:
            return RedirectResponse(back + "?" + urlencode({"github": error.code}), 302)
        except Conflict as error:
            return RedirectResponse(back + "?" + urlencode({"github": error.code}), 302)
        return RedirectResponse(back + "?github=app_created", 302)

    # A team's repositories ------------------------------------------------------------------------

    @app.get(API + "/teams/{team_id}/repos")
    async def team_repos(team_id: str, request: Request):
        actor = await web.actor(request)
        return await call(setup_service.team_repos, actor, number(team_id))

    @app.get(API + "/teams/{team_id}/repos/linkable")
    async def linkable_repos(team_id: str, request: Request):
        actor = await web.actor(request)
        q = (request.query_params.get("q") or "").strip()[:100] or None
        offset = number(request.query_params.get("offset"), "offset") or 0
        if offset < 0:
            raise Invalid("invalid_page")
        return await call(setup_service.linkable, actor, number(team_id), q, offset)

    @app.post(API + "/teams/{team_id}/repos")
    async def link_repo(team_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, TeamRepoIn)
        return await call(setup_service.link, actor, number(team_id), body.repo)

    @app.delete(API + "/teams/{team_id}/repos")
    async def unlink_repo(team_id: str, request: Request):
        actor = await web.actor(request)
        repo = request.query_params.get("repo") or ""
        return await call(setup_service.unlink, actor, number(team_id), repo)

    @app.get(API + "/repos")
    async def list_repos(request: Request):
        actor = await web.actor(request)
        team_id = number(request.query_params.get("team_id"), "team_id")
        if team_id is not None and not policy.can(actor, "repos.view_team", team_id):
            raise NotFound("team_not_found")

        # Optional search and paging (`q`, `limit` up to 100, `offset`); without `limit`, every one.
        q = (request.query_params.get("q") or "").strip()[:100] or None
        limit = number(request.query_params.get("limit"), "limit")
        offset = number(request.query_params.get("offset"), "offset") or 0
        if limit is not None and not 1 <= limit <= 100 or offset < 0:
            raise Invalid("invalid_page")

        def view(r):
            return {
                "id": r["id"],
                "full_name": r["full_name"],
                "default_branch": r["default_branch"],
                "private": r["private"],
                "archived": r["archived"],
                "html_url": r["html_url"],
                "team_ids": automation.repo.repo_teams(r["id"]),
            }

        def collect():
            scope = [team_id] if team_id is not None else (None if actor.admin else actor.team_ids)
            if limit is None:
                return {"data": [view(r) for r in automation.repo.repos_for(scope, q=q)]}
            rows, total = automation.repo.repos_for(scope, q=q, limit=limit, offset=offset)
            return {"data": [view(r) for r in rows], "total": total}

        return await call(collect)

    @app.get(API + "/avatars/{github_id}")
    async def avatar(github_id: str, request: Request):
        await web.actor(request)
        found = await call(avatars.get, number(github_id))
        if found is None:
            raise NotFound("avatar_not_found")
        etag = '"' + found["etag"] + '"'
        headers = {
            "ETag": etag,
            # The gateway keeps no-store elsewhere; a photo may stay in this browser's private cache.
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        }
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(found["content"], media_type=found["content_type"], headers=headers)

    @app.post("/kubbi/platform/github/webhook")
    async def webhook(request: Request):
        status, body = await automation.accept(
            request.headers.get("x-github-event", ""),
            request.headers.get("x-github-delivery", ""),
            request.headers.get("x-hub-signature-256", ""),
            await request.body(),
        )
        return JSONResponse(body, status_code=status)
