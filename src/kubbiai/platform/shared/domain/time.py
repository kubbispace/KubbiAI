"""API timestamps."""

from __future__ import annotations

from datetime import UTC, datetime


def iso(value: float | None) -> str | None:
    """ISO 8601 in UTC, or None."""
    return (
        datetime.fromtimestamp(value, UTC).isoformat().replace("+00:00", "Z") if value is not None else None
    )
