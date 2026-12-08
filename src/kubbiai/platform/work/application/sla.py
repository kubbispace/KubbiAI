"""SLA of Incidente and SIEM: policies per team, clocks per item and metric that follow the item's
events (created, status, comments, priority), and the periodic sweep that warns before the clock
runs out and records the breach (notification + `sla_warning`/`sla_breached` for the rules)."""

from __future__ import annotations

import time

from kubbiai.platform.shared.application.ports import UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Invalid, NotFound
from kubbiai.platform.shared.domain.roles import REVIEWERS
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.application.planning import require_manager
from kubbiai.platform.work.domain import sla as rules
from kubbiai.platform.work.domain.workflows import status_of

TIMER_FIELDS = (
    "goal_minutes",
    "state",
    "started_at",
    "elapsed",
    "running_since",
    "due_at",
    "warned_at",
    "met_at",
    "breached_at",
)


class Sla:
    def __init__(self, uow: UnitOfWork, items: ItemService, repo):
        self.uow, self.items, self.repo = uow, items, repo
        self.refs = None  # SqlItemRefs: the alert that opened an item (ADR 0009)

    # Policies ----------------------------------------------------------------------------

    def policy_view(self, row: dict) -> dict:
        return {
            k: row[k]
            for k in (
                "id",
                "team_id",
                "name",
                "types",
                "goals",
                "pause_statuses",
                "calendar",
                "warn_before_minutes",
                "enabled",
                "version",
            )
        }

    def _manage(self, actor: Actor, team_id):
        require_manager(self.items.teams, actor, team_id)

    def _checked(self, team_id, body: dict) -> dict:
        statuses = [s["key"] for s in self.items.workflow_for(team_id)["statuses"]]
        return rules.validate_policy(body, statuses)

    def policies(self, actor: Actor, team_id: int) -> dict:
        if not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        return {"data": [self.policy_view(p) for p in self.repo.policies(team_id)]}

    def create(self, actor: Actor, body: dict) -> dict:
        self._manage(actor, body.get("team_id"))
        values = self._checked(body["team_id"], body)
        with self.uow.begin() as tx:
            policy_id = self.repo.insert_policy(tx, {**values, "team_id": body["team_id"]})
        return self.policy_view(self.repo.policy(policy_id))

    def patch(self, actor: Actor, policy_id: int, version: int | None, body: dict) -> dict:
        found = self.repo.policy(policy_id)
        if found is None:
            raise NotFound("policy_not_found")
        self._manage(actor, found["team_id"])
        if version is not None and version != found["version"]:
            raise VersionConflict()
        current = {
            k: found[k]
            for k in (
                "name",
                "types",
                "goals",
                "pause_statuses",
                "calendar",
                "warn_before_minutes",
                "enabled",
            )
        }
        values = self._checked(found["team_id"], {**current, **body})
        with self.uow.begin() as tx:
            self.repo.update_policy(tx, policy_id, found["version"], values)
        return self.policy_view(self.repo.policy(policy_id))

    def origin_of(self, item: dict) -> dict | None:
        if self.refs is None:
            return None
        return origin_view(self.refs.of_items([item["id"]]).get(item["id"]))

    def covers(self, team_id: int, type_key: str) -> bool:
        """The team has an enabled policy for the type (ADR 0009: alerts only count with SLA)."""
        return any(type_key in p["types"] for p in self.repo.policies(team_id, enabled_only=True))

    def add_default(self, actor: Actor, team_id: int, types: list[str], goals: dict) -> dict:
        """The SOC default an alert source offers when its team has no policy for the type."""
        return self.create(
            actor,
            {
                "team_id": team_id,
                "name": "SLA SOC (padrão)",
                "types": types,
                "goals": goals,
                "warn_before_minutes": 10,
            },
        )

    # Clocks ------------------------------------------------------------------------------

    def _policy_for(self, item: dict) -> dict | None:
        if item["team_id"] is None:
            return None
        return next(
            (
                p
                for p in self.repo.policies(item["team_id"], enabled_only=True)
                if item["type_key"] in p["types"]
            ),
            None,
        )

    def _waiting(self, item: dict, policy: dict) -> bool:
        flow = self.items.workflow_for(item["team_id"])
        status = status_of(flow, item["status"]) or {}
        pause = policy["pause_statuses"]
        return item["status"] in pause if pause is not None else bool(status.get("waiting"))

    def _category(self, item: dict) -> str | None:
        return (status_of(self.items.workflow_for(item["team_id"]), item["status"]) or {}).get("category")

    def _save(self, tx, timer: dict, previous_state: str | None = None):
        values = {k: timer.get(k) for k in TIMER_FIELDS}
        if previous_state is None:
            self.repo.put_timer(
                tx,
                {
                    "card_id": timer["card_id"],
                    "policy_id": timer["policy_id"],
                    "metric": timer["metric"],
                    **values,
                },
            )
        else:
            self.repo.update_timer(tx, timer["id"], previous_state, values)

    def on_event(self, data: dict):
        item = self.items.repo.item(data["item_id"])
        if item is None:
            return
        kind, now = data["kind"], data.get("at") or time.time()
        if kind == "item_created":
            # An alert's clock starts at its detection, not when the platform read it (ADR 0009).
            self._start(item, data.get("clock_from") or now)
            return
        timers = [t for t in self.repo.timers(item["id"]) if t["state"] in ("running", "paused")]
        if not timers:
            return
        policy = self.repo.policy(timers[0]["policy_id"])
        calendar = policy["calendar"] if policy else None
        responder = self._responder(item, data.get("actor") or "")
        closed = self._category(item) in ("done", "cancelled")
        with self.uow.begin() as tx:
            for timer in timers:
                state = timer["state"]
                current = dict(timer)
                if closed or (
                    timer["metric"] == "first_response"
                    and responder
                    and kind in ("comment_added", "status_changed")
                ):
                    current = rules.stopped(current, now, calendar)
                elif kind == "status_changed":
                    current = (
                        rules.paused(current, now, calendar)
                        if self._waiting(item, policy)
                        else rules.resumed(current, now, calendar)
                    )
                elif kind == "field_changed" and "priority" in (data.get("fields") or []):
                    goal = rules.goal(policy, item["priority"], timer["metric"])
                    if goal:
                        current = rules.regoaled(current, goal, now, calendar)
                if current != timer:
                    self._save(tx, current, state)

    def _responder(self, item: dict, subject: str) -> bool:
        """First response: someone of the team who is not the reporter (people, not automations)."""
        if (
            not subject
            or subject.startswith(("automation:", "github:", "agent:", "integration:", "system"))
            or subject == item["requester"]
        ):
            return False
        try:
            actor = self.items.teams.actor(subject)
        except Exception:  # noqa: BLE001 - unknown subject
            return False
        return actor.member_of(item["team_id"])

    def _start(self, item: dict, now: float):
        policy = self._policy_for(item)
        if policy is None:
            return
        waiting = self._waiting(item, policy)
        with self.uow.begin() as tx:
            for metric in rules.METRICS:
                goal = rules.goal(policy, item["priority"], metric)
                if goal:
                    timer = rules.started(now, goal, policy["calendar"], paused=waiting)
                    self._save(
                        tx, {**timer, "card_id": item["id"], "policy_id": policy["id"], "metric": metric}
                    )

    def sweep(self, now: float | None = None) -> int:
        """Warns before a clock runs out and records breaches; returns how many alarms fired."""
        now = now or time.time()
        fired = 0
        policies: dict = {}
        for timer in self.repo.running_timers():
            policy = policies.setdefault(timer["policy_id"], self.repo.policy(timer["policy_id"]))
            if policy is None:
                continue
            alarm = rules.alarm(timer, now, policy["calendar"], policy["warn_before_minutes"])
            if alarm is None:
                continue
            item = self.items.repo.item(timer["card_id"])
            values = {"warned_at": now} if alarm == "warn" else {"state": "breached", "breached_at": now}
            with self.uow.begin() as tx:
                if not self.repo.update_timer(tx, timer["id"], "running", values):
                    continue  # another replica took it
                self._alarm(tx, item, timer, alarm)
            fired += 1
        return fired

    def _alarm(self, tx, item: dict, timer: dict, alarm: str):
        metric = "primeira resposta" if timer["metric"] == "first_response" else "resolução"
        title = f"{item['key']}: SLA de {metric} " + ("vence em breve" if alarm == "warn" else "estourado")
        reviewers = self.items.teams.team_subjects(item["team_id"], REVIEWERS)
        people = [item.get("assignee"), *self.items.watcher_subjects(item, tx), *reviewers]
        self.items.notify(tx, people, item, title, item["title"])
        self.items.emit(
            tx,
            item["id"],
            "sla_warning" if alarm == "warn" else "sla_breached",
            "system",
            metric=timer["metric"],
        )

    # Views -------------------------------------------------------------------------------

    def timer_view(self, timer: dict, now: float, calendar) -> dict:
        left = rules.remaining(timer, now, calendar) if timer["state"] in ("running", "paused") else None
        return {
            "metric": timer["metric"],
            "goal_minutes": timer["goal_minutes"],
            "state": timer["state"],
            "due_at": iso(timer["due_at"]),
            "remaining_minutes": round(left / 60, 1) if left is not None else None,
            "breached_at": iso(timer["breached_at"]),
            "met_at": iso(timer["met_at"]),
        }

    def of_item(self, item: dict) -> list[dict]:
        now = time.time()
        timers = self.repo.timers(item["id"])
        policy = self.repo.policy(timers[0]["policy_id"]) if timers else None
        return [self.timer_view(t, now, policy["calendar"] if policy else None) for t in timers]

    def board(self, actor: Actor, team_id: int, states=("running", "paused", "breached")) -> dict:
        if not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        if not set(states) <= {"running", "paused", "met", "breached"}:
            raise Invalid("invalid_state")
        now = time.time()
        rows = self.repo.team_timers(team_id, states)
        if "met" not in states:
            # The live board is about open items: a clock that ran out on an item since closed or
            # cancelled stays in its history and reports, not in "SLA em risco".
            rows = [r for r in rows if r.get("resolved_at") is None]
        calendars = {p["id"]: p["calendar"] for p in self.repo.policies(team_id)}
        origins = self.refs.of_items({r["card_id"] for r in rows}) if self.refs is not None else {}
        directory = self.items.teams.directory()
        result = [
            {
                "key": r["key"],
                "title": r["title"],
                "type": r.get("type_key"),
                "priority": r["priority"],
                "assignee": r["assignee"],
                "assignee_person": directory.view(r["assignee"]) if r["assignee"] else None,
                "origin": origin_view(origins.get(r["card_id"])),
                **self.timer_view(r, now, calendars.get(r["policy_id"])),
            }
            for r in rows
        ]
        result.sort(
            key=lambda r: (
                r["remaining_minutes"] is None,
                r["remaining_minutes"] if r["remaining_minutes"] is not None else 0,
            )
        )
        return {"data": result}


def origin_view(ref: dict | None) -> dict | None:
    """Where an item came from when an alert source opened it (ADR 0009)."""
    if not ref:
        return None
    return {
        "kind": ref["source_kind"],
        "name": ref["source_name"],
        "url": ref["url"],
        "severity": ref["severity"],
        "external_id": ref["external_id"],
        "detected_at": iso(ref["detected_at"]) if ref["detected_at"] else None,
        "status": ref.get("external_status"),
    }
