"""Backlog and sprints of a team, and the reports computed from the history (periods, changes and
sprint memberships), never from the current state."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, date, datetime, timedelta

from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.roles import REVIEWERS
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.domain import fields as custom
from kubbiai.platform.work.domain import planning, reports
from kubbiai.platform.work.domain.workflows import status_of

OFFSET = -180  # report days end at midnight in Brasília


def manages(actor: Actor, team_id: int) -> bool:
    return actor.admin or actor.role(team_id) in REVIEWERS


def require_manager(teams, actor: Actor, team_id):
    """Sprints, intake, rules, SLA and templates are run by the team's tech lead or PO (or admin)."""
    if team_id is None or teams.team(team_id) is None:
        raise NotFound("team_not_found")
    if not manages(actor, team_id):
        raise Forbidden()


class Planning:
    def __init__(self, uow: UnitOfWork, items: ItemService, repo, audit: Audit):
        self.uow, self.items, self.repo, self.audit = uow, items, repo, audit

    # Access ------------------------------------------------------------------------------

    def _team(self, actor: Actor, team_id, *, manage=False):
        if team_id is None or self.items.teams.team(team_id) is None:
            raise NotFound("team_not_found")
        if not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        if manage and not manages(actor, team_id):
            raise Forbidden()

    def _sprint(self, actor: Actor, sprint_id: int, *, manage=False) -> dict:
        sprint = self.repo.sprint(sprint_id)
        if sprint is None or not (actor.admin or actor.member_of(sprint["team_id"])):
            raise NotFound("sprint_not_found")
        if manage and not manages(actor, sprint["team_id"]):
            raise Forbidden()
        return sprint

    def sprint_view(self, sprint: dict, members: list[dict] | None = None) -> dict:
        view = {
            **{
                k: sprint[k]
                for k in ("id", "team_id", "name", "goal", "state", "start_date", "end_date", "capacity")
            },
            **{k: sprint[k] for k in ("committed", "snapshot", "version")},
            "started_at": iso(sprint["started_at"]),
            "completed_at": iso(sprint["completed_at"]),
        }
        if members is not None:
            view["points"] = planning.points(members)
        return view

    # Items joining sprints (called by ItemService.patch) ---------------------------------

    def sprint_for(self, item: dict, sprint_id) -> dict | None:
        if sprint_id is None:
            return None
        sprint = self.repo.sprint(sprint_id)
        if sprint is None or sprint["team_id"] != item["team_id"]:
            raise Invalid("sprint_other_team")
        if sprint["state"] == "closed":
            raise Conflict("sprint_closed")
        return sprint

    def move_to_sprint(self, tx, item: dict, previous, sprint: dict | None, actor: str, source: str):
        if previous is not None:
            self.repo.close_membership(tx, item["id"], previous, "removed")
        if sprint is not None:
            self.repo.add_membership(tx, item["id"], sprint["id"])
        change = {"field": "sprint_id", "old": previous, "new": sprint["id"] if sprint else None}
        self.items.repo.add_changes(tx, item["id"], actor, source, uuid.uuid4().hex, [change])

    # Sprints -----------------------------------------------------------------------------

    def sprints(self, actor: Actor, team_id: int, state=None) -> dict:
        self._team(actor, team_id)
        return {"data": [self.sprint_view(s) for s in self.repo.sprints(team_id, state)]}

    def create(self, actor: Actor, body: dict) -> dict:
        self._team(actor, body.get("team_id"), manage=True)
        values = planning.validate_sprint(body)
        with self.uow.begin() as tx:
            sprint_id = self.repo.insert_sprint(
                tx, {**values, "team_id": body["team_id"], "created_by": actor.subject}
            )
            self.audit.record(tx, actor.subject, "sprint_created", {"sprint_id": sprint_id})
        return self.sprint_view(self.repo.sprint(sprint_id))

    def patch(self, actor: Actor, sprint_id: int, version: int | None, body: dict) -> dict:
        sprint = self._sprint(actor, sprint_id, manage=True)
        if version is not None and version != sprint["version"]:
            raise VersionConflict()
        if sprint["state"] == "closed":
            raise Conflict("sprint_closed")
        values = planning.validate_sprint(body, sprint)
        with self.uow.begin() as tx:
            self.repo.update_sprint(tx, sprint_id, sprint["version"], values)
        return self.sprint_view(self.repo.sprint(sprint_id))

    def start(self, actor: Actor, sprint_id: int) -> dict:
        sprint = self._sprint(actor, sprint_id, manage=True)
        if sprint["state"] != "planning":
            raise Conflict("sprint_not_planning")
        with self.uow.begin() as tx:
            if self.repo.active_sprint(tx, sprint["team_id"]) is not None:
                raise Conflict("sprint_already_active")
            committed = planning.points(self.repo.sprint_items(sprint_id, tx))
            today = datetime.now(UTC).date().isoformat()
            values = {"state": "active", "started_at": time.time(), "committed": committed}
            if not sprint["start_date"]:
                values["start_date"] = today
            self.repo.update_sprint(tx, sprint_id, sprint["version"], values)
            self.audit.record(
                tx, actor.subject, "sprint_started", {"sprint_id": sprint_id, "committed": committed}
            )
        return self.sprint_view(self.repo.sprint(sprint_id))

    def complete(self, actor: Actor, sprint_id: int, body: dict) -> dict:
        """Unfinished items move to another sprint or the backlog, each with its justification; the
        snapshot is taken before they move."""
        sprint = self._sprint(actor, sprint_id, manage=True)
        if sprint["state"] != "active":
            raise Conflict("sprint_not_active")
        target = None
        if body.get("unfinished") == "sprint":
            target = self.repo.sprint(body.get("target_sprint_id"))
            if target is None or target["team_id"] != sprint["team_id"] or target["state"] != "planning":
                raise Invalid("invalid_target_sprint")
        elif body.get("unfinished", "backlog") != "backlog":
            raise Invalid("invalid_unfinished")
        members = self.repo.sprint_items(sprint_id)
        flow = self.items.workflow_for(sprint["team_id"])

        def closed(item):
            status = status_of(flow, item["status"]) or {}
            return status.get("category") in ("done", "cancelled")

        finished = [m for m in members if closed(m)]
        unfinished = [m for m in members if not closed(m)]
        reasons = planning.carry_over([m["key"] for m in unfinished], body.get("justifications") or {})
        history = self.repo.memberships(sprint_id)
        snapshot = {
            "committed": sprint["committed"] or 0.0,
            "completed": planning.points(finished),
            "completed_items": len(finished),
            "carried": planning.points(unfinished),
            "carried_items": len(unfinished),
            "added": sum(1 for m in history if m["added_at"] > (sprint["started_at"] or 0)),
            "removed": sum(1 for m in history if m["outcome"] == "removed"),
        }
        defs = self.items.definitions_for(sprint["team_id"], None)
        justification = defs.get(planning.JUSTIFICATION_FIELD)
        with self.uow.begin() as tx:
            self.repo.update_sprint(
                tx,
                sprint_id,
                sprint["version"],
                {"state": "closed", "completed_at": time.time(), "snapshot": snapshot},
            )
            for item in finished:
                self.repo.close_membership(tx, item["id"], sprint_id, "done")
            for item in unfinished:
                current = self.items.repo.item(item["id"], tx)
                text = reasons[item["key"]]
                update = {"sprint_id": target["id"] if target else None}
                if justification is not None and custom.applies(justification, current["type_key"]):
                    update["fields"] = {**(current.get("fields") or {}), planning.JUSTIFICATION_FIELD: text}
                before = {"fields": current.get("fields") or {}}
                self.items.repo.update_item(tx, current, update)
                self.repo.close_membership(
                    tx, item["id"], sprint_id, "carried", target["id"] if target else None, text
                )
                if target is not None:
                    self.repo.add_membership(tx, item["id"], target["id"])
                changes = [
                    {"field": "sprint_id", "old": sprint_id, "new": target["id"] if target else None},
                    {"field": "carry_over", "old": None, "new": text},
                ]
                if "fields" in update:
                    changes += [
                        c
                        for c in [
                            {
                                "field": "fields." + planning.JUSTIFICATION_FIELD,
                                "old": before["fields"].get(planning.JUSTIFICATION_FIELD),
                                "new": text,
                            }
                        ]
                    ]
                self.items.repo.add_changes(
                    tx, item["id"], actor.subject, "sprint", uuid.uuid4().hex, changes
                )
            self.audit.record(tx, actor.subject, "sprint_completed", {"sprint_id": sprint_id, **snapshot})
        return self.sprint_view(self.repo.sprint(sprint_id))

    def backlog(self, actor: Actor, team_id: int) -> dict:
        self._team(actor, team_id)
        open_sprints = [s for s in self.repo.sprints(team_id) if s["state"] != "closed"]
        result = []
        for sprint in open_sprints:
            found = self.items.search(
                actor, {"field": "sprint_id", "operator": "eq", "value": sprint["id"]}, all_items=True
            )
            result.append({**self.sprint_view(sprint, found["data"]), "items": found["data"]})
        rest = self.items.search(
            actor,
            {
                "op": "and",
                "rules": [
                    {"field": "team_id", "operator": "eq", "value": team_id},
                    {"field": "sprint_id", "operator": "is_empty"},
                    {"field": "status_category", "operator": "nin", "value": ["done", "cancelled"]},
                ],
            },
            all_items=True,
        )
        return {
            "sprints": result,
            "backlog": {"items": rest["data"], "points": planning.points(rest["data"])},
        }

    # Reports -----------------------------------------------------------------------------

    def _category(self):
        flows: dict = {}

        def category(item, status):
            team = item["team_id"]
            if team not in flows:
                flows[team] = self.items.workflow_for(team)
            return (status_of(flows[team], status) or {}).get("category")

        return category

    @staticmethod
    def _range(since: str | None, until: str | None, default_days: int = 30) -> tuple[date, date]:
        today = reports.local_day(time.time(), OFFSET)
        try:
            last = date.fromisoformat(until) if until else today
            first = date.fromisoformat(since) if since else last - timedelta(days=default_days - 1)
        except ValueError:
            raise Invalid("invalid_date") from None
        if first > last or (last - first).days > 731:
            raise Invalid("invalid_range")
        return first, last

    def burndown(self, actor: Actor, sprint_id: int) -> dict:
        sprint = self._sprint(actor, sprint_id)
        if sprint["state"] == "planning":
            raise Conflict("sprint_not_started")
        start = reports.local_day(sprint["started_at"], OFFSET)
        planned = date.fromisoformat(sprint["end_date"]) if sprint["end_date"] else start
        end_at = sprint["completed_at"] or time.time()
        last = max(planned, start) if sprint["state"] == "active" else reports.local_day(end_at, OFFSET)
        days = reports.day_ends(start, last, OFFSET)
        spans: dict[int, list] = {}
        for m in self.repo.memberships(sprint_id):
            spans.setdefault(m["card_id"], []).append((m["added_at"], m["removed_at"]))
        ids = list(spans)
        rows = self.items.repo.items(ids)
        category = self._category()
        result = reports.burndown(
            days,
            rows,
            spans,
            self.repo.field_changes(ids, "estimate"),
            self.repo.periods(ids, "status"),
            lambda item, status: category(item, status) == "done",
            end_at,
        )
        return {"sprint": self.sprint_view(sprint), **result}

    def velocity(self, actor: Actor, team_id: int, count: int = 6) -> dict:
        self._team(actor, team_id)
        closed = [s for s in self.repo.sprints(team_id, "closed")][-max(1, min(count, 24)) :]
        return {
            "sprints": [{"id": s["id"], "name": s["name"]} for s in closed],
            "committed": [(s["snapshot"] or {}).get("committed", 0) for s in closed],
            "completed": [(s["snapshot"] or {}).get("completed", 0) for s in closed],
        }

    def cycle_time(self, actor: Actor, team_id: int, since=None, until=None) -> dict:
        self._team(actor, team_id)
        first, last = self._range(since, until, 90)
        begin = reports.day_ends(first, first, OFFSET)[0][1] - reports.DAY
        end = reports.day_ends(last, last, OFFSET)[0][1]
        rows = self.repo.team_cards(team_id)
        periods = self.repo.periods([r["id"] for r in rows], "status")
        result = reports.cycle_time(rows, periods, self._category(), begin, end)
        for item in result["items"]:
            item["resolved_at"] = iso(item["resolved_at"])
        return result

    def cfd(self, actor: Actor, team_id: int, since=None, until=None) -> dict:
        self._team(actor, team_id)
        first, last = self._range(since, until)
        rows = self.repo.team_cards(team_id)
        periods = self.repo.periods([r["id"] for r in rows], "status")
        flow = self.items.workflow_for(team_id)
        return reports.cfd(reports.day_ends(first, last, OFFSET), periods, flow["statuses"], time.time())

    def throughput(self, actor: Actor, team_id: int, since=None, until=None, bucket="week") -> dict:
        self._team(actor, team_id)
        if bucket not in ("week", "day"):
            raise Invalid("invalid_bucket")
        first, last = self._range(since, until, 84)
        rows = {r["id"]: r for r in self.repo.team_cards(team_id)}
        category = self._category()
        entries = []
        for card_id, periods in self.repo.periods(list(rows), "status").items():
            previous = None
            for value, start, _end in periods:
                current = category(rows[card_id], value)
                if current == "done" and previous != "done":
                    entries.append((start, rows[card_id]["type_key"]))
                previous = current
        return reports.throughput(entries, first, last, bucket, OFFSET)
