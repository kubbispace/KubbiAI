"""Templates (an item and its children) and recurring items created by the periodic routine
(Recorrente, Reminder). One run per schedule even with several replicas: the schedule moves
forward with a compare-and-set before the items are created."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

from kubbiai.platform.shared.application.ports import UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import DomainError, Forbidden, NotFound
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.application.planning import manages
from kubbiai.platform.work.domain import planning

log = logging.getLogger("kubbiai.platform")


class Templates:
    def __init__(self, uow: UnitOfWork, items: ItemService, repo):
        self.uow, self.items, self.repo = uow, items, repo

    def template_view(self, row: dict) -> dict:
        return {
            "id": row["id"],
            "team_id": row["team_id"],
            "name": row["name"],
            **row["body"],
            "version": row["version"],
        }

    def _team(self, actor: Actor, team_id, *, manage=False):
        if (
            team_id is None
            or self.items.teams.team(team_id) is None
            or not (actor.admin or actor.member_of(team_id))
        ):
            raise NotFound("team_not_found")
        if manage and not manages(actor, team_id):
            raise Forbidden()

    def templates(self, actor: Actor, team_id: int) -> dict:
        self._team(actor, team_id)
        return {"data": [self.template_view(t) for t in self.repo.templates(team_id)]}

    def create(self, actor: Actor, body: dict) -> dict:
        self._team(actor, body.get("team_id"), manage=True)
        values = planning.validate_template(body, self.items.types())
        name = values.pop("name")
        with self.uow.begin() as tx:
            template_id = self.repo.insert_template(
                tx, {"team_id": body["team_id"], "name": name, "body": values, "created_by": actor.subject}
            )
        return self.template_view(self.repo.template(template_id))

    def _template(self, actor: Actor, template_id: int) -> dict:
        found = self.repo.template(template_id)
        if found is None:
            raise NotFound("template_not_found")
        self._team(actor, found["team_id"])
        return found

    def patch(self, actor: Actor, template_id: int, version: int | None, body: dict) -> dict:
        found = self._template(actor, template_id)
        self._team(actor, found["team_id"], manage=True)
        if version is not None and version != found["version"]:
            raise VersionConflict()
        values = planning.validate_template(
            {"name": found["name"], **found["body"], **body}, self.items.types()
        )
        name = values.pop("name")
        with self.uow.begin() as tx:
            self.repo.update_template(tx, template_id, found["version"], {"name": name, "body": values})
        return self.template_view(self.repo.template(template_id))

    def instantiate(
        self, actor: Actor, template_id: int, parent_key: str | None = None, *, suffix: str = ""
    ) -> dict:
        found = self._template(actor, template_id)
        body = found["body"]
        values = {
            "type": body["type"],
            "title": (body["title"] + suffix)[:200],
            "description_md": body["description_md"],
            "team_id": found["team_id"],
            "labels": body["labels"],
            "fields": body["fields"],
        }
        if body.get("priority"):
            values["priority"] = body["priority"]
        if body.get("due_in_days") is not None:
            values["due_date"] = (datetime.now(UTC).date() + timedelta(days=body["due_in_days"])).isoformat()
        if parent_key:
            values["parent_key"] = parent_key
        item = self.items.create(actor, values, source="template")
        for child in body["children"]:
            self.items.create(
                actor,
                {**child, "team_id": found["team_id"], "parent_key": item["key"]},
                source="template",
            )
        return self.items.repo.item(item["id"])

    # Recurrences -------------------------------------------------------------------------

    def recurrence_view(self, row: dict) -> dict:
        return {
            **{k: row[k] for k in ("id", "team_id", "template_id", "schedule", "enabled", "created_by")},
            "next_run_at": iso(row["next_run_at"]),
            "last_run_at": iso(row["last_run_at"]),
        }

    def recurrences(self, actor: Actor, team_id: int) -> dict:
        self._team(actor, team_id)
        return {"data": [self.recurrence_view(r) for r in self.repo.recurrences(team_id)]}

    def create_recurrence(self, actor: Actor, body: dict) -> dict:
        found = self._template(actor, body.get("template_id"))
        self._team(actor, found["team_id"], manage=True)
        schedule = planning.validate_schedule(body.get("schedule") or {})
        with self.uow.begin() as tx:
            recurrence_id = self.repo.insert_recurrence(
                tx,
                {
                    "team_id": found["team_id"],
                    "template_id": found["id"],
                    "schedule": schedule,
                    "next_run_at": planning.next_run(schedule, time.time()),
                    "enabled": bool(body.get("enabled", True)),
                    "created_by": actor.subject,
                },
            )
        return self.recurrence_view(self.repo.recurrence(recurrence_id))

    def patch_recurrence(self, actor: Actor, recurrence_id: int, body: dict) -> dict:
        found = self.repo.recurrence(recurrence_id)
        if found is None:
            raise NotFound("recurrence_not_found")
        self._team(actor, found["team_id"], manage=True)
        values = {}
        if "schedule" in body:
            values["schedule"] = planning.validate_schedule(body["schedule"])
            values["next_run_at"] = planning.next_run(values["schedule"], time.time())
        if "enabled" in body:
            values["enabled"] = bool(body["enabled"])
        with self.uow.begin() as tx:
            self.repo.update_recurrence(tx, recurrence_id, **values)
        return self.recurrence_view(self.repo.recurrence(recurrence_id))

    def run_due(self, now: float | None = None) -> int:
        """Creates the items of every recurrence that is due (the periodic sweep calls this)."""
        now = now or time.time()
        created = 0
        for recurrence in self.repo.due_recurrences(now):
            following = planning.next_run(recurrence["schedule"], now)
            with self.uow.begin() as tx:
                if not self.repo.claim_recurrence(
                    tx, recurrence["id"], recurrence["next_run_at"], following, now
                ):
                    continue
            day = (
                datetime.fromtimestamp(recurrence["next_run_at"], UTC)
                + timedelta(minutes=recurrence["schedule"]["utc_offset_minutes"])
            ).date()
            try:
                owner = self.items.teams.actor(recurrence["created_by"])
                self.instantiate(owner, recurrence["template_id"], suffix=f" — {day.strftime('%d/%m/%Y')}")
                created += 1
            except DomainError as error:
                log.warning("platform_recurrence_failed id=%s reason=%s", recurrence["id"], error.code)
        return created
