"""Monthly budget of an agent: 0 means no limit."""

from __future__ import annotations

import calendar
import time

STALE_RUN_SECONDS = 900
# How often a running turn's process says it is alive; the sweep fails runs silent longer than
# STALE_RUN_SECONDS, however long they legitimately take (a code turn prepares a workspace first).
ALIVE_SECONDS = 60


def month_start(now: float | None = None) -> float:
    current = time.gmtime(now)
    return calendar.timegm((current.tm_year, current.tm_mon, 1, 0, 0, 0))


def exceeded(budget_cents: int, spent_cents: float) -> bool:
    return bool(budget_cents) and spent_cents >= budget_cents


def stale_before(now: float | None = None) -> float:
    """Runs queued or running since before this are interrupted (their process died)."""
    return (now if now is not None else time.time()) - STALE_RUN_SECONDS
