"""Connecting GitHub through the platform (docs/github.md).

- The admin creates the GitHub App with GitHub's manifest flow: GitHub hands the App's id, private
  key and secrets back once and the platform keeps them encrypted, so nobody copies a key. A server
  configuration (Helm/environment) still takes precedence.
- The App is installed on an organization (its teams and their repositories sync from GitHub) or
  on a personal account: the admin installs anywhere; a person installs on their own account once
  their GitHub is connected.
- Teams link repositories in the platform too: an admin links any repository the App reaches, a
  tech lead the repositories of their own personal account. GitHub's team repositories stay synced.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time

from kubbiai.platform.integrations.application.ports import GitHubError
from kubbiai.platform.integrations.domain import github as rules
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound

PAGE = 20


class GitHubSetup:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, client, automation):
        self.uow, self.repo, self.audit, self.github = uow, repo, audit, client
        # The installation sync (GitHubAutomation): register and discover installations.
        self.automation = automation
        self.teams = None  # identity: team(id), person(subject)
        self.stamp: float | None = None

    # The App ----------------------------------------------------------------------------------

    def load(self) -> bool:
        """The stored App, when the server configures none (at start and on each sweep, so every
        replica picks up an App another one created)."""
        if self.github.source == "server":
            return False
        stamp = self.repo.app_stamp()
        if stamp is None or stamp == self.stamp:
            return False
        found = self.repo.app()
        self.stamp = stamp
        return bool(found) and self.github.use_app(found)

    async def refresh(self):
        if await asyncio.to_thread(self.load):
            await self.automation.discover()

    def view(self) -> dict | None:
        if self.github.source == "server":
            return {"source": "server", "slug": self.github.app_slug or None}
        found = self.repo.app() if self.github.source == "platform" else None
        if found is None:
            return None
        return {
            "source": "platform",
            "name": found["name"],
            "slug": found["slug"],
            "owner": found["owner"],
            "owner_type": found["owner_type"],
            "public": bool(found["public"]),
            "html_url": found["html_url"],
        }

    def manifest(self, actor, body: dict, origin: str, state: str) -> dict:
        """What the browser posts to GitHub: the manifest and where (the person's account or an
        organization they own). The state was stored by the caller, bound to this session."""
        if not actor.admin:
            raise Forbidden("admin_only")
        if self.github.configured:
            raise Conflict("github_app_configured")
        owner, org, name = body.get("owner"), body.get("org"), (body.get("name") or "").strip()
        error = rules.app_request_errors(owner, org, name)
        if error:
            raise Invalid(error)
        manifest = rules.app_manifest(origin, name, public=bool(body.get("public")))
        return {
            "action": rules.manifest_target(self.github.web_url, owner, org, state),
            "manifest": json.dumps(manifest),
        }

    async def created(self, subject: str, code: str, public: bool) -> dict:
        """GitHub confirmed the manifest: the App's credentials, once, stored encrypted."""
        if self.github.configured:
            raise Conflict("github_app_configured")
        app = await self.github.convert_manifest(code)
        # No webhook (a local platform): a secret still signs nothing, but the client wants one.
        app["webhook_secret"] = app["webhook_secret"] or secrets.token_urlsafe(32)
        now = time.time()

        def save():
            with self.uow.begin() as tx:
                self.repo.save_app(
                    tx,
                    {
                        **app,
                        "public": public,
                        "created_by": subject,
                        "created_at": now,
                    },
                )
                self.audit.record(
                    tx,
                    subject,
                    "github_app_created",
                    {"app_id": app["app_id"], "slug": app["slug"], "owner": app["owner"]},
                )

        await asyncio.to_thread(save)
        await self.refresh()
        return self.view() or {}

    # Installations ----------------------------------------------------------------------------

    def install_url(self, actor) -> str | None:
        """Admins install anywhere; a person with GitHub connected, on their own account (a
        private App only installs on its owner's account)."""
        url = self.github.install_url
        if url is None or actor.admin:
            return url
        person = self.teams.person(actor.subject)
        login = person and person.get("github_login")
        if not login:
            return None
        found = self.repo.app() if self.github.source == "platform" else None
        if found is not None and not found["public"] and found["owner"].lower() != login.lower():
            return None
        return url

    async def installed(self, actor, installation_id: int):
        """GitHub's post-install return: an admin's installation anywhere, a person's on their own
        personal account only (the App's JWT confirms what GitHub says)."""
        if not self.github.configured:
            raise Invalid("invalid_installation")
        try:
            item = await self.github.installation(installation_id)
        except GitHubError:
            raise NotFound("installation_not_found") from None
        if not actor.admin:
            person = await asyncio.to_thread(self.teams.person, actor.subject)
            login = (person or {}).get("github_login") or ""
            account = item.get("account") or {}
            if (
                account.get("type") != "User"
                or account.get("login", "").lower() != login.lower()
                or not login
            ):
                raise Forbidden("not_your_account")
        await asyncio.to_thread(
            self.audit.record_now,
            actor.subject,
            "github_installed",
            {"installation_id": installation_id, "account": (item.get("account") or {}).get("login")},
        )
        await self.automation.register(item)

    # Repositories of a team -------------------------------------------------------------------

    def _team(self, team_id: int) -> dict:
        team = self.teams.team(team_id)
        if team is None:
            raise NotFound("team_not_found")
        return team

    def team_repos(self, actor, team_id: int) -> dict:
        self._team(team_id)
        if not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        return {
            "data": [
                {"full_name": r["full_name"], "source": r["source"]}
                for r in self.repo.team_repo_links(team_id)
            ],
            "can_link": actor.leads(team_id),
        }

    def _scope(self, actor) -> list[int] | None:
        """The installations whose repositories this person may link: all for an admin, else the
        ones on their own personal account."""
        if actor.admin:
            return None
        person = self.teams.person(actor.subject)
        login = ((person or {}).get("github_login") or "").lower()
        return [
            i["id"]
            for i in self.repo.installations()
            if login
            and i["account_type"] == "User"
            and i["account"].lower() == login
            and i["status"] == "active"
        ]

    def linkable(self, actor, team_id: int, q: str | None, offset: int) -> dict:
        self._team(team_id)
        if not actor.leads(team_id):
            raise Forbidden("tech_lead_only")
        rows, total = self.repo.linkable_repos(team_id, self._scope(actor), q, PAGE, offset)
        return {
            "data": [{"full_name": r["full_name"], "private": r["private"]} for r in rows],
            "total": total,
        }

    def link(self, actor, team_id: int, full_name: str) -> dict:
        self._team(team_id)
        if not actor.leads(team_id):
            raise Forbidden("tech_lead_only")
        repo = self.repo.repo(full_name)
        if repo is None or not repo["present"]:
            raise NotFound("repo_not_found")
        installation = self.repo.installation(repo["installation_id"]) or {}
        if installation.get("status") != "active":
            # The App no longer reaches it (uninstalled or suspended on GitHub).
            raise NotFound("repo_not_found")
        person = self.teams.person(actor.subject)
        if not rules.may_link_repo(actor.admin, True, (person or {}).get("github_login"), repo, installation):
            raise Forbidden("repo_not_linkable")
        with self.uow.begin() as tx:
            if self.repo.link_team_repo(tx, team_id, repo["id"]):
                self.audit.record(
                    tx, actor.subject, "team_repo_linked", {"team_id": team_id, "repo": full_name}
                )
        return self.team_repos(actor, team_id)

    def unlink(self, actor, team_id: int, full_name: str) -> dict:
        self._team(team_id)
        if not actor.leads(team_id):
            raise Forbidden("tech_lead_only")
        repo = self.repo.repo(full_name)
        if repo is None:
            raise NotFound("repo_not_found")
        with self.uow.begin() as tx:
            if not self.repo.unlink_team_repo(tx, team_id, repo["id"]):
                # GitHub's own team repositories change on GitHub, not here.
                raise Conflict("repo_from_github")
            self.audit.record(
                tx, actor.subject, "team_repo_unlinked", {"team_id": team_id, "repo": full_name}
            )
        return self.team_repos(actor, team_id)
