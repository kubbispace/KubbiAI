"""Onda B rules without a database: SLA business time and clocks, schedules, carry-over,
history-based reports, automation rules and their guards, and the triage heuristic."""

from datetime import UTC, date, datetime

import pytest

from kubbiai.platform.shared.domain.errors import Invalid
from kubbiai.platform.work.domain import planning, reports, sla
from kubbiai.platform.work.domain import rules as automation
from kubbiai.platform.work.domain.workflows import DEFAULT_TYPES, DEFAULT_WORKFLOW

CAL = sla.validate_calendar(
    {"utc_offset_minutes": -180, "weekdays": [0, 1, 2, 3, 4], "start": "09:00", "end": "18:00"}
)


def at(text: str) -> float:
    """A local (−03:00) moment."""
    return datetime.fromisoformat(text + "-03:00").timestamp()


def test_business_time_skips_nights_and_weekends():
    friday_17h = at("2026-12-04T17:00")
    assert sla.business_seconds(friday_17h, at("2026-12-07T10:00"), CAL) == 2 * 3600
    assert sla.add_business(friday_17h, 2 * 3600, CAL) == at("2026-12-07T10:00")
    assert sla.add_business(at("2026-12-05T12:00"), 60, CAL) == at("2026-12-07T09:01")  # Saturday
    assert sla.business_seconds(0, 100, None) == 100 and sla.add_business(10, 5, None) == 15
    with pytest.raises(Invalid):
        sla.validate_calendar({"weekdays": [], "start": "09:00", "end": "18:00"})


def test_clocks_pause_regoal_and_alarm():
    start = at("2026-12-07T09:00")
    timer = sla.started(start, 120, CAL, paused=False)
    assert timer["due_at"] == at("2026-12-07T11:00")
    timer = sla.paused(timer, at("2026-12-07T10:00"), CAL)  # one hour used, then waiting
    assert timer["state"] == "paused" and timer["elapsed"] == 3600 and timer["due_at"] is None
    timer = sla.resumed(timer, at("2026-12-07T15:00"), CAL)
    assert timer["due_at"] == at("2026-12-07T16:00")
    timer = sla.regoaled(timer, 240, at("2026-12-07T15:30"), CAL)  # priority went down
    assert timer["due_at"] == at("2026-12-07T18:00") and timer["elapsed"] == 5400
    assert sla.alarm(timer, at("2026-12-07T17:40"), CAL, 30) == "warn"
    assert sla.alarm({**timer, "warned_at": 1}, at("2026-12-07T17:40"), CAL, 30) is None
    assert sla.alarm(timer, at("2026-12-07T18:01"), CAL, 30) == "breach"
    assert sla.stopped(timer, at("2026-12-07T17:00"), CAL)["state"] == "met"
    assert sla.stopped(timer, at("2026-12-07T18:30"), CAL)["state"] == "breached"
    policy = sla.validate_policy(
        {"name": "Incidentes", "goals": {"1": {"first_response_minutes": 15}}}, ["pending"]
    )
    assert sla.goal(policy, 1, "first_response") == 15 and sla.goal(policy, 1, "resolution") is None
    assert policy["types"] == ["incident", "siem_alert"]


def test_schedules_and_carry_over():
    daily = planning.validate_schedule({"every": "daily", "at": "08:00"})
    assert planning.next_run(daily, at("2026-12-07T08:00")) == at("2026-12-08T08:00")
    weekly = planning.validate_schedule({"every": "weekly", "at": "09:30", "weekdays": [0]})
    assert planning.next_run(weekly, at("2026-12-02T10:00")) == at("2026-12-07T09:30")
    monthly = planning.validate_schedule({"every": "monthly", "at": "07:00", "day": 1})
    assert planning.next_run(monthly, at("2026-12-07T07:00")) == at("2027-01-01T07:00")
    with pytest.raises(Invalid):
        planning.validate_schedule({"every": "monthly", "at": "07:00", "day": 31})
    with pytest.raises(Invalid, match="justification_required:SEG-2"):
        planning.carry_over(["SEG-1", "SEG-2"], {"SEG-1": "Dependência do fornecedor", "SEG-2": " "})
    assert planning.carry_over([], {}) == {}


