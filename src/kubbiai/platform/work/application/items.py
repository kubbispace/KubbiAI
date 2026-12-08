"""Items (work v3): create, read, edit with optimistic versions, transitions through the team's
flow (never past a gate), rank, bulk edit and search with server-side filters.

The pipeline itself (stages, gates, AI runs) stays in `Workflow`; an item that entered the
pipeline moves stage only there. Every write journals its fields (`platform_item_changes`) and the
periods of status, stage and assignee in the same unit of work.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.events import WORK_ITEM_EVENT, DomainEvent, notification
from kubbiai.platform.shared.domain.time import iso
from kubbiai.platform.work.application.ports import Repositories, Teams
from kubbiai.platform.work.domain import fields as custom
from kubbiai.platform.work.domain import filters, items, rank
from kubbiai.platform.work.domain.cards import key_prefix, placement
from kubbiai.platform.work.domain.policy import policy
from kubbiai.platform.work.domain.stages import STAGES
from kubbiai.platform.work.domain.workflows import (
    DEFAULT_WORKFLOW,
    Mover,
    check_transition,
    gate_reason,
    initial_status,
    status_for_stage,
    status_of,
)

PAGE = 50
MAX_PAGE = 200
BULK = 100
STAGE_NAMES = {s["id"]: s["name"] for s in STAGES}


# The terms a team keeps: its "Categorias" (labels) and "Componentes", and the item field of each.
VOCABULARY = {"label": "labels", "component": "components"}


class VersionConflict(DomainError):
    """412: the item changed since the version the client read."""

    status = 412

    def __init__(self, current: dict | None = None):
        super().__init__("version_conflict")
        self.current = current


def source_of(actor: str) -> str:
    if actor.startswith("github:"):
        return "github"
    if actor.startswith(("agent:", "system")):
        return "agent"
    return "gate"


class ItemService:
    def __init__(self, uow: UnitOfWork, repo, work_repo, audit: Audit, outbox: Outbox):
        self.uow, self.repo, self.work_repo, self.audit, self.outbox = uow, repo, work_repo, audit, outbox
        # Wired by the composition root.
        self.teams: Teams | None = None
        self.repositories: Repositories | None = None
        self.pipeline = None  # Workflow: stages, gates and AI runs
        self.planning = None  # Sprints: which sprint an item may join, and its memberships

    # Configuration lookups ---------------------------------------------------------------

    def types(self) -> dict[str, dict]:
        return {t["key"]: t for t in self.repo.types()}

    def space_types(self, team_id) -> list[str] | None:
        """The types the team's space uses; None: every type."""
        found = self.repo.space_types(team_id)
        return list(found["types"]) if found else None

    def workflow_for(self, team_id) -> dict:
        found = self.repo.workflow(team_id)
        if found is None:
            return {**DEFAULT_WORKFLOW, "version": 0, "team_id": 0}
        return found

    def definitions_for(self, team_id, product_id) -> dict[str, dict]:
        return {d["key"]: d for d in self.repo.definitions(team_id, product_id)}

    def catalog(self) -> dict[str, str]:
        return filters.catalog(self.repo.all_definitions())

    # Visibility and people ---------------------------------------------------------------

    def visible(self, actor: Actor, key: str, tx=None) -> dict:
        item = self.repo.item_by_key(key, tx)
        # Someone else's item answers like a missing one: its existence is not disclosed.
        if item is None or not policy.can(actor, "item.view", item):
            raise NotFound("item_not_found")
        return item

    def can_view(self, subject: str, item: dict) -> bool:
        try:
            return policy.can(self.teams.actor(subject), "item.view", item)
        except Exception:  # noqa: BLE001 - an unknown subject sees nothing
            return False

    def notify(self, tx, subjects, item, title, body, *, skip=None):
        allowed = [s for s in dict.fromkeys(subjects) if s and s != skip and self.can_view(s, item)]
        if allowed:
            self.outbox.publish(
                tx, notification(allowed, title, body, card_id=item["id"], card_key=item["key"], skip=skip)
            )

    def watcher_subjects(self, item, tx=None) -> list[str]:
        return [w["subject"] for w in self.repo.watchers(item["id"], tx)]

    def emit(self, tx, item_id: int, kind: str, actor: str, origin: dict | None = None, **data):
        """`work.item_event` for automations and SLA; `origin` carries the rule chain (depth, rule)."""
        origin = origin or {}
        self.outbox.publish(
            tx,
            DomainEvent(
                WORK_ITEM_EVENT,
                {
                    "item_id": item_id,
                    "kind": kind,
                    "actor": actor,
                    "depth": origin.get("depth", 0),
                    "rule_id": origin.get("rule_id"),
                    "at": time.time(),
                    **data,
                },
            ),
        )

    # Views -------------------------------------------------------------------------------

    def context(self, rows: list[dict], viewer: Actor | None = None) -> dict:
        """What the views of these items need: flows, types, people, and their ancestors that the
        viewer may see (a hidden parent or epic is not named)."""
        teams = {r["team_id"] for r in rows}
        flows = {t: self.workflow_for(t) for t in teams}
        above = self.repo.items([i for r in rows for i in (r.get("ancestor_ids") or [])])
        visible = {i: a for i, a in above.items() if viewer is None or policy.can(viewer, "item.view", a)}
        return {
            "types": self.types(),
            "flows": flows,
            "parents": {i: a["key"] for i, a in visible.items()},
            "ancestors": visible,
            "people": self.teams.directory() if self.teams else None,
        }

    def evaluated(self, item: dict, ctx: dict) -> dict:
        """The item as filters, boards and views read it."""
        flow = ctx["flows"].get(item["team_id"]) or self.workflow_for(item["team_id"])
        status = status_of(flow, item.get("status")) or {}
        return {
            **item,
            "type": item.get("type_key"),
            "description_md": item.get("requirement"),
            "reporter": item.get("requester"),
            "status_category": status.get("category"),
            "status_name": status.get("name", item.get("status")),
            "parent_key": ctx["parents"].get(item.get("parent_id")),
            "labels": item.get("labels") or [],
            "components": item.get("components") or [],
            "fields": item.get("fields") or {},
            "ancestor_ids": item.get("ancestor_ids") or [],
        }

    def summary(self, item: dict, ctx: dict, children: list[dict] | None = None) -> dict:
        found = self.evaluated(item, ctx) if "status_category" not in item else item
        people = ctx["people"]
        kind = ctx["types"].get(found["type"]) or {}
        progress = found.get("progress")
        if children:
            children = [c if "status_category" in c else self.evaluated(c, ctx) for c in children]
            progress = items.derived_progress(children, progress)
        types = ctx["types"]
        subtasks = [c for c in children or [] if (types.get(c["type"]) or {}).get("level", 0) < 0]
        epic = next(
            (
                {"key": a["key"], "title": a["title"]}
                for i in reversed(found["ancestor_ids"])
                if (a := ctx["ancestors"].get(i)) and (types.get(a["type_key"]) or {}).get("level") == 1
            ),
            None,
        )
        return {
            "key": found["key"],
            "type": found["type"],
            "type_name": kind.get("name", found["type"]),
            "title": found["title"],
            "status": found["status"],
            "status_name": found["status_name"],
            "status_category": found["status_category"],
            "pipeline": bool(found.get("pipeline")),
            "stage": found["stage"] if found.get("pipeline") else None,
            "stage_name": STAGE_NAMES.get(found["stage"]) if found.get("pipeline") else None,
            "team_id": found["team_id"],
            "product_id": found["product_id"],
            "repo": found["repo"],
            "parent_key": found["parent_key"],
            "epic": epic,
            "subtasks": {
                "total": len(subtasks),
                "done": sum(1 for c in subtasks if c["status_category"] == "done"),
            },
            "ancestor_keys": [ctx["parents"][i] for i in found["ancestor_ids"] if i in ctx["parents"]],
            "priority": found.get("priority") or items.DEFAULT_PRIORITY,
            "assignee": found.get("assignee"),
            "assignee_person": people.view(found["assignee"]) if people and found.get("assignee") else None,
            "reporter": found["reporter"],
            "reporter_person": people.view(found["reporter"]) if people else None,
            "estimate": found.get("estimate"),
            "start_date": found.get("start_date"),
            "due_date": found.get("due_date"),
            "labels": found["labels"],
            "components": found["components"],
            "flagged": bool(found.get("flagged")),
            "flag_reason": found.get("flag_reason"),
            "progress": progress or 0,
            "fields": found["fields"],
            "rank": found.get("rank"),
            # The item page's sprint picker shows (and keeps) the item's sprint.
            "sprint_id": found.get("sprint_id"),
            "version": found.get("version") or 1,
            "resolved_at": iso(found.get("resolved_at")),
            "created_at": iso(found["created_at"]),
            "updated_at": iso(found["updated_at"]),
        }

    def view(self, item: dict, viewer: Actor | None = None) -> dict:
        ctx = self.context([item], viewer)
        children = [self.evaluated(c, ctx) for c in self.repo.children(item["id"])]
        return self.summary(item, ctx, children)

    # Transitions -------------------------------------------------------------------------

    def mover(self, actor: Actor, item: dict) -> Mover:
        return Mover(
            admin=actor.admin,
            role=actor.role(item["team_id"]),
            member=actor.member_of(item["team_id"]),
            reporter=item["requester"] == actor.subject,
            assignee=item.get("assignee") == actor.subject,
        )

    def transitions(self, actor: Actor, item: dict) -> list[dict]:
        """Every status of the flow with whether this person may go there now, and why not."""
        flow = self.workflow_for(item["team_id"])
        defs = self.definitions_for(item["team_id"], item["product_id"])
        result = []
        for status in flow["statuses"]:
            if status["key"] == item["status"]:
                continue
            missing = custom.missing_required(defs, item.get("fields") or {}, item["type_key"], status["key"])
            entry = {"to": status["key"], "name": status["name"], "category": status["category"]}
            try:
                plan = check_transition(
                    flow, item, status["key"], self.mover(actor, item), comment="-", missing_fields=missing
                )
                if plan.kind == "reject" and "reject" not in self.pipeline.actions_for(actor, item):
                    # Cancelling a pipeline item is the reviewers' reject.
                    raise Forbidden("transition_role")
                entry.update(allowed=True, reject=plan.kind == "reject")
            except DomainError as error:
                entry.update(allowed=False, reason=error.code, reason_text=gate_reason(error.code))
            result.append(entry)
        return result

    # Create ------------------------------------------------------------------------------

    def prefix(self, tx, product: dict | None, team: dict | None) -> str:
        if product is not None or team is None:
            return key_prefix(product)
        settings = self.repo.settings(team["id"], tx)
        if settings:
            return settings["key_prefix"]
        taken = self.repo.prefixes(excluding_team=team["id"]) | {"REQ"}
        base = items.prefix_from(team["name"])
        candidate, number = base, 2
        while candidate in taken:
            candidate, number = f"{base[: 10 - len(str(number))]}{number}", number + 1
        return self.repo.claim_prefix(tx, team["id"], candidate)

    def create(
        self,
        actor: Actor,
        body: dict,
        *,
        source: str = "ui",
        origin: dict | None = None,
        intake: str | None = None,
        clock_from: float | None = None,
    ) -> dict:
        """`clock_from`: when the work really began (an alert's detection, ADR 0009); SLA counts from it."""
        kinds = self.types()
        kind = kinds.get(body.get("type") or "")
        if kind is None or kind["archived"]:
            raise Invalid("unknown_type")
        to_pipeline = bool(body.get("pipeline"))
        if to_pipeline and not kind["pipeline"]:
            raise Invalid("not_a_pipeline_type")
        product = None
        if body.get("product_id") is not None:
            product = self.work_repo.product(body["product_id"])
            if product is None:
                raise Invalid("unknown_product")
        team_id = body.get("team_id")
        resolved = team_id if team_id is not None else (product["team_id"] if product else None)
        team = self.teams.team(resolved) if resolved is not None else None
        team_repos = self.repositories.team_repo_names(resolved) if resolved is not None else []
        team_id, repo = placement(product, team, team_id, body.get("repo"), team_repos)
        if team_id is None and not to_pipeline:
            raise Invalid("team_required")
        allowed = self.space_types(team_id)
        if allowed is not None and kind["key"] not in allowed:
            # A developer space has no incidents; a SOC space has no stories (the space's choice).
            raise Invalid("type_not_in_space")
        values = items.native({"priority": items.DEFAULT_PRIORITY, **body})
        if "title" not in values:
            raise Invalid("invalid_title")
        items.check_dates(values.get("start_date"), values.get("due_date"))
        parent = None
        if body.get("parent_key"):
            parent = self.visible(actor, body["parent_key"])
            items.check_parent({"team_id": team_id}, kind, parent, kinds[parent["type_key"]])
        flow = self.workflow_for(team_id)
        defs = self.definitions_for(team_id, product["id"] if product else None)
        fields = custom.merge(defs, {}, body.get("fields") or {}, kind["key"])
        status = initial_status(flow)
        sprint = (
            self.planning.sprint_for({"team_id": team_id}, body["sprint_id"])
            if body.get("sprint_id")
            else None
        )
        missing = custom.missing_required(defs, fields, kind["key"], status)
        if missing:
            raise Invalid("field_required:" + missing[0])
        record = {
            "title": values["title"],
            "requirement": values.get("description_md", ""),
            "product_id": product["id"] if product else None,
            "team_id": team_id,
            "repo": repo,
            "requester": actor.subject,
            "stage": "requisito",
            "type_key": kind["key"],
            "status": status,
            "pipeline": False,
            "parent_id": parent["id"] if parent else None,
            "ancestor_ids": items.ancestors(parent),
            "priority": values["priority"],
            "assignee": values.get("assignee"),
            "estimate": values.get("estimate"),
            "start_date": values.get("start_date"),
            "due_date": values.get("due_date"),
            "flagged": values.get("flagged", False),
            "flag_reason": values.get("flag_reason"),
            "progress": values.get("progress"),
            "labels": self._canonical(team_id, "label", values.get("labels", [])),
            "components": self._canonical(team_id, "component", values.get("components", [])),
            "fields": fields,
            "intake": intake,
            "sprint_id": sprint["id"] if sprint else None,
        }
        with self.uow.begin() as tx:
            prefix = self.prefix(tx, product, team)
            record["key"] = f"{prefix}-{self.repo.next_number(tx, prefix)}"
            record["rank"] = rank.after(self.repo.max_rank(tx, team_id))
            item_id = self.repo.insert_item(tx, record)
            self._remember(tx, team_id, record, actor.subject)
            item = self.repo.item(item_id, tx)
            batch = uuid.uuid4().hex
            self.repo.add_changes(
                tx,
                item_id,
                actor.subject,
                source,
                batch,
                [{"field": "created", "old": None, "new": item["key"]}],
            )
            self.repo.open_period(tx, item_id, "status", status)
            self.repo.open_period(tx, item_id, "assignee", item["assignee"])
            if not actor.subject.startswith(("integration:", "agent:")):
                # A source or an agent opening the item does not follow it; people do.
                self.repo.watch(tx, item_id, actor.subject, "creator")
            if item["assignee"]:
                self.repo.watch(tx, item_id, item["assignee"], "assignee")
                self.notify(
                    tx,
                    [item["assignee"]],
                    item,
                    f"{item['key']}: atribuído a você",
                    item["title"],
                    skip=actor.subject,
                )
            self.audit.record(
                tx,
                actor.subject,
                "card_created",
                {"key": item["key"], "stage": "requisito", "type": kind["key"]},
                card_id=item_id,
            )
            if sprint is not None:
                self.planning.move_to_sprint(tx, item, None, sprint, actor.subject, source)
            started = {"clock_from": min(clock_from, time.time())} if clock_from else {}
            self.emit(tx, item_id, "item_created", actor.subject, origin, **started)
            if to_pipeline:
                self.pipeline.enter(tx, item, actor.subject)
        return self.repo.item(item_id)

    # Edit --------------------------------------------------------------------------------

    def record(self, tx, item_id: int, before: dict, after: dict, actor: str, source: str, batch=None):
        changes = items.diff(before, after)
        if changes:
            self.repo.add_changes(tx, item_id, actor, source, batch or uuid.uuid4().hex, changes)
        for dimension in items.PERIODS:
            if dimension in after and before.get(dimension) != after.get(dimension):
                self.repo.open_period(tx, item_id, dimension, after.get(dimension))
        return changes

    @staticmethod
    def tracked(item: dict, parent_key=None) -> dict:
        return {
            "title": item["title"],
            "description_md": item["requirement"],
            "type": item["type_key"],
            "status": item["status"],
            "stage": item["stage"],
            "pipeline": bool(item.get("pipeline")),
            "team_id": item["team_id"],
            "product_id": item["product_id"],
            "assignee": item.get("assignee"),
            "priority": item.get("priority"),
            "estimate": item.get("estimate"),
            "start_date": item.get("start_date"),
            "due_date": item.get("due_date"),
            "labels": item.get("labels") or [],
            "components": item.get("components") or [],
            "flagged": bool(item.get("flagged")),
            "flag_reason": item.get("flag_reason"),
            "progress": item.get("progress"),
            "parent_key": parent_key,
            "fields": item.get("fields") or {},
        }

    def _parent_key(self, item, tx=None):
        if not item.get("parent_id"):
            return None
        parent = self.repo.item(item["parent_id"], tx)
        return parent["key"] if parent else None

    # The team's categories and components ---------------------------------------------------

    def _canonical(self, team_id, kind: str, names: list[str]) -> list[str]:
        """A term already in the team's catalog keeps the catalog's spelling ("Backend" → "backend")."""
        if team_id is None or not names:
            return list(names)
        known = {t["name"].casefold(): t["name"] for t in self.repo.terms(team_id, kind)}
        return list(dict.fromkeys(known.get(n.casefold(), n) for n in names))

    def _remember(self, tx, team_id, values: dict, subject: str) -> None:
        if team_id is None:
            return
        for name, kind in (("labels", "label"), ("components", "component")):
            if values.get(name):
                self.repo.remember_terms(tx, team_id, kind, values[name], subject)

    def terms(self, actor: Actor, team_id: int, kind: str) -> dict:
        """The team's terms, most used first: what the "Categorias" field suggests as you type."""
        if kind not in VOCABULARY:
            raise Invalid("invalid_kind")
        if not (actor.admin or actor.member_of(team_id)):
            raise Forbidden("not_a_member")
        field = VOCABULARY[kind]
        uses: dict[str, int] = {}
        for item in self.repo.team_items(team_id):
            for name in item.get(field) or []:
                uses[name] = uses.get(name, 0) + 1
        catalog = self.repo.terms(team_id, kind)
        archived = {t["name"] for t in catalog if t["archived_at"] is not None}
        names = {t["name"] for t in catalog if t["archived_at"] is None} | (set(uses) - archived)
        data = [{"name": n, "uses": uses.get(n, 0)} for n in names]
        data.sort(key=lambda t: (-t["uses"], t["name"].casefold()))
        return {"data": data}

    def archive_term(self, actor: Actor, team_id: int, kind: str, name: str) -> None:
        """Takes a term out of the suggestions (the team's tech lead or an admin); items keep it."""
        if kind not in VOCABULARY:
            raise Invalid("invalid_kind")
        if not actor.leads(team_id):
            raise Forbidden("lead_only")
        with self.uow.begin() as tx:
            self.repo.remember_terms(tx, team_id, kind, [name], actor.subject)
            self.repo.archive_term(tx, team_id, kind, name)
            self.audit.record(
                tx, actor.subject, "term_archived", {"team_id": team_id, "kind": kind, "name": name}
            )

    def patch(
        self,
        actor: Actor,
        key: str,
        version: int | None,
        body: dict,
        *,
        source: str = "ui",
        origin: dict | None = None,
    ) -> dict:
        item = self.visible(actor, key)
        policy.require(actor, "item.edit", item)
        if version is not None and version != (item.get("version") or 1):
            raise VersionConflict()
        kinds = self.types()
        values = items.native(body)
        start = values.get("start_date", item.get("start_date"))
        due = values.get("due_date", item.get("due_date"))
        items.check_dates(start, due)
        update = {}
        for name in ("title", "priority", "estimate", "start_date", "due_date", "labels", "components"):
            if name in values:
                update[name] = values[name]
        for name, kind in (("labels", "label"), ("components", "component")):
            if name in update:
                update[name] = self._canonical(item["team_id"], kind, update[name])
        for name in ("assignee", "flagged", "flag_reason", "progress"):
            if name in values:
                update[name] = values[name]
        if "description_md" in values:
            update["requirement"] = values["description_md"]
        parent_key = self._parent_key(item)
        new_parent_key = parent_key
        descendants = []
        if "parent_key" in body:
            new_parent_key = body["parent_key"] or None
            parent = self.visible(actor, new_parent_key) if new_parent_key else None
            if parent is not None:
                items.check_parent(item, kinds[item["type_key"]], parent, kinds[parent["type_key"]])
            update["parent_id"] = parent["id"] if parent else None
            update["ancestor_ids"] = items.ancestors(parent)
            descendants = [
                i
                for i in self.repo.team_items(item["team_id"])
                if item["id"] in (i.get("ancestor_ids") or [])
            ]
        if "fields" in body:
            defs = self.definitions_for(item["team_id"], item["product_id"])
            update["fields"] = custom.merge(
                defs, item.get("fields") or {}, body["fields"] or {}, item["type_key"]
            )
        sprint = None
        if "sprint_id" in body and body["sprint_id"] != item.get("sprint_id"):
            sprint = self.planning.sprint_for(item, body["sprint_id"])
            update["sprint_id"] = body["sprint_id"]
        if not update:
            return item
        before = self.tracked(item, parent_key)
        with self.uow.begin() as tx:
            current = self.repo.item(item["id"], tx)
            if version is not None and (current.get("version") or 1) != version:
                raise VersionConflict()
            self.repo.update_item(tx, current, update)
            self._remember(tx, item["team_id"], update, actor.subject)
            after = self.tracked(current, new_parent_key)
            changes = self.record(tx, item["id"], before, after, actor.subject, source)
            if "sprint_id" in update:
                self.planning.move_to_sprint(
                    tx, current, item.get("sprint_id"), sprint, actor.subject, source
                )
                changes = [*changes, {"field": "sprint_id"}]
            if changes:
                fields = [c["field"] for c in changes]
                self.emit(tx, item["id"], "field_changed", actor.subject, origin, fields=fields)
            for child in descendants:
                # The subtree keeps its ancestors in step with the new parent.
                chain = child["ancestor_ids"] or []
                position = chain.index(item["id"])
                self.repo.set_ancestors(tx, child["id"], [*current["ancestor_ids"], *chain[position:]])
            if "assignee" in update and update["assignee"] and update["assignee"] != before["assignee"]:
                self.repo.watch(tx, item["id"], update["assignee"], "assignee")
                self.notify(
                    tx,
                    [update["assignee"]],
                    current,
                    f"{current['key']}: atribuído a você",
                    current["title"],
                    skip=actor.subject,
                )
        return self.repo.item(item["id"])

    # Transitions -------------------------------------------------------------------------

    def transition(
        self,
        actor: Actor,
        key: str,
        to_status: str,
        comment: str | None = None,
        field_values: dict | None = None,
        *,
        version: int | None = None,
        source: str = "ui",
        origin: dict | None = None,
    ) -> dict:
        item = self.visible(actor, key)
        if version is not None and version != (item.get("version") or 1):
            raise VersionConflict()
        flow = self.workflow_for(item["team_id"])
        defs = self.definitions_for(item["team_id"], item["product_id"])
        merged = custom.merge(defs, item.get("fields") or {}, field_values or {}, item["type_key"])
        missing = custom.missing_required(defs, merged, item["type_key"], to_status)
        plan = check_transition(
            flow, item, to_status, self.mover(actor, item), comment=comment, missing_fields=missing
        )
        if plan.kind == "reject":
            # Cancelling a pipeline item is the pipeline's reject: reviewers only, with a comment.
            self.pipeline.reject(actor, key, comment, status=to_status)
            return self.repo.item(item["id"])
        target = status_of(flow, to_status)
        before = self.tracked(item, self._parent_key(item))
        with self.uow.begin() as tx:
            current = self.repo.item(item["id"], tx)
            if current["status"] != item["status"]:
                raise Conflict("status_changed")
            closed = target["category"] in ("done", "cancelled")
            update = {"status": to_status, "resolved_at": time.time() if closed else None}
            if field_values:
                update["fields"] = merged
            self.repo.update_item(tx, current, update)
            self.record(
                tx, item["id"], before, self.tracked(current, before["parent_key"]), actor.subject, source
            )
            if comment and comment.strip() and comment != "-":
                self.repo.add_comment(tx, item["id"], actor.subject, comment.strip(), [])
                self.audit.record(tx, actor.subject, "comment", {"body": comment.strip()}, card_id=item["id"])
            self.audit.record(
                tx,
                actor.subject,
                "status_changed",
                {"from": item["status"], "to": to_status},
                card_id=item["id"],
            )
            self.notify(
                tx,
                self.watcher_subjects(current, tx),
                current,
                f"{current['key']}: {target['name']}",
                current["title"],
                skip=actor.subject,
            )
            self.emit(
                tx,
                item["id"],
                "status_changed",
                actor.subject,
                origin,
                to_status=to_status,
                from_status=item["status"],
            )
            if comment and comment.strip() and comment != "-":
                self.emit(tx, item["id"], "comment_added", actor.subject, origin)
        return self.repo.item(item["id"])

    def follow_stage(self, tx, card: dict, previous_stage: str, actor: str, status: str | None = None):
        """After a gate moved the stage: the status follows the flow (or the one asked for, when it
        holds in the new stage), both journaled."""
        flow = self.workflow_for(card["team_id"])
        before_status = card.get("status")
        wanted = status_of(flow, status) if status else None
        if wanted is not None and (wanted["stages"] is None or card["stage"] in wanted["stages"]):
            status = wanted["key"]
        else:
            status = status_for_stage(flow, before_status, card["stage"])
        closed = status_of(flow, status)["category"] in ("done", "cancelled")
        values = {"status": status, "resolved_at": time.time() if closed else None}
        before = {"stage": previous_stage, "status": before_status}
        self.repo.update_item(tx, card, values)
        after = {"stage": card["stage"], "status": status}
        self.record(tx, card["id"], before, after, actor, source_of(actor))
        if status != before_status:
            self.emit(tx, card["id"], "status_changed", actor, to_status=status, from_status=before_status)

    def send_to_pipeline(
        self, actor: Actor, key: str, *, origin: dict | None = None, model_choice: dict | None = None
    ) -> dict:
        item = self.visible(actor, key)
        kind = self.types().get(item["type_key"]) or {}
        if item.get("pipeline"):
            raise Conflict("already_in_pipeline")
        if not kind.get("pipeline"):
            raise Invalid("not_a_pipeline_type")
        if item["team_id"] is None:
            raise Invalid("team_required")
        if not self.mover(actor, item).plays(("member", "reporter")):
            raise Forbidden()
        with self.uow.begin() as tx:
            current = self.repo.item(item["id"], tx)
            self.pipeline.enter(tx, current, actor.subject, model_choice)
        return self.repo.item(item["id"])

    def pipeline_action(self, actor: Actor, key: str, action: str, comment, data):
        """The pipeline's own actions (approve the spec, register a PR, …) on an item in it."""
        item = self.visible(actor, key)
        if not item.get("pipeline"):
            raise Conflict("not_in_pipeline")
        self.pipeline.act(actor, key, action, comment, data)

    # Rank --------------------------------------------------------------------------------

    def rank(self, actor: Actor, key: str, before_key: str | None, after_key: str | None) -> dict:
        """`after_key`: the item right above; `before_key`: the item right below."""
        item = self.visible(actor, key)
        policy.require(actor, "item.edit", item)
        if not before_key and not after_key:
            raise Invalid("neighbour_required")
        above = self.visible(actor, after_key) if after_key else None
        below = self.visible(actor, before_key) if before_key else None
        if any(n is not None and n["team_id"] != item["team_id"] for n in (above, below)):
            raise Invalid("rank_other_team")
        others = sorted(
            (i for i in self.repo.team_items(item["team_id"]) if i["id"] != item["id"] and i.get("rank")),
            key=lambda i: i["rank"],
        )
        if above is not None and below is None:
            below = next((i for i in others if i["rank"] > above["rank"]), None)
        elif below is not None and above is None:
            above = next((i for i in reversed(others) if i["rank"] < below["rank"]), None)
        if above is not None and below is not None and above["rank"] >= below["rank"]:
            raise Invalid("rank_order")
        new_rank = rank.place(above["rank"] if above else None, below["rank"] if below else None)
        with self.uow.begin() as tx:
            current = self.repo.item(item["id"], tx)
            self.repo.update_item(tx, current, {"rank": new_rank})
        return self.repo.item(item["id"])

    # Bulk --------------------------------------------------------------------------------

    def bulk(
        self, actor: Actor, keys: list[str], patch: dict | None, to_status: str | None, comment=None
    ) -> dict:
        if not keys or len(keys) > BULK:
            raise Invalid("invalid_keys")
        if not patch and not to_status:
            raise Invalid("nothing_to_do")
        results = []
        for key in dict.fromkeys(keys):
            try:
                if patch:
                    self.patch(actor, key, None, patch, source="bulk")
                if to_status:
                    self.transition(actor, key, to_status, comment, source="bulk")
                results.append({"key": key, "ok": True})
            except DomainError as error:
                results.append({"key": key, "ok": False, "error": error.code})
        return {"results": results}

    # Search ------------------------------------------------------------------------------

    def search(
        self,
        actor: Actor,
        tree=None,
        sort=None,
        *,
        cursor: str | None = None,
        limit: int = PAGE,
        extra=(),
        all_items: bool = False,
    ) -> dict:
        """Filter, order and page in SQL among the visible items; pending intake stays out unless
        the filter asks for `intake`."""
        catalog = self.catalog()
        checked = filters.validate(tree, catalog)
        combined = filters.combine(checked, *extra)
        if not filters.uses_field(combined, "intake"):
            combined = filters.combine(combined, {"field": "intake", "operator": "nin", "value": ["pending"]})
        order = filters.validate_sort(sort)
        if cursor is not None and not cursor.isdigit():
            raise Invalid("invalid_cursor")
        start = int(cursor or 0)
        size = None if all_items else max(1, min(limit, MAX_PAGE))
        named = self.repo.items_by_keys(filters.item_refs(combined))
        refs = {k: i["id"] for k, i in named.items() if policy.can(actor, "item.view", i)}
        context = filters.Context(actor.subject, datetime.now(UTC).date(), refs)
        rows, total = self.repo.search(
            subject=actor.subject,
            admin=actor.admin,
            team_ids=actor.team_ids,
            tree=combined,
            catalog=catalog,
            ctx=context,
            categories=self.categories(),
            sort=order,
            offset=start,
            limit=size,
        )
        ctx = self.context(rows, actor)
        children: dict[int, list] = {}
        for child in self.repo.children_of([r["id"] for r in rows]):
            if policy.can(actor, "item.view", child):
                children.setdefault(child["parent_id"], []).append(child)
        data = [self.summary(r, ctx, children.get(r["id"])) for r in rows]
        following = start + len(rows)
        more = size is not None and following < total
        return {"data": data, "next_cursor": str(following) if more else None, "total": total}

    def categories(self) -> dict:
        flows = {"default": self.workflow_for(None)}
        for team_id in self.repo.team_workflow_ids():
            flows[team_id] = self.workflow_for(team_id)
        return filters.categories(flows)
