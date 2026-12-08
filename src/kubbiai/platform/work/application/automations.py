"""Automation rules run by the outbox (`work.item_event`): when X happens and the item matches Y,
do Z — as `automation:<id>`, a team member that never approves a gate. Loop guards: chain depth,
a rule never reacts to its own change, and a rate limit per rule and item. Every run is recorded.

The same event also drives the SLA clocks; `on_item_event` is the single outbox handler."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import DomainError, NotFound
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.collaboration import Collaboration
from kubbiai.platform.work.application.items import ItemService, VersionConflict
from kubbiai.platform.work.application.planning import require_manager
from kubbiai.platform.work.domain import filters
from kubbiai.platform.work.domain import rules as rule_rules

log = logging.getLogger("kubbiai.platform")


class Automations:
    def __init__(
        self,
        uow: UnitOfWork,
        items: ItemService,
        collaboration: Collaboration,
        repo,
        audit: Audit,
        outbox: Outbox,
    ):
        self.uow, self.items, self.collaboration, self.repo = uow, items, collaboration, repo
        self.audit, self.outbox = audit, outbox
        self.sla = None  # Sla: clocks follow the same events

    # Rules -------------------------------------------------------------------------------

    def rule_view(self, row: dict) -> dict:
        return {
            **{
                k: row[k]
                for k in ("id", "team_id", "name", "enabled", "trigger", "condition", "actions", "version")
            },
            "created_by": row["created_by"],
            "created_at": iso(row["created_at"]),
        }

    def _manage(self, actor: Actor, team_id):
        require_manager(self.items.teams, actor, team_id)

    def _checked(self, team_id, body: dict) -> dict:
        statuses = [s["key"] for s in self.items.workflow_for(team_id)["statuses"]]
        return rule_rules.validate_rule(body, statuses, self.items.catalog())

    def rules(self, actor: Actor, team_id: int) -> dict:
        if not (actor.admin or actor.member_of(team_id)):
            raise NotFound("team_not_found")
        return {"data": [self.rule_view(r) for r in self.repo.rules(team_id)]}

    def create(self, actor: Actor, body: dict) -> dict:
        self._manage(actor, body.get("team_id"))
        values = self._checked(body["team_id"], body)
        with self.uow.begin() as tx:
            rule_id = self.repo.insert_rule(
                tx, {**values, "team_id": body["team_id"], "created_by": actor.subject}
            )
            self.audit.record(tx, actor.subject, "work_rule_saved", {"rule_id": rule_id})
        return self.rule_view(self.repo.rule(rule_id))

    def _rule(self, actor: Actor, rule_id: int) -> dict:
        found = self.repo.rule(rule_id)
        if found is None or not (actor.admin or actor.member_of(found["team_id"])):
            raise NotFound("rule_not_found")
        return found

    def patch(self, actor: Actor, rule_id: int, version: int | None, body: dict) -> dict:
        found = self._rule(actor, rule_id)
        self._manage(actor, found["team_id"])
        if version is not None and version != found["version"]:
            raise VersionConflict()
        current = {k: found[k] for k in ("name", "enabled", "trigger", "condition", "actions")}
        values = self._checked(found["team_id"], {**current, **body})
        with self.uow.begin() as tx:
            self.repo.update_rule(tx, rule_id, found["version"], values)
            self.audit.record(tx, actor.subject, "work_rule_saved", {"rule_id": rule_id})
        return self.rule_view(self.repo.rule(rule_id))

    def runs(self, actor: Actor, rule_id: int) -> dict:
        self._rule(actor, rule_id)
        keys = {}
        rows = self.repo.runs(rule_id)
        for item in self.items.repo.items([r["card_id"] for r in rows]).values():
            keys[item["id"]] = item["key"]
        return {
            "data": [
                {
                    "id": r["id"],
                    "key": keys.get(r["card_id"]),
                    "event": r["event"],
                    "status": r["status"],
                    "reason": r["reason"],
                    "actions": r["actions"],
                    "depth": r["depth"],
                    "at": iso(r["created_at"]),
                }
                for r in rows
            ]
        }

    def matches(self, rule: dict, item: dict) -> bool:
        if not rule["condition"]:
            return True
        ctx = self.items.context([item])
        evaluated = self.items.evaluated(item, ctx)
        refs = {
            k: i["id"] for k, i in self.items.repo.items_by_keys(filters.item_refs(rule["condition"])).items()
        }
        context = filters.Context(f"automation:{rule['id']}", datetime.now(UTC).date(), refs)
        return filters.matches(rule["condition"], evaluated, self.items.catalog(), context)

    def test(self, actor: Actor, rule_id: int, key: str) -> dict:
        """What the rule would do on this item now, without doing it."""
        found = self._rule(actor, rule_id)
        item = self.items.visible(actor, key)
        if item["team_id"] != found["team_id"]:
            return {"matches": False, "reason": "other_team", "actions": []}
        return {"matches": self.matches(found, item), "actions": found["actions"]}

    # Execution ---------------------------------------------------------------------------

    def automation(self, rule: dict) -> Actor:
        return Actor(f"automation:{rule['id']}", False, {rule["team_id"]: "dev"}, rule["name"])

    def _run(self, rule: dict, item: dict, event: dict) -> tuple[str, str | None, list]:
        actor = self.automation(rule)
        origin = {"depth": (event.get("depth") or 0) + 1, "rule_id": rule["id"]}
        done = []
        for action in rule["actions"]:
            kind = action["kind"]
            try:
                self._act(actor, item, action, origin)
                done.append({"kind": kind, "ok": True})
            except DomainError as error:
                done.append({"kind": kind, "ok": False, "error": error.code})
                return "failed", error.code, done
            item = self.items.repo.item(item["id"])
        return "ok", None, done

    def _act(self, actor: Actor, item: dict, action: dict, origin: dict):
        key, kind = item["key"], action["kind"]
        if kind == "set_field":
            field = action["field"]
            patch = (
                {"fields": {field[3:]: action["value"]}}
                if field.startswith("cf.")
                else {field: action["value"]}
            )
            self.items.patch(actor, key, None, patch, source="automation", origin=origin)
        elif kind == "assign":
            to = item["requester"] if action["to"] == "@reporter" else action["to"]
            self.items.patch(actor, key, None, {"assignee": to}, source="automation", origin=origin)
        elif kind == "add_label":
            labels = list(dict.fromkeys([*(item.get("labels") or []), action["label"]]))
            self.items.patch(actor, key, None, {"labels": labels}, source="automation", origin=origin)
        elif kind == "comment":
            self.collaboration.add_comment(actor, key, action["body"], origin=origin)
        elif kind == "transition":
            self.items.transition(actor, key, action["to_status"], source="automation", origin=origin)
        elif kind == "send_to_pipeline":
            self.items.send_to_pipeline(actor, key, origin=origin)
        elif kind == "notify":
            subjects = []
            for target in action["to"]:
                if target == "@assignee":
                    subjects.append(item.get("assignee"))
                elif target == "@reporter":
                    subjects.append(item["requester"])
                elif target == "@watchers":
                    subjects += self.items.watcher_subjects(item)
                else:
                    subjects.append(target)
            with self.uow.begin() as tx:
                self.items.notify(
                    tx,
                    subjects,
                    item,
                    action["title"] or f"{key}: {actor.name}",
                    item["title"],
                    skip=actor.subject,
                )

    def react(self, event_id, data: dict):
        """Rules of the item's team triggered by this event, guarded and recorded."""
        item = self.items.repo.item(data["item_id"])
        if item is None or item["team_id"] is None:
            return
        for rule in self.repo.rules(item["team_id"], enabled_only=True):
            if not rule_rules.triggered(rule, data) or self.repo.ran(rule["id"], event_id):
                continue
            recent = self.repo.recent_runs(rule["id"], item["id"], time.time() - 60)
            blocked = rule_rules.guard(rule["id"], data, recent)
            if blocked == "own_change":
                continue
            run = {
                "rule_id": rule["id"],
                "card_id": item["id"],
                "event": data["kind"],
                "depth": data.get("depth") or 0,
                "event_id": event_id,
            }
            if blocked:
                with self.uow.begin() as tx:
                    self.repo.add_run(tx, {**run, "status": "skipped", "reason": blocked, "actions": []})
                continue
            if not self.matches(rule, item):
                continue
            status, reason, done = self._run(rule, item, data)
            with self.uow.begin() as tx:
                self.repo.add_run(tx, {**run, "status": status, "reason": reason, "actions": done})
                self.audit.record(
                    tx,
                    f"automation:{rule['id']}",
                    "work_rule_run",
                    {"rule_id": rule["id"], "status": status},
                    card_id=item["id"],
                )
            item = self.items.repo.item(item["id"])

    def on_item_event(self, event):
        """The outbox handler of `work.item_event`: SLA clocks first, then the rules."""
        if self.sla is not None:
            self.sla.on_event(event.data)
        self.react(getattr(event, "id", None), event.data)
