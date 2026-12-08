"""Identity use cases: people and onboarding, teams and members, join requests, GitHub teams, inbox."""

from __future__ import annotations

import time

from kubbiai.platform.identity.application.directory import Directory
from kubbiai.platform.identity.application.ports import (
    Agents,
    Avatars,
    Humans,
    Installations,
    Products,
    TeamRepositories,
)
from kubbiai.platform.identity.domain import contact
from kubbiai.platform.identity.domain.membership import plan_members
from kubbiai.platform.identity.domain.organization import ordered, visible_teams
from kubbiai.platform.identity.domain.people import member_status, onboarding, prefill
from kubbiai.platform.identity.domain.policy import policy
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.application.viewer import member_viewing
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid, NotFound
from kubbiai.platform.shared.domain.events import notification
from kubbiai.platform.shared.domain.time import iso


class IdentityService:
    def __init__(self, uow: UnitOfWork, repo, audit: Audit, outbox: Outbox, admins: list[str]):
        self.uow, self.repo, self.audit, self.outbox = uow, repo, audit, outbox
        self.admins = frozenset(admins)
        # Ports to other contexts, set by the composition root.
        self.products: Products | None = None
        self.team_repos: TeamRepositories | None = None
        self.avatars: Avatars | None = None
        self.agents: Agents | None = None
        self.installations: Installations | None = None
        self.humans: Humans | None = None

    # People ------------------------------------------------------------------------------

    def actor(self, subject: str) -> Actor:
        memberships = self.repo.memberships(subject)
        person = self.repo.person(subject)
        name = person["display_name"] if person else next((m["display_name"] for m in memberships), subject)
        return Actor(subject, subject in self.admins, {m["team_id"]: m["role"] for m in memberships}, name)

    def enter(self, subject: str, tenant, iam_role, claims=None) -> Actor:
        """First access creates the person (prefilled from the token); later ones refresh IAM data."""
        known = self.repo.person(subject)
        if known is None:
            name, email = prefill(claims() if claims else {})
            with self.uow.begin() as tx:
                if self.repo.add_person(
                    tx, subject, display_name=name or subject, email=email, tenant=tenant, iam_role=iam_role
                ):
                    self.audit.record(tx, subject, "person_created", {})
        elif (tenant, iam_role) != (known["tenant"], known["iam_role"]) and (tenant or iam_role):
            with self.uow.begin() as tx:
                self.repo.set_iam(tx, subject, tenant, iam_role)
        return self.actor(subject)

    def person(self, subject: str) -> dict | None:
        return self.repo.person(subject)

    def team_ids(self, subject: str) -> list[int]:
        return [m["team_id"] for m in self.repo.memberships(subject)]

    def directory(self) -> Directory:
        settings = self.contact_settings() if member_viewing() else None
        return Directory(self.repo.people(), self.repo.github_identities(), self.avatars.ids(), settings)

    # Contact (Slack and Google Chat) -----------------------------------------------------

    def contact_settings(self) -> dict:
        return {**contact.NO_CONTACT, **(self.repo.org_setting("contact") or {})}

    def organization_contact(self, _actor: Actor) -> dict:
        """Any member reads it (the web builds Slack links with the workspace URL)."""
        return self.contact_settings()

    def set_organization_contact(self, actor: Actor, values: dict, *, partial=False) -> dict:
        """PUT replaces the whole setting; PATCH changes only the fields sent."""
        policy.require(actor, "org.contact.manage")
        settings = contact.organization({**self.contact_settings(), **values} if partial else values)
        with self.uow.begin() as tx:
            self.repo.set_org_setting(tx, "contact", settings, actor.subject)
            self.audit.record(tx, actor.subject, "org_contact_updated", settings)
        return settings

    def me(self, actor: Actor, *, github_available: bool) -> dict:
        person = self.repo.person(actor.subject) or {}
        products = self.products.for_teams(list(actor.roles))
        memberships = []
        for m in self.repo.memberships(actor.subject):
            owned = [p for p in products if p["team_id"] == m["team_id"]]
            memberships.append(
                {
                    "team_id": m["team_id"],
                    "team": m["team"],
                    "role": m["role"],
                    "source": m["team_source"],
                    "github_org": m["github_org"],
                    "product_id": owned[0]["id"] if owned else None,
                    "product": owned[0]["name"] if owned else None,
                    "products": [{"id": p["id"], "key": p["key"], "name": p["name"]} for p in owned],
                }
            )
        return {
            "subject": actor.subject,
            "name": actor.name,
            "avatar_url": self.directory().view(actor.subject)["avatar_url"],
            "display_name": person.get("display_name", actor.name),
            "email": person.get("email"),
            "slack_user_id": person.get("slack_user_id"),
            # NULL = Google Chat uses the corporate e-mail; `contact` is what members see.
            "chat_email": person.get("chat_email"),
            "contact": contact.contact(self.contact_settings(), person),
            "tenant": person.get("tenant"),
            "admin": actor.admin,
            "memberships": memberships,
            "onboarding": {
                **onboarding(person.get("onboarding")),
                "completed": bool(person.get("onboarding_completed")),
            },
            "github": {
                "available": github_available,
                "connected": bool(person.get("github_id")),
                "login": person.get("github_login"),
            },
        }

    def update_profile(self, actor: Actor, display_name: str, email: str | None, reach: dict | None = None):
        """`reach` has only the contact fields the person sent (`slack_user_id`, `chat_email`)."""
        reach = reach or {}
        found = {}
        if "slack_user_id" in reach:
            found["slack_user_id"] = contact.slack_user_id(reach["slack_user_id"])
        if "chat_email" in reach:
            found["chat_email"] = contact.chat_email(reach["chat_email"])
        with self.uow.begin() as tx:
            self.repo.set_profile(tx, actor.subject, display_name, email)
            self.repo.set_contact(tx, actor.subject, found)
            self.repo.set_onboarding(
                tx, actor.subject, onboarding(self.repo.onboarding_of(tx, actor.subject), profile=True)
            )
            self.audit.record(tx, actor.subject, "profile_updated", {})

    def onboarding_step(self, actor: Actor, step: str, done: bool):
        with self.uow.begin() as tx:
            state = onboarding(self.repo.onboarding_of(tx, actor.subject), **{step: done})
            self.repo.set_onboarding(tx, actor.subject, state)
            self.audit.record(tx, actor.subject, "onboarding_step", {"step": step, "done": done})

    def complete_onboarding(self, actor: Actor):
        with self.uow.begin() as tx:
            state = self.repo.onboarding_of(tx, actor.subject)
            self.repo.set_onboarding(tx, actor.subject, onboarding(state), completed=True)
            self.audit.record(tx, actor.subject, "onboarding_completed", {})

    # Teams and members -------------------------------------------------------------------

    def team(self, team_id) -> dict | None:
        return self.repo.team(team_id)

    def teams(self, team_ids=None, *, archived=False) -> list[dict]:
        return self.repo.teams(team_ids, archived=archived)

    def team_subjects(self, team_id, roles) -> list[str]:
        return self.repo.team_subjects(team_id, roles) if team_id is not None else []

    def teams_view(self, actor: Actor, *, mine: bool) -> list[dict]:
        directory = self.directory()
        teams = self.repo.teams(actor.team_ids if mine else None)
        members = self.repo.members([t["id"] for t in teams])
        products = self.products.for_teams([t["id"] for t in teams])
        result = []
        for team in teams:
            people = [m for m in members if m["team_id"] == team["id"]]
            view = {
                **team,
                "created_at": iso(team["created_at"]),
                "products": [
                    {"id": p["id"], "key": p["key"], "name": p["name"]}
                    for p in products
                    if p["team_id"] == team["id"]
                ],
                "repos": self.team_repos.names(team["id"]),
                "member_count": len(people),
                "my_role": actor.role(team["id"]),
            }
            if policy.can(actor, "team.members.view", team):
                view["members"] = [
                    {
                        "subject": m["subject"],
                        "display_name": m["display_name"],
                        "role": m["role"],
                        "source": m["source"],
                        "github_login": m["github_login"],
                        "avatar_url": directory.member(m)["avatar_url"],
                        "status": member_status(m["subject"]),
                        **directory.reach(m["subject"]),
                    }
                    for m in people
                ]
            result.append(view)
        return result

    def create_team(self, actor: Actor, name: str, description: str) -> dict:
        policy.require(actor, "team.create")
        with self.uow.begin() as tx:
            team_id = self.repo.add_team(tx, {"name": name, "description": description})
            self.audit.record(tx, actor.subject, "team_created", {"team_id": team_id, "name": name})
        team = self.repo.team(team_id)
        return {**team, "created_at": iso(team["created_at"])}

    def _managed_team(self, actor: Actor, team_id: int, *, hide=False) -> dict:
        team = self.repo.team(team_id)
        if team is None or (hide and not (actor.admin or actor.member_of(team_id))):
            raise NotFound("team_not_found")
        policy.require(actor, "team.manage", team)
        return team

    def add_member(self, actor: Actor, team_id: int, subject: str, display_name: str, role: str) -> dict:
        team = self._managed_team(actor, team_id)
        if team["source"] == "github":
            # GitHub teams take members from GitHub or from approved join requests.
            raise Conflict("managed_by_github")
        # Only people the gateway would log in: a typo cannot create a phantom member.
        if not self.humans.is_human(subject):
            raise Invalid("unknown_subject")
        with self.uow.begin() as tx:
            self.repo.put_member(tx, team_id, subject, display_name, role)
            self.audit.record(
                tx, actor.subject, "member_set", {"team_id": team_id, "subject": subject, "role": role}
            )
        person = self.directory().view(subject)
        return {
            "team_id": team_id,
            "subject": subject,
            "display_name": display_name,
            "role": role,
            "person": person,
        }

    def change_role(self, actor: Actor, team_id: int, subject: str, role: str) -> dict:
        self._managed_team(actor, team_id, hide=True)
        with self.uow.begin() as tx:
            if not self.repo.set_role(tx, team_id, subject, role):
                raise NotFound("member_not_found")
            self.audit.record(
                tx, actor.subject, "member_role", {"team_id": team_id, "subject": subject, "role": role}
            )
        return {
            "team_id": team_id,
            "subject": subject,
            "role": role,
            "person": self.directory().view(subject),
        }

    def remove_member(self, actor: Actor, team_id: int, subject: str) -> dict:
        self._managed_team(actor, team_id)
        current = self.repo.member(team_id, subject)
        if current is not None and current["source"] == "github":
            raise Conflict("managed_by_github")
        with self.uow.begin() as tx:
            if not self.repo.remove_member(tx, team_id, subject):
                raise NotFound("member_not_found")
            self.audit.record(tx, actor.subject, "member_removed", {"team_id": team_id, "subject": subject})
        return {"status": "removed"}

    # Join requests -----------------------------------------------------------------------

    def request_join(self, actor: Actor, team_id: int, message: str) -> dict:
        team = self.repo.team(team_id)
        if team is None or team["archived"]:
            raise NotFound("team_not_found")
        if actor.member_of(team_id):
            raise Conflict("already_member")
        leads = self.repo.team_subjects(team_id, ("tech_lead",))
        with self.uow.begin() as tx:
            request_id = self.repo.add_join_request(tx, team_id, actor.subject, message)
            self.audit.record(
                tx, actor.subject, "join_requested", {"team_id": team_id, "request_id": request_id}
            )
            self.outbox.publish(
                tx, notification(leads, f"{actor.name} pediu para entrar em {team['name']}", message[:500])
            )
        created = self.repo.join_request(request_id)
        return {**created, "created_at": iso(created["created_at"]), "decided_at": None}

    def join_requests(self, actor: Actor) -> list[dict]:
        leading = (
            [t["id"] for t in self.repo.teams()]
            if actor.admin
            else [t for t, r in actor.roles.items() if r == "tech_lead"]
        )
        directory = self.directory()
        return [
            {
                **r,
                "person": directory.view(r["subject"]),
                "created_at": iso(r["created_at"]),
                "decided_at": iso(r["decided_at"]),
                "can_decide": r["status"] == "pending" and r["team_id"] in leading,
            }
            for r in self.repo.join_requests_for(actor.subject, leading)
        ]

    def decide_join(self, actor: Actor, request_id: int, status: str, role: str) -> dict:
        found = self.repo.join_request(request_id)
        if found is None or not (
            policy.can(actor, "join.decide", found) or found["subject"] == actor.subject
        ):
            raise NotFound("join_request_not_found")
        policy.require(actor, "join.decide", found)
        person = self.repo.person(found["subject"]) or {}
        with self.uow.begin() as tx:
            request = self.repo.decide_join_request(tx, request_id, actor.subject, status)
            if request is None:
                raise Conflict("join_request_not_pending")
            if status == "approved" and not self.repo.has_member(tx, request["team_id"], request["subject"]):
                self.repo.put_member(
                    tx,
                    request["team_id"],
                    request["subject"],
                    person.get("display_name", request["subject"]),
                    role,
                )
            self.audit.record(
                tx, actor.subject, "join_" + status, {"request_id": request_id, "team_id": request["team_id"]}
            )
            title = "Pedido de entrada " + ("aprovado" if status == "approved" else "recusado")
            self.outbox.publish(tx, notification([found["subject"]], title, ""))
        return {"id": request_id, "status": status}

    # GitHub teams (called by the integrations context's sync) ----------------------------

    def apply_github_teams(self, installation_id: int, org: str, items: list[dict]) -> dict:
        """Makes the org's platform teams match a GitHub snapshot; idempotent."""
        changes = {"teams": 0, "members_added": 0, "members_removed": 0, "roles": 0}
        ids = {}
        with self.uow.begin() as tx:
            linked = self.repo.linked_people(tx)
            for item in items:
                values = {
                    "name": item["name"][:200],
                    "description": (item.get("description") or "")[:4000],
                    "source": "github",
                    "github_id": item["id"],
                    "installation_id": installation_id,
                    "archived": False,
                }
                team = self.repo.github_team(tx, org, item["slug"])
                if team is None:
                    team_id = self.repo.insert_github_team(tx, org, item["slug"], values)
                    changes["teams"] += 1
                else:
                    team_id = team["id"]
                    self.repo.update_team(tx, team_id, values)
                ids[item["slug"]] = team_id
                plan = plan_members(self.repo.team_members(tx, team_id), item["members"], linked)
                self.repo.apply_members(tx, team_id, plan)
                changes["members_added"] += len(plan.inserts)
                changes["members_removed"] += len(plan.deletes)
                changes["roles"] += plan.roles_changed
            archived, removed = self.repo.archive_missing(tx, installation_id, list(ids.values()))
            changes["members_removed"] += removed
        return {"ids": ids, "archived": archived, "changes": changes}

    def unnamed_guests(self) -> list[tuple[int, str]]:
        return self.repo.unnamed_guests()

    def name_guest(self, github_id: int, name: str):
        with self.uow.begin() as tx:
            self.repo.name_guest(tx, github_id, name)

    def link_github(self, subject: str, github_id: int, login: str):
        with self.uow.begin() as tx:
            if self.repo.github_owner(tx, github_id) not in (None, subject):
                raise Conflict("github_account_linked")
            self.repo.link_github(tx, subject, github_id, login)
            self.repo.set_onboarding(
                tx, subject, onboarding(self.repo.onboarding_of(tx, subject), github=True)
            )
            self.audit.record(tx, subject, "github_linked", {"login": login})

    def unlink_github(self, subject: str) -> int | None:
        with self.uow.begin() as tx:
            github_id = self.repo.unlink_github(tx, subject)
            if github_id is not None:
                self.audit.record(tx, subject, "github_unlinked", {})
        return github_id

    # Inbox -------------------------------------------------------------------------------

    def on_notification(self, event):
        """Handler of `notification.requested`: the rows and the processed mark commit together."""
        with self.uow.begin() as tx:
            self.outbox.done(tx, event)
            self.deliver(tx, event.id, event.data)

    def deliver(self, tx, event_id: int, data: dict):
        """Handler of `notification.requested`; the event id makes a replay a no-op."""
        rows = [
            {
                "subject": subject,
                "card_id": data.get("card_id"),
                "card_key": data.get("card_key"),
                "title": data["title"],
                "body": data["body"],
                "actor": data.get("actor"),
                "read": False,
                "created_at": time.time(),
            }
            for subject in data["subjects"]
        ]
        self.repo.notify(tx, rows, event_id)

    def notifications(self, actor: Actor, state: str = "all") -> dict:
        if state not in ("all", "unread", "archived"):
            raise Invalid("invalid_state")
        directory = self.directory()
        return {
            "data": [
                {
                    "id": n["id"],
                    "title": n["title"],
                    "body": n["body"],
                    "read": n["read"],
                    "archived_at": iso(n["archived_at"]),
                    "card_key": n["card_key"],
                    "actor": n["actor"],
                    "actor_person": directory.view(n["actor"]),
                    "created_at": iso(n["created_at"]),
                }
                for n in self.repo.notifications(actor.subject, state=state)
            ],
            "unread": self.repo.unread(actor.subject),
        }

    def unread(self, actor: Actor) -> int:
        return self.repo.unread(actor.subject)

    def archive(self, actor: Actor, notification_id: int, archived: bool) -> dict:
        """Someone else's notification answers like a missing one."""
        with self.uow.begin() as tx:
            if not self.repo.archive(tx, actor.subject, notification_id, archived):
                raise NotFound("notification_not_found")
        return {"id": notification_id, "archived": archived}

    def mark_read(self, actor: Actor, notification_id=None) -> int:
        with self.uow.begin() as tx:
            changed = self.repo.mark_read(tx, actor.subject, notification_id)
            if changed:
                self.audit.record(
                    tx, actor.subject, "notifications_read", {"count": changed, "id": notification_id}
                )
        if not changed and notification_id is not None:
            if notification_id not in {n["id"] for n in self.repo.notifications(actor.subject, 500)}:
                raise NotFound("notification_not_found")
        return changed

    # Organization chart ------------------------------------------------------------------

    def org_chart(self, actor: Actor) -> dict:
        directory = self.directory()
        visible, detailed = visible_teams(actor, self.repo.teams())
        people = self.repo.members([t["id"] for t in visible])
        agents = self.agents.for_teams(list(detailed))

        def person(member) -> dict:
            view = directory.member(member)
            linked = member["subject"] in directory.people
            return {
                "subject": member["subject"],
                "display_name": view["display_name"] if linked else member["display_name"],
                "github_login": member["github_login"] or view["github_login"],
                "avatar_url": view["avatar_url"],
                "role": member["role"],
                "status": member_status(member["subject"]),
                **directory.reach(member["subject"]),
            }

        def node(team) -> dict:
            members = [m for m in people if m["team_id"] == team["id"]]
            open_view = team["id"] in detailed
            return {
                "id": team["id"],
                "name": team["name"],
                "slug": team["github_slug"],
                "description": team["description"],
                "source": team["source"],
                "member_count": len(members),
                "my_role": actor.role(team["id"]),
                "details_visible": open_view,
                "people": ordered([person(m) for m in members]) if open_view else [],
                "agents": [
                    {k: v for k, v in a.items() if k != "team_id"}
                    for a in agents
                    if a["team_id"] == team["id"]
                ]
                if open_view
                else [],
            }

        nodes = []
        for installation in self.installations.list():
            owned = [
                t for t in visible if t["source"] == "github" and t["installation_id"] == installation["id"]
            ]
            if owned:
                nodes.append(
                    {
                        "type": "github",
                        "installation_id": installation["id"],
                        "org": installation["account"],
                        "status": installation["status"],
                        "synced_at": iso(installation["synced_at"]),
                        "teams": [node(t) for t in owned],
                    }
                )
        manual = [t for t in visible if t["source"] != "github"]
        if manual:
            nodes.append(
                {"type": "manual", "org": None, "name": "Times manuais", "teams": [node(t) for t in manual]}
            )
        return {"orgs": nodes}
