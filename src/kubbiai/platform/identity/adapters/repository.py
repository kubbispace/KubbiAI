"""SQL for people, teams, memberships, join requests and the inbox."""

from __future__ import annotations

import time
from collections.abc import Iterable

from sqlalchemy import delete, func, insert, select, update

from kubbiai.platform.identity.adapters.tables import (
    join_requests,
    members,
    notifications,
    org_settings,
    people,
    teams,
)
from kubbiai.platform.identity.domain.people import guest, onboarding
from kubbiai.platform.shared.adapters.db import Database, insert_new, row, upsert
from kubbiai.platform.shared.domain.errors import Conflict


class SqlIdentityRepository:
    def __init__(self, db: Database):
        self.db = db

    # People ------------------------------------------------------------------------------

    def person(self, subject: str) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(people).where(people.c.subject == subject)).mappings().first())

    def people(self) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(
                        people.c.subject,
                        people.c.display_name,
                        people.c.github_id,
                        people.c.github_login,
                        people.c.email,
                        people.c.slack_user_id,
                        people.c.chat_email,
                    )
                ).mappings()
            ]

    def add_person(self, tx, subject: str, *, display_name, email, tenant, iam_role) -> bool:
        """First access: parallel requests (or replicas) may all try; one creates, none fails."""
        now = time.time()
        values = {
            "subject": subject,
            "display_name": display_name[:200],
            "email": email,
            "tenant": tenant,
            "iam_role": iam_role,
            "onboarding": onboarding(None),
            "onboarding_completed": False,
            "created_at": now,
            "updated_at": now,
        }
        return insert_new(tx, people, values, ["subject"])

    def set_iam(self, tx, subject: str, tenant, iam_role):
        tx.execute(
            update(people)
            .where(people.c.subject == subject)
            .values(tenant=tenant, iam_role=iam_role, updated_at=time.time())
        )

    def onboarding_of(self, tx, subject: str) -> dict:
        return tx.execute(select(people.c.onboarding).where(people.c.subject == subject)).scalar_one()

    def set_onboarding(self, tx, subject: str, state: dict, *, completed: bool | None = None):
        values = {"onboarding": state, "updated_at": time.time()}
        if completed is not None:
            values["onboarding_completed"] = completed
        tx.execute(update(people).where(people.c.subject == subject).values(**values))

    def set_profile(self, tx, subject: str, display_name: str, email: str | None):
        tx.execute(
            update(people).where(people.c.subject == subject).values(display_name=display_name, email=email)
        )
        tx.execute(update(members).where(members.c.subject == subject).values(display_name=display_name))

    def set_contact(self, tx, subject: str, values: dict):
        """Only the given fields (`slack_user_id`, `chat_email`)."""
        if values:
            tx.execute(
                update(people).where(people.c.subject == subject).values(**values, updated_at=time.time())
            )

    def org_setting(self, key: str) -> dict | None:
        with self.db.read() as c:
            return c.execute(select(org_settings.c.value).where(org_settings.c.key == key)).scalar()

    def set_org_setting(self, tx, key: str, value: dict, subject: str):
        upsert(
            tx,
            org_settings,
            {"key": key, "value": value, "updated_by": subject, "updated_at": time.time()},
            ["key"],
        )

    def github_owner(self, tx, github_id: int) -> str | None:
        return tx.execute(select(people.c.subject).where(people.c.github_id == github_id)).scalar()

    def link_github(self, tx, subject: str, github_id: int, login: str):
        """Turns the account's guest memberships into the person's own."""
        person = tx.execute(select(people).where(people.c.subject == subject)).mappings().one()
        tx.execute(
            update(people)
            .where(people.c.subject == subject)
            .values(github_id=github_id, github_login=login, updated_at=time.time())
        )
        mine = set(tx.execute(select(members.c.team_id).where(members.c.subject == subject)).scalars())
        for item in tx.execute(select(members).where(members.c.subject == guest(github_id))).mappings().all():
            where = (members.c.team_id == item["team_id"], members.c.subject == item["subject"])
            if item["team_id"] in mine:
                tx.execute(delete(members).where(*where))
            else:
                tx.execute(
                    update(members).where(*where).values(subject=subject, display_name=person["display_name"])
                )

    def unlink_github(self, tx, subject: str) -> int | None:
        person = tx.execute(select(people).where(people.c.subject == subject)).mappings().first()
        if person is None or person["github_id"] is None:
            return None
        for item in tx.execute(
            select(members).where(members.c.subject == subject, members.c.source == "github")
        ).mappings():
            tx.execute(
                update(members)
                .where(members.c.team_id == item["team_id"], members.c.subject == subject)
                .values(subject=guest(person["github_id"]), display_name=item["github_login"] or subject)
            )
        tx.execute(
            update(people)
            .where(people.c.subject == subject)
            .values(github_id=None, github_login=None, updated_at=time.time())
        )
        return person["github_id"]

    def linked_people(self, tx) -> dict[int, tuple[str, str]]:
        return {
            r.github_id: (r.subject, r.display_name)
            for r in tx.execute(
                select(people.c.github_id, people.c.subject, people.c.display_name).where(
                    people.c.github_id.is_not(None)
                )
            )
        }

    # Teams and members -------------------------------------------------------------------

    def teams(self, team_ids=None, *, archived=False) -> list[dict]:
        query = select(teams).order_by(teams.c.github_org, teams.c.name)
        if team_ids is not None:
            query = query.where(teams.c.id.in_(list(team_ids)))
        if not archived:
            query = query.where(teams.c.archived.is_(False))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def team(self, team_id) -> dict | None:
        with self.db.read() as c:
            return row(c.execute(select(teams).where(teams.c.id == team_id)).mappings().first())

    def add_team(self, tx, values: dict) -> int:
        return tx.execute(
            insert(teams).values(**values, source="manual", archived=False, created_at=time.time())
        ).inserted_primary_key[0]

    def members(self, team_ids: Iterable[int] | None = None) -> list[dict]:
        query = select(members).order_by(members.c.team_id, members.c.display_name)
        if team_ids is not None:
            query = query.where(members.c.team_id.in_(list(team_ids)))
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def member(self, team_id: int, subject: str) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(members).where(members.c.team_id == team_id, members.c.subject == subject))
                .mappings()
                .first()
            )

    def memberships(self, subject: str) -> list[dict]:
        query = (
            select(
                members.c.team_id,
                members.c.role,
                members.c.display_name,
                members.c.source,
                teams.c.name.label("team"),
                teams.c.source.label("team_source"),
                teams.c.github_org,
                teams.c.github_slug,
            )
            .join(teams, teams.c.id == members.c.team_id)
            .where(members.c.subject == subject, teams.c.archived.is_(False))
            .order_by(teams.c.github_org, teams.c.name)
        )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def put_member(self, tx, team_id: int, subject: str, display_name: str, role: str):
        tx.execute(delete(members).where(members.c.team_id == team_id, members.c.subject == subject))
        tx.execute(
            insert(members).values(
                team_id=team_id,
                subject=subject,
                display_name=display_name,
                role=role,
                source="manual",
                role_locked=True,
            )
        )

    def set_role(self, tx, team_id: int, subject: str, role: str) -> bool:
        return bool(
            tx.execute(
                update(members)
                .where(members.c.team_id == team_id, members.c.subject == subject)
                .values(role=role, role_locked=True)
            ).rowcount
        )

    def remove_member(self, tx, team_id: int, subject: str) -> bool:
        return bool(
            tx.execute(
                delete(members).where(members.c.team_id == team_id, members.c.subject == subject)
            ).rowcount
        )

    def team_subjects(self, team_id, roles: Iterable[str]) -> list[str]:
        with self.db.read() as c:
            return list(
                c.execute(
                    select(members.c.subject).where(
                        members.c.team_id == team_id, members.c.role.in_(list(roles))
                    )
                ).scalars()
            )

    # GitHub teams ------------------------------------------------------------------------

    def github_team(self, tx, org: str, slug: str) -> dict | None:
        return row(
            tx.execute(select(teams).where(teams.c.github_org == org, teams.c.github_slug == slug))
            .mappings()
            .first()
        )

    def insert_github_team(self, tx, org: str, slug: str, values: dict) -> int:
        """The team of a GitHub org/slug; a concurrent sync that created it first wins."""
        row_values = {"github_org": org, "github_slug": slug, "created_at": time.time(), **values}
        insert_new(tx, teams, row_values, ["github_org", "github_slug"])
        return tx.execute(
            select(teams.c.id).where(teams.c.github_org == org, teams.c.github_slug == slug)
        ).scalar_one()

    def update_team(self, tx, team_id: int, values: dict):
        tx.execute(update(teams).where(teams.c.id == team_id).values(**values))

    def team_members(self, tx, team_id: int) -> dict[str, dict]:
        return {
            r["subject"]: dict(r)
            for r in tx.execute(select(members).where(members.c.team_id == team_id)).mappings()
        }

    def apply_members(self, tx, team_id: int, plan):
        for item in plan.inserts:
            insert_new(tx, members, {"team_id": team_id, **item}, ["team_id", "subject"])
        for subject, values in plan.updates:
            tx.execute(
                update(members)
                .where(members.c.team_id == team_id, members.c.subject == subject)
                .values(**values)
            )
        for subject in plan.deletes:
            tx.execute(delete(members).where(members.c.team_id == team_id, members.c.subject == subject))

    def archive_missing(self, tx, installation_id: int, kept: list[int]) -> tuple[list[int], int]:
        vanished = list(
            tx.execute(
                select(teams.c.id).where(
                    teams.c.installation_id == installation_id,
                    teams.c.source == "github",
                    teams.c.id.not_in(kept or [0]),
                )
            ).scalars()
        )
        removed = 0
        if vanished:
            removed = tx.execute(
                delete(members).where(members.c.team_id.in_(vanished), members.c.source == "github")
            ).rowcount
            tx.execute(update(teams).where(teams.c.id.in_(vanished)).values(archived=True))
        return vanished, removed

    def unnamed_guests(self, limit=100) -> list[tuple[int, str]]:
        with self.db.read() as c:
            return [
                (r.github_id, r.github_login)
                for r in c.execute(
                    select(members.c.github_id, members.c.github_login)
                    .where(
                        members.c.subject.like("github:%"), members.c.display_name == members.c.github_login
                    )
                    .distinct()
                    .limit(limit)
                )
            ]

    def name_guest(self, tx, github_id: int, name: str):
        tx.execute(
            update(members)
            .where(members.c.github_id == github_id, members.c.subject.like("github:%"))
            .values(display_name=name[:200])
        )

    def github_identities(self) -> list[dict]:
        with self.db.read() as c:
            return [
                dict(r)
                for r in c.execute(
                    select(members.c.github_id, members.c.github_login, members.c.display_name)
                    .where(members.c.github_id.is_not(None))
                    .distinct()
                ).mappings()
            ]

    # Join requests -----------------------------------------------------------------------

    def add_join_request(self, tx, team_id: int, subject: str, message: str) -> int:
        pending = tx.execute(
            select(join_requests.c.id).where(
                join_requests.c.team_id == team_id,
                join_requests.c.subject == subject,
                join_requests.c.status == "pending",
            )
        ).scalar()
        if pending is not None:
            raise Conflict("join_request_pending")
        return tx.execute(
            insert(join_requests).values(
                team_id=team_id, subject=subject, message=message, status="pending", created_at=time.time()
            )
        ).inserted_primary_key[0]

    def join_request(self, request_id: int) -> dict | None:
        with self.db.read() as c:
            return row(
                c.execute(select(join_requests).where(join_requests.c.id == request_id)).mappings().first()
            )

    def join_requests_for(self, subject: str, team_ids) -> list[dict]:
        from sqlalchemy import and_, or_

        query = (
            select(join_requests, teams.c.name.label("team"))
            .join(teams, teams.c.id == join_requests.c.team_id)
            .where(
                or_(
                    join_requests.c.subject == subject,
                    and_(join_requests.c.team_id.in_(list(team_ids)), join_requests.c.status == "pending"),
                )
            )
            .order_by(join_requests.c.id.desc())
            .limit(200)
        )
        with self.db.read() as c:
            return [dict(r) for r in c.execute(query).mappings()]

    def decide_join_request(self, tx, request_id: int, decider: str, status: str) -> dict | None:
        request = row(
            tx.execute(
                select(join_requests).where(
                    join_requests.c.id == request_id, join_requests.c.status == "pending"
                )
            )
            .mappings()
            .first()
        )
        if request is None:
            return None
        tx.execute(
            update(join_requests)
            .where(join_requests.c.id == request_id, join_requests.c.status == "pending")
            .values(status=status, decided_by=decider, decided_at=time.time())
        )
        return request

    def has_member(self, tx, team_id: int, subject: str) -> bool:
        return (
            tx.execute(
                select(members.c.subject).where(members.c.team_id == team_id, members.c.subject == subject)
            ).scalar()
            is not None
        )

    # Inbox -------------------------------------------------------------------------------

    def notify(self, tx, rows: list[dict], event_id: int | None):
        if (
            event_id is not None
            and tx.execute(
                select(notifications.c.id).where(notifications.c.event_id == event_id).limit(1)
            ).first()
        ):
            return
        if rows:
            tx.execute(insert(notifications), [{**r, "event_id": event_id} for r in rows])

    def notifications(self, subject: str, limit=100, state: str = "all") -> list[dict]:
        """`all` = the inbox (not archived), `unread` = inbox and unread, `archived` = archived only."""
        query = select(notifications).where(notifications.c.subject == subject)
        if state == "archived":
            query = query.where(notifications.c.archived_at.is_not(None))
        else:
            query = query.where(notifications.c.archived_at.is_(None))
        if state == "unread":
            query = query.where(notifications.c.read.is_(False))
        with self.db.read() as c:
            return [
                dict(r) for r in c.execute(query.order_by(notifications.c.id.desc()).limit(limit)).mappings()
            ]

    def unread(self, subject: str) -> int:
        with self.db.read() as c:
            return c.scalar(
                select(func.count())
                .select_from(notifications)
                .where(
                    notifications.c.subject == subject,
                    notifications.c.read.is_(False),
                    notifications.c.archived_at.is_(None),
                )
            )

    def archive(self, tx, subject: str, notification_id: int, archived: bool) -> int:
        """Only the owner's own notification; `read` stays as it was."""
        return tx.execute(
            update(notifications)
            .where(notifications.c.subject == subject, notifications.c.id == notification_id)
            .values(archived_at=time.time() if archived else None)
        ).rowcount

    def mark_read(self, tx, subject: str, notification_id=None) -> int:
        query = update(notifications).where(
            notifications.c.subject == subject, notifications.c.read.is_(False)
        )
        if notification_id is not None:
            query = query.where(notifications.c.id == notification_id)
        return tx.execute(query.values(read=True)).rowcount
