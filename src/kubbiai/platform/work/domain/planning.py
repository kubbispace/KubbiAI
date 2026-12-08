"""Sprints, schedules of recurring items and templates (pure rules)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from kubbiai.platform.shared.domain.errors import Invalid

SPRINT_STATES = ("planning", "active", "closed")
JUSTIFICATION_FIELD = "justificativa_transbordo"
HOUR = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


def _day(value, code: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise Invalid(code) from None


def validate_sprint(values: dict, previous: dict | None = None) -> dict:
    merged = {**(previous or {}), **values}
    name = str(merged.get("name") or "").strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_sprint_name")
    goal = str(merged.get("goal") or "").strip()
    if len(goal) > 500:
        raise Invalid("invalid_sprint_goal")
    start, end = (
        _day(merged.get("start_date"), "invalid_start_date"),
        _day(merged.get("end_date"), "invalid_end_date"),
    )
    if start and end and start > end:
        raise Invalid("start_after_end")
    capacity = merged.get("capacity")
    if capacity is not None and (
        isinstance(capacity, bool) or not isinstance(capacity, (int, float)) or not 0 <= capacity <= 10_000
    ):
        raise Invalid("invalid_capacity")
    return {"name": name, "goal": goal, "start_date": start, "end_date": end, "capacity": capacity}


def carry_over(unfinished: list[str], justifications: dict) -> dict[str, str]:
    """Every unfinished item needs its own justification (SEG: 'Justificativa de Atraso /
    Transbordo Sprint')."""
    result = {}
    for key in unfinished:
        text = str((justifications or {}).get(key) or "").strip()
        if len(text) < 3:
            raise Invalid("justification_required:" + key)
        result[key] = text[:2000]
    return result


def points(items: list[dict]) -> float:
    return float(sum(i.get("estimate") or 0 for i in items))


# Schedules ---------------------------------------------------------------------------------


def validate_schedule(schedule: dict) -> dict:
    every = schedule.get("every")
    if every not in ("daily", "weekly", "monthly"):
        raise Invalid("invalid_schedule")
    if not HOUR.fullmatch(str(schedule.get("at", ""))):
        raise Invalid("invalid_schedule")
    offset = schedule.get("utc_offset_minutes", -180)
    if isinstance(offset, bool) or not isinstance(offset, int) or not -840 <= offset <= 840:
        raise Invalid("invalid_schedule")
    result = {"every": every, "at": schedule["at"], "utc_offset_minutes": offset}
    if every == "weekly":
        days = sorted(set(schedule.get("weekdays") or []))
        if not days or not set(days) <= set(range(7)):
            raise Invalid("invalid_schedule")
        result["weekdays"] = days
    if every == "monthly":
        day = schedule.get("day")
        if isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= 28:
            raise Invalid("invalid_schedule")
        result["day"] = day
    return result


def next_run(schedule: dict, after: float) -> float:
    """The first scheduled instant strictly after `after`."""
    offset = timedelta(minutes=schedule["utc_offset_minutes"])
    hours, minutes = (int(p) for p in schedule["at"].split(":"))
    local = datetime.fromtimestamp(after, UTC) + offset
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    for n in range(400):
        current = day + timedelta(days=n)
        if schedule["every"] == "weekly" and current.weekday() not in schedule["weekdays"]:
            continue
        if schedule["every"] == "monthly" and current.day != schedule["day"]:
            continue
        moment = (current + timedelta(hours=hours, minutes=minutes) - offset).timestamp()
        if moment > after:
            return moment
    raise Invalid("invalid_schedule")


# Templates ---------------------------------------------------------------------------------


def validate_template(values: dict, types: dict[str, dict]) -> dict:
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_template_name")
    kind = types.get(values.get("type") or "")
    if kind is None or kind["archived"]:
        raise Invalid("unknown_type")
    title = str(values.get("title", "")).strip()
    if not 1 <= len(title) <= 200:
        raise Invalid("invalid_title")
    due = values.get("due_in_days")
    if due is not None and (isinstance(due, bool) or not isinstance(due, int) or not 0 <= due <= 365):
        raise Invalid("invalid_due_in_days")
    children = []
    for child in values.get("children") or []:
        child_type = types.get(child.get("type") or "")
        if child_type is None or child_type["level"] >= kind["level"]:
            raise Invalid("invalid_template_child")
        child_title = str(child.get("title", "")).strip()
        if not 1 <= len(child_title) <= 200:
            raise Invalid("invalid_template_child")
        children.append(
            {
                "type": child["type"],
                "title": child_title,
                "description_md": str(child.get("description_md") or "")[:20_000],
            }
        )
    if len(children) > 30:
        raise Invalid("invalid_template_child")
    return {
        "name": name,
        "type": kind["key"],
        "title": title,
        "description_md": str(values.get("description_md") or "")[:100_000],
        "priority": values.get("priority"),
        "labels": list(values.get("labels") or []),
        "fields": dict(values.get("fields") or {}),
        "due_in_days": due,
        "children": children,
    }
