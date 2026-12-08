"""SQL of work's Onda B: sprints and memberships, intake forms and entries, automation rules and
their runs, SLA policies and clocks, templates and recurrences, and the history reads of reports."""

from __future__ import annotations

import time

from sqlalchemy import and_, func, insert, select, update

from kubbiai.platform.shared.adapters.db import Database, Queries, insert_new, upsert
from kubbiai.platform.shared.domain.errors import Conflict
from kubbiai.platform.work.adapters.tables import (
    cards,
    intake_entries,
    intake_forms,
    item_changes,
    item_periods,
    recurrences,
    rule_runs,
    rules,
    sla_policies,
    sla_timers,
    sprint_memberships,
    sprints,
    templates,
)


class SqlPlanningRepository(Queries):
    def __init__(self, db: Database):
        self.db = db

    def _insert(self, tx, table, values: dict) -> int:
        return tx.execute(insert(table).values(**values)).inserted_primary_key[0]

    def _cas(self, tx, table, record_id: int, expected: int, values: dict) -> int:
        changed = tx.execute(
            update(table)
            .where(table.c.id == record_id, table.c.version == expected)
            .values(**values, version=expected + 1)
        ).rowcount
        if not changed:
            raise Conflict("version_conflict")
        return expected + 1

    # Sprints -----------------------------------------------------------------------------

    def insert_sprint(self, tx, values: dict) -> int:
        return self._insert(
            tx, sprints, {**values, "state": "planning", "version": 1, "created_at": time.time()}
        )

    def sprint(self, sprint_id, tx=None) -> dict | None:
        return self._one(select(sprints).where(sprints.c.id == sprint_id), tx)

    def sprints(self, team_id: int, state=None) -> list[dict]:
        query = select(sprints).where(sprints.c.team_id == team_id)
        if state:
            query = query.where(sprints.c.state == state)
        return self._all(query.order_by(sprints.c.id))

    def update_sprint(self, tx, sprint_id: int, expected: int, values: dict) -> int:
        return self._cas(tx, sprints, sprint_id, expected, values)

    def active_sprint(self, tx, team_id: int) -> dict | None:
        return self._one(select(sprints).where(sprints.c.team_id == team_id, sprints.c.state == "active"), tx)

    def sprint_items(self, sprint_id: int, tx=None) -> list[dict]:
        return self._all(
            select(cards).where(cards.c.sprint_id == sprint_id).order_by(cards.c.rank, cards.c.id), tx
        )

    def add_membership(self, tx, card_id: int, sprint_id: int):
        tx.execute(
            insert(sprint_memberships).values(card_id=card_id, sprint_id=sprint_id, added_at=time.time())
        )

    def close_membership(
        self, tx, card_id: int, sprint_id: int, outcome: str, carried_to=None, justification=None
    ):
        tx.execute(
            update(sprint_memberships)
            .where(
                sprint_memberships.c.card_id == card_id,
                sprint_memberships.c.sprint_id == sprint_id,
                sprint_memberships.c.removed_at.is_(None),
            )
            .values(
                removed_at=time.time(), outcome=outcome, carried_to=carried_to, justification=justification
            )
        )

    def memberships(self, sprint_id: int) -> list[dict]:
        return self._all(
            select(sprint_memberships)
            .where(sprint_memberships.c.sprint_id == sprint_id)
            .order_by(sprint_memberships.c.id)
        )

    # History reads (reports) -------------------------------------------------------------

    def periods(self, card_ids, dimension: str) -> dict[int, list[tuple]]:
        ids = list(set(card_ids))
        result: dict[int, list[tuple]] = {}
        if not ids:
            return result
        query = (
            select(
                item_periods.c.card_id,
                item_periods.c.value,
                item_periods.c.started_at,
                item_periods.c.ended_at,
            )
            .where(item_periods.c.card_id.in_(ids), item_periods.c.dimension == dimension)
            .order_by(item_periods.c.card_id, item_periods.c.started_at, item_periods.c.id)
        )
        with self.db.read() as c:
            for card_id, value, start, end in c.execute(query):
                result.setdefault(card_id, []).append((value, start, end))
        return result

    def field_changes(self, card_ids, field: str) -> dict[int, list[tuple]]:
        ids = list(set(card_ids))
        result: dict[int, list[tuple]] = {}
        if not ids:
            return result
        query = (
            select(item_changes.c.card_id, item_changes.c.created_at, item_changes.c.old, item_changes.c.new)
            .where(item_changes.c.card_id.in_(ids), item_changes.c.field == field)
            .order_by(item_changes.c.card_id, item_changes.c.id)
        )
        with self.db.read() as c:
            for card_id, at, old, new in c.execute(query):
                result.setdefault(card_id, []).append((at, old, new))
        return result

    def team_cards(self, team_id: int) -> list[dict]:
        return self._all(select(cards).where(cards.c.team_id == team_id))

    # Intake ------------------------------------------------------------------------------

    def forms(self, team_id: int | None = None) -> list[dict]:
        query = select(intake_forms).order_by(intake_forms.c.id)
        if team_id is not None:
            query = query.where(intake_forms.c.team_id == team_id)
        return self._all(query)

    def form(self, form_id) -> dict | None:
        return self._one(select(intake_forms).where(intake_forms.c.id == form_id))

    def insert_form(self, tx, values: dict) -> int:
        return self._insert(tx, intake_forms, {**values, "version": 1, "created_at": time.time()})

    def update_form(self, tx, form_id: int, expected: int, values: dict) -> int:
        return self._cas(tx, intake_forms, form_id, expected, values)

    def insert_entry(self, tx, card_id: int, form_id: int):
        tx.execute(insert(intake_entries).values(card_id=card_id, form_id=form_id))

    def entry(self, card_id: int, tx=None) -> dict | None:
        return self._one(select(intake_entries).where(intake_entries.c.card_id == card_id), tx)

    def update_entry(self, tx, card_id: int, **values):
        tx.execute(update(intake_entries).where(intake_entries.c.card_id == card_id).values(**values))

    def queue(self, team_id: int, state: str) -> list[dict]:
        query = (
            select(
                cards,
                intake_entries.c.form_id,
                intake_entries.c.suggestion,
                intake_entries.c.decided_by,
                intake_entries.c.reason,
                intake_entries.c.merged_into,
            )
            .join(intake_entries, intake_entries.c.card_id == cards.c.id)
            .where(cards.c.team_id == team_id, cards.c.intake == state)
            .order_by(cards.c.created_at)
        )
        return self._all(query)

    # Rules -------------------------------------------------------------------------------

    def rules(self, team_id: int, enabled_only=False) -> list[dict]:
        query = select(rules).where(rules.c.team_id == team_id)
        if enabled_only:
            query = query.where(rules.c.enabled.is_(True))
        return self._all(query.order_by(rules.c.id))

    def rule(self, rule_id) -> dict | None:
        return self._one(select(rules).where(rules.c.id == rule_id))

    def insert_rule(self, tx, values: dict) -> int:
        return self._insert(tx, rules, {**values, "version": 1, "created_at": time.time()})

    def update_rule(self, tx, rule_id: int, expected: int, values: dict) -> int:
        return self._cas(tx, rules, rule_id, expected, values)

    def add_run(self, tx, values: dict) -> bool:
        """False when this rule already ran for this outbox event."""
        record = {**values, "created_at": time.time()}
        if values.get("event_id") is None:
            self._insert(tx, rule_runs, record)
            return True
        return insert_new(tx, rule_runs, record, ["rule_id", "event_id"])

    def ran(self, rule_id: int, event_id) -> bool:
        if event_id is None:
            return False
        with self.db.read() as c:
            return (
                c.scalar(
                    select(rule_runs.c.id).where(
                        rule_runs.c.rule_id == rule_id, rule_runs.c.event_id == event_id
                    )
                )
                is not None
            )

    def recent_runs(self, rule_id: int, card_id: int, since: float) -> int:
        with self.db.read() as c:
            return c.scalar(
                select(func.count())
                .select_from(rule_runs)
                .where(
                    rule_runs.c.rule_id == rule_id,
                    rule_runs.c.card_id == card_id,
                    rule_runs.c.created_at >= since,
                    rule_runs.c.status == "ok",
                )
            )

    def runs(self, rule_id: int, limit=100) -> list[dict]:
        return self._all(
            select(rule_runs)
            .where(rule_runs.c.rule_id == rule_id)
            .order_by(rule_runs.c.id.desc())
            .limit(limit)
        )

    # SLA ---------------------------------------------------------------------------------

    def policies(self, team_id: int, enabled_only=False) -> list[dict]:
        query = select(sla_policies).where(sla_policies.c.team_id == team_id)
        if enabled_only:
            query = query.where(sla_policies.c.enabled.is_(True))
        return self._all(query.order_by(sla_policies.c.id))

    def policy(self, policy_id) -> dict | None:
        return self._one(select(sla_policies).where(sla_policies.c.id == policy_id))

    def insert_policy(self, tx, values: dict) -> int:
        return self._insert(tx, sla_policies, {**values, "version": 1, "created_at": time.time()})

    def update_policy(self, tx, policy_id: int, expected: int, values: dict) -> int:
        return self._cas(tx, sla_policies, policy_id, expected, values)

    def timers(self, card_id: int, tx=None) -> list[dict]:
        return self._all(
            select(sla_timers).where(sla_timers.c.card_id == card_id).order_by(sla_timers.c.id), tx
        )

    def put_timer(self, tx, values: dict):
        upsert(tx, sla_timers, values, ["card_id", "metric"])

    def update_timer(self, tx, timer_id: int, expected_state: str, values: dict) -> bool:
        """Compare-and-set on the state: two replicas never warn or breach the same clock twice."""
        return bool(
            tx.execute(
                update(sla_timers)
                .where(sla_timers.c.id == timer_id, sla_timers.c.state == expected_state)
                .values(**values)
            ).rowcount
        )

    def running_timers(self) -> list[dict]:
        return self._all(
            select(sla_timers).where(sla_timers.c.state == "running").order_by(sla_timers.c.due_at)
        )

    def team_timers(self, team_id: int, states) -> list[dict]:
        query = (
            select(
                sla_timers,
                cards.c.key,
                cards.c.title,
                cards.c.priority,
                cards.c.assignee,
                cards.c.type_key,
                cards.c.resolved_at,
            )
            .join(cards, cards.c.id == sla_timers.c.card_id)
            .where(cards.c.team_id == team_id, sla_timers.c.state.in_(list(states)))
        )
        return self._all(query)

    # Templates and recurrences -----------------------------------------------------------

    def templates(self, team_id: int) -> list[dict]:
        return self._all(select(templates).where(templates.c.team_id == team_id).order_by(templates.c.id))

    def template(self, template_id) -> dict | None:
        return self._one(select(templates).where(templates.c.id == template_id))

    def insert_template(self, tx, values: dict) -> int:
        return self._insert(tx, templates, {**values, "version": 1, "created_at": time.time()})

    def update_template(self, tx, template_id: int, expected: int, values: dict) -> int:
        return self._cas(tx, templates, template_id, expected, values)

    def recurrences(self, team_id: int) -> list[dict]:
        return self._all(
            select(recurrences).where(recurrences.c.team_id == team_id).order_by(recurrences.c.id)
        )

    def recurrence(self, recurrence_id) -> dict | None:
        return self._one(select(recurrences).where(recurrences.c.id == recurrence_id))

    def insert_recurrence(self, tx, values: dict) -> int:
        return self._insert(tx, recurrences, {**values, "created_at": time.time()})

    def update_recurrence(self, tx, recurrence_id: int, **values):
        tx.execute(update(recurrences).where(recurrences.c.id == recurrence_id).values(**values))

    def due_recurrences(self, now: float) -> list[dict]:
        return self._all(
            select(recurrences)
            .where(recurrences.c.enabled.is_(True), recurrences.c.next_run_at <= now)
            .order_by(recurrences.c.next_run_at)
        )

    def claim_recurrence(self, tx, recurrence_id: int, expected: float, following: float, now: float) -> bool:
        """Moves the schedule forward once: only the replica that wins this runs it."""
        return bool(
            tx.execute(
                update(recurrences)
                .where(and_(recurrences.c.id == recurrence_id, recurrences.c.next_run_at == expected))
                .values(next_run_at=following, last_run_at=now)
            ).rowcount
        )
