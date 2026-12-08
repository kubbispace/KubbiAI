"""Reports computed from the history (periods, changes, sprint memberships), never from the
current state: what was true at the end of each day is what the chart shows.

Days end at local midnight of a fixed UTC offset (Brasília, −03:00, by default).
"""

from __future__ import annotations

import statistics
from datetime import UTC, date, datetime, timedelta

DAY = 86400.0


def day_ends(first: date, last: date, offset_minutes: int) -> list[tuple[str, float]]:
    """(ISO day, timestamp of the end of that local day) for each day of the range."""
    result = []
    current = first
    while current <= last and len(result) < 1000:
        end = datetime(current.year, current.month, current.day, tzinfo=UTC) + timedelta(
            days=1, minutes=-offset_minutes
        )
        result.append((current.isoformat(), end.timestamp()))
        current += timedelta(days=1)
    return result


def local_day(timestamp: float, offset_minutes: int) -> date:
    return (datetime.fromtimestamp(timestamp, UTC) + timedelta(minutes=offset_minutes)).date()


def value_at(history: list[tuple[float, object, object]], current, moment: float):
    """A field's value at a moment, from its changes `(at, old, new)` (oldest first)."""
    value = history[0][1] if history else current
    for at, _old, new in history:
        if at <= moment:
            value = new
        else:
            break
    return value


def holds(periods: list[tuple[str, float, float | None]], moment: float):
    """The value of a dimension (status, stage…) at a moment, from its periods."""
    for value, start, end in periods:
        if start <= moment and (end is None or moment < end):
            return value
    return None


def member(spans: list[tuple[float, float | None]], moment: float) -> bool:
    return any(start <= moment and (end is None or moment < end) for start, end in spans)


def burndown(
    days: list[tuple[str, float]],
    items: dict[int, dict],
    memberships: dict[int, list[tuple[float, float | None]]],
    estimates: dict[int, list],
    statuses: dict[int, list],
    done,
    now: float,
) -> dict:
    """Remaining points of the sprint at the end of each day (scope changes count as they happen)."""
    remaining, scope = [], []
    for _day, end in days:
        moment = min(end, now)
        total = left = 0.0
        for item_id, spans in memberships.items():
            if not member(spans, moment):
                continue
            points = value_at(estimates.get(item_id, []), items[item_id].get("estimate"), moment) or 0
            total += points
            if not done(items[item_id], holds(statuses.get(item_id, []), moment)):
                left += points
        remaining.append(round(left, 2))
        scope.append(round(total, 2))
    start = scope[0] if scope else 0.0
    steps = max(1, len(days) - 1)
    return {
        "days": [d for d, _ in days],
        "remaining": remaining,
        "scope": scope,
        "completed": [round(s - r, 2) for s, r in zip(scope, remaining, strict=True)],
        "ideal": [round(start * (1 - i / steps), 2) for i in range(len(days))],
    }


def _stats(values: list[float]) -> dict:
    if not values:
        return {"avg": None, "p50": None, "p85": None}
    ordered = sorted(values)
    p85 = ordered[min(len(ordered) - 1, int(round(0.85 * (len(ordered) - 1))))]
    return {
        "avg": round(statistics.fmean(ordered), 2),
        "p50": round(statistics.median(ordered), 2),
        "p85": round(p85, 2),
    }


def resolution(periods: list[tuple[str, float, float | None]], category) -> tuple[float | None, float | None]:
    """(first entry into an in-progress status, last entry into a done status still in force)."""
    started = next((start for value, start, _ in periods if category(value) == "in_progress"), None)
    last = periods[-1] if periods else None
    resolved = last[1] if last and last[2] is None and category(last[0]) == "done" else None
    return started, resolved


def cycle_time(items: list[dict], periods: dict[int, list], category, since: float, until: float) -> dict:
    """Lead (creation → resolution) and cycle (first in progress → resolution), in days, by type."""
    rows = []
    for item in items:
        started, resolved = resolution(periods.get(item["id"], []), lambda s, i=item: category(i, s))
        if resolved is None or not since <= resolved <= until:
            continue
        rows.append(
            {
                "key": item["key"],
                "type": item["type_key"],
                "resolved_at": resolved,
                "lead_days": round((resolved - item["created_at"]) / DAY, 2),
                "cycle_days": round((resolved - started) / DAY, 2) if started is not None else None,
            }
        )
    by_type = []
    for kind in sorted({r["type"] for r in rows}):
        mine = [r for r in rows if r["type"] == kind]
        by_type.append(
            {
                "type": kind,
                "count": len(mine),
                "lead": _stats([r["lead_days"] for r in mine]),
                "cycle": _stats([r["cycle_days"] for r in mine if r["cycle_days"] is not None]),
            }
        )
    return {"by_type": by_type, "items": sorted(rows, key=lambda r: r["resolved_at"])}


def cfd(days: list[tuple[str, float]], periods: dict[int, list], statuses: list[dict], now: float) -> dict:
    """Items in each status at the end of each day (cumulative flow)."""
    counts = {s["key"]: [] for s in statuses}
    for _day, end in days:
        moment = min(end, now)
        current = {key: 0 for key in counts}
        for spans in periods.values():
            value = holds(spans, moment)
            if value in current:
                current[value] += 1
        for key, value in current.items():
            counts[key].append(value)
    return {
        "days": [d for d, _ in days],
        "series": [
            {"status": s["key"], "name": s["name"], "category": s["category"], "values": counts[s["key"]]}
            for s in statuses
        ],
    }


def throughput(
    entries: list[tuple[float, str]], first: date, last: date, bucket: str, offset_minutes: int
) -> dict:
    """Items that entered `done`, per day or per week (weeks start on Monday)."""

    def start_of(day: date) -> date:
        return day - timedelta(days=day.weekday()) if bucket == "week" else day

    buckets, current = [], start_of(first)
    step = timedelta(days=7 if bucket == "week" else 1)
    while current <= last and len(buckets) < 1000:
        buckets.append(current)
        current += step
    index = {b.isoformat(): i for i, b in enumerate(buckets)}
    values = [0] * len(buckets)
    by_type: dict[str, list[int]] = {}
    for moment, kind in entries:
        key = start_of(local_day(moment, offset_minutes)).isoformat()
        if key in index:
            values[index[key]] += 1
            by_type.setdefault(kind, [0] * len(buckets))[index[key]] += 1
    return {"buckets": [b.isoformat() for b in buckets], "values": values, "by_type": by_type}
