"""SLA (Incidente, SIEM): business-time clocks per item and metric.

A clock counts only calendar hours (fixed UTC offset, weekdays, start–end), stops in waiting
statuses (Pending, Blocked) and keeps `elapsed` business seconds plus `running_since`, so a pause,
a priority change or a restart never loses time.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from kubbiai.platform.shared.domain.errors import Invalid

METRICS = ("first_response", "resolution")
DEFAULT_TYPES = ("incident", "siem_alert")
HOUR = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
MAX_DAYS = 3700


def _minutes(value: str) -> int:
    found = HOUR.fullmatch(value or "")
    if not found:
        raise Invalid("invalid_calendar")
    return int(found[1]) * 60 + int(found[2])


def validate_calendar(calendar) -> dict | None:
    if calendar is None:
        return None
    offset = calendar.get("utc_offset_minutes", -180)
    days = sorted(set(calendar.get("weekdays") or []))
    if isinstance(offset, bool) or not isinstance(offset, int) or not -840 <= offset <= 840:
        raise Invalid("invalid_calendar")
    if not days or not set(days) <= set(range(7)):
        raise Invalid("invalid_calendar")
    start, end = calendar.get("start", "09:00"), calendar.get("end", "18:00")
    if _minutes(start) >= _minutes(end):
        raise Invalid("invalid_calendar")
    return {"utc_offset_minutes": offset, "weekdays": days, "start": start, "end": end}


def validate_policy(values: dict, statuses: list[str]) -> dict:
    name = str(values.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise Invalid("invalid_sla_name")
    goals = {}
    for priority, goal in (values.get("goals") or {}).items():
        if str(priority) not in {"1", "2", "3", "4", "5"} or not isinstance(goal, dict):
            raise Invalid("invalid_sla_goals")
        entry = {}
        for metric in METRICS:
            minutes = goal.get(metric + "_minutes")
            if minutes is None:
                continue
            if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 525_600:
                raise Invalid("invalid_sla_goals")
            entry[metric + "_minutes"] = minutes
        goals[str(priority)] = entry
    if not goals:
        raise Invalid("invalid_sla_goals")
    pause = values.get("pause_statuses")
    if pause is not None and not set(pause) <= set(statuses):
        raise Invalid("invalid_pause_statuses")
    warn = values.get("warn_before_minutes", 30)
    if isinstance(warn, bool) or not isinstance(warn, int) or not 0 <= warn <= 10_080:
        raise Invalid("invalid_warn_before")
    types = list(dict.fromkeys(values.get("types") or DEFAULT_TYPES))
    return {
        "name": name,
        "types": types,
        "goals": goals,
        "pause_statuses": list(pause) if pause is not None else None,
        "calendar": validate_calendar(values.get("calendar")),
        "warn_before_minutes": warn,
        "enabled": bool(values.get("enabled", True)),
    }


def goal(policy: dict, priority: int | None, metric: str) -> int | None:
    return (policy["goals"].get(str(priority or 3)) or {}).get(metric + "_minutes")


def _windows(calendar: dict, start: float):
    """Business windows (UTC timestamps) from the local day of `start` on."""
    offset = timedelta(minutes=calendar["utc_offset_minutes"])
    local = datetime.fromtimestamp(start, UTC) + offset
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    opens, closes = _minutes(calendar["start"]), _minutes(calendar["end"])
    for n in range(MAX_DAYS):
        current = day + timedelta(days=n)
        if current.weekday() in calendar["weekdays"]:
            begin = (current + timedelta(minutes=opens) - offset).timestamp()
            end = (current + timedelta(minutes=closes) - offset).timestamp()
            yield begin, end


def business_seconds(start: float, end: float, calendar: dict | None) -> float:
    if end <= start:
        return 0.0
    if calendar is None:
        return end - start
    total = 0.0
    for begin, finish in _windows(calendar, start):
        if begin >= end:
            break
        total += max(0.0, min(finish, end) - max(begin, start))
    return total


def add_business(start: float, seconds: float, calendar: dict | None) -> float:
    """The instant when `seconds` of business time after `start` have passed."""
    if calendar is None:
        return start + seconds
    left = max(0.0, seconds)
    for begin, finish in _windows(calendar, start):
        cursor = max(begin, start)
        if finish <= cursor:
            continue
        if left <= finish - cursor:
            return cursor + left
        left -= finish - cursor
    raise Invalid("sla_calendar_overflow")


# Clocks ------------------------------------------------------------------------------------


def started(now: float, goal_minutes: int, calendar, *, paused: bool) -> dict:
    timer = {
        "goal_minutes": goal_minutes,
        "elapsed": 0.0,
        "started_at": now,
        "state": "paused",
        "running_since": None,
        "due_at": None,
    }
    return timer if paused else resumed(timer, now, calendar)


def paused(timer: dict, now: float, calendar) -> dict:
    if timer["state"] != "running":
        return timer
    elapsed = timer["elapsed"] + business_seconds(timer["running_since"], now, calendar)
    return {**timer, "elapsed": elapsed, "running_since": None, "state": "paused", "due_at": None}


def resumed(timer: dict, now: float, calendar) -> dict:
    if timer["state"] != "paused":
        return timer
    left = timer["goal_minutes"] * 60 - timer["elapsed"]
    return {**timer, "running_since": now, "state": "running", "due_at": add_business(now, left, calendar)}


def regoaled(timer: dict, goal_minutes: int, now: float, calendar) -> dict:
    """Priority changed: same elapsed time, new goal."""
    if timer["state"] not in ("running", "paused"):
        return timer
    was_running = timer["state"] == "running"
    current = {**paused(timer, now, calendar), "goal_minutes": goal_minutes}
    return resumed(current, now, calendar) if was_running else current


def stopped(timer: dict, now: float, calendar) -> dict:
    """Met, unless the clock already ran out (breached stays breached)."""
    if timer["state"] in ("met", "breached"):
        return timer
    late = timer["state"] == "running" and timer["due_at"] is not None and now > timer["due_at"]
    current = paused(timer, now, calendar)
    return {**current, "state": "breached" if late else "met", "met_at": now}


def remaining(timer: dict, now: float, calendar) -> float:
    used = timer["elapsed"]
    if timer["state"] == "running":
        used += business_seconds(timer["running_since"], now, calendar)
    return timer["goal_minutes"] * 60 - used


def alarm(timer: dict, now: float, calendar, warn_minutes: int) -> str | None:
    """`breach`, `warn` or nothing, for a running clock in the periodic sweep."""
    if timer["state"] != "running":
        return None
    if timer["due_at"] is not None and now >= timer["due_at"]:
        return "breach"
    if timer.get("warned_at") is None and remaining(timer, now, calendar) <= warn_minutes * 60:
        return "warn"
    return None
