"""When to try a source's request again, and after how long (pure; the adapter sleeps).

429 and the transient 5xx are retried a few times with exponential backoff and jitter, honouring
`Retry-After` (seconds or an HTTP date) when the tool sends it, and never past the read's deadline.
"""

from __future__ import annotations

import random
from email.utils import parsedate_to_datetime

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
ATTEMPTS = 4
BASE_SECONDS = 1.0
MAX_WAIT_SECONDS = 30.0


def retry_after(value: str | None, now: float) -> float | None:
    """`Retry-After` as seconds from now (delta-seconds or HTTP-date), or None when absent/invalid."""
    if not value:
        return None
    text = value.strip()
    if text.isdigit():
        return float(text)
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    return max(0.0, moment.timestamp() - now)


def wait_before(
    attempt: int, status: int, header: str | None, now: float, deadline: float, rng=random
) -> float | None:
    """Seconds to wait before attempt `attempt + 1`, or None to give up (not retryable, out of tries
    or out of time)."""
    if status not in RETRY_STATUSES or attempt + 1 >= ATTEMPTS:
        return None
    told = retry_after(header, now)
    wait = told if told is not None else BASE_SECONDS * (2**attempt) * (0.5 + rng.random())
    wait = min(wait, MAX_WAIT_SECONDS)
    if now + wait >= deadline:
        return None
    return wait