def test_reports_come_from_the_history():
    days = reports.day_ends(date(2026, 12, 7), date(2026, 12, 9), -180)
    t = [end for _, end in days]
    items = {1: {"estimate": 5}, 2: {"estimate": 3}, 3: {"estimate": 2}}
    memberships = {1: [(t[0] - 10, None)], 2: [(t[0] - 10, None)], 3: [(t[1] - 10, None)]}  # 3 added on day 2
    estimates = {1: [(t[1] - 5, 3, 5)]}  # item 1 was 3 points until day 2
    statuses = {2: [("em_andamento", 0, t[1] - 1), ("concluido", t[1] - 1, None)]}

    def done(item, status):
        return status == "concluido"

    chart = reports.burndown(days, items, memberships, estimates, statuses, done, t[-1])
    assert chart["scope"] == [6.0, 10.0, 10.0] and chart["remaining"] == [6.0, 7.0, 7.0]
    assert chart["completed"] == [0.0, 3.0, 3.0] and chart["ideal"] == [6.0, 3.0, 0.0]
    flows = {1: [("aberto", 0, 100), ("em_andamento", 100, 100 + 86400), ("concluido", 100 + 86400, None)]}
    rows = [{"id": 1, "key": "SEG-1", "type_key": "story", "created_at": 0.0}]

    def category(item, status):
        return {"aberto": "triage", "em_andamento": "in_progress", "concluido": "done"}.get(status)

    cycle = reports.cycle_time(rows, flows, category, 0, 10**9)
    assert cycle["items"][0]["cycle_days"] == 1.0 and cycle["by_type"][0]["lead"]["avg"] == round(
        (100 + 86400) / 86400, 2
    )
    statuses_list = [
        s for s in DEFAULT_WORKFLOW["statuses"] if s["key"] in ("aberto", "em_andamento", "concluido")
    ]
    flow = reports.cfd(reports.day_ends(date(1970, 1, 1), date(1970, 1, 2), 0), flows, statuses_list, 10**9)
    assert {s["status"]: s["values"] for s in flow["series"]} == {
        "aberto": [0, 0],
        "em_andamento": [1, 0],
        "concluido": [0, 1],
    }
    week = reports.throughput(
        [(at("2026-12-08T10:00"), "story"), (at("2026-12-10T10:00"), "bug")],
        date(2026, 12, 1),
        date(2026, 12, 14),
        "week",
        -180,
    )
    assert week["buckets"] == ["2026-11-30", "2026-12-07", "2026-12-14"] and week["values"] == [0, 2, 0]
    assert week["by_type"] == {"story": [0, 1, 0], "bug": [0, 1, 0]}


def test_rules_are_checked_and_guarded():
    statuses = [s["key"] for s in DEFAULT_WORKFLOW["statuses"]]
    rule = automation.validate_rule(
        {
            "name": "Escala bloqueados",
            "trigger": {"event": "status_changed", "to_status": "blocked"},
            "condition": {"field": "priority", "operator": "lte", "value": 2},
            "actions": [{"kind": "assign", "to": "@reporter"}, {"kind": "notify", "to": ["@watchers"]}],
        },
        statuses,
        {"priority": "int"},
    )
    assert automation.triggered(rule, {"kind": "status_changed", "to_status": "blocked"})
    assert not automation.triggered(rule, {"kind": "status_changed", "to_status": "pending"})
    assert automation.guard(1, {"depth": 3}, 0) == "loop_depth"
    assert automation.guard(1, {"depth": 1, "rule_id": 1}, 0) == "own_change"
    assert automation.guard(1, {"depth": 1, "rule_id": 2}, 5) == "rate_limit"
    assert automation.guard(1, {"depth": 0}, 0) is None
    for bad in (
        {"trigger": {"event": "on_save"}},
        {"actions": [{"kind": "approve_spec"}]},
        {"actions": [{"kind": "transition", "to_status": "nada"}]},
        {"actions": [{"kind": "set_field", "field": "status", "value": "x"}]},
    ):
        with pytest.raises(Invalid):
            automation.validate_rule(
                {
                    "name": "x",
                    "trigger": {"event": "item_created"},
                    "actions": [{"kind": "comment", "body": "oi"}],
                    **bad,
                },
                statuses,
                {},
            )


def test_triage_heuristic_suggests_without_deciding():
    types = {t["key"]: {**t, "archived": False} for t in DEFAULT_TYPES}
    datacenter = {
        "key": "datacenter",
        "kind": "multiselect",
        "archived": False,
        "options": [{"id": "zone-1", "label": "ZONE1", "archived": False, "parent_id": None}],
    }
    found = automation.suggest(
        "URGENTE: portal fora do ar no ZONE1, clientes sem acesso",
        "support",
        types,
        [datacenter],
        [
            {
                "key": "SEG-9",
                "title": "Portal fora do ar no ZONE1",
                "requirement": "clientes sem acesso ao portal",
            }
        ],
    )
    assert found["type"] == "incident" and found["priority"] == 1
    assert found["fields"] == {"datacenter": ["zone-1"]}
    assert found["duplicates"][0]["key"] == "SEG-9"
    assert automation.suggest("Pedido", "support", types, [], [])["type"] == "support"
    assert datetime.now(UTC).year >= 2026
