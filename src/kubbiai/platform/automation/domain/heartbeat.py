"""Heartbeat outcome and its notices (ADR 0017).

The first line of the output says `STATUS: ok|warn|crit`, followed by `repetido` when the agent
found nothing new since the last notice it was shown (`<ultimo_aviso>`).

Notices follow alerting systems (Prometheus Alertmanager: notify when an alert starts or changes,
repeat while it keeps firing every `repeat_interval`, 4 h by default, and say when it resolves)
and the "already reported" memory of always-on agents: the platform remembers the last notice,
shows it to the next run, and pages again only when something changed.
"""

from __future__ import annotations

import re

STATUS_LINE = re.compile(r"^\s*STATUS:\s*(ok|warn|crit)\b(.*)$", re.I)
INTERVAL_RANGE = (5, 1440)
# How long the same open notice waits before it is sent again, in minutes.
REPEAT_RANGE = (60, 10080)
DEFAULT_REPEAT = 240
# What the platform keeps of the last notice (and shows to the next run).
NOTICE_CHARS = 2000
FIRING = ("warn", "crit")


def read(text: str) -> tuple[str, bool]:
    """(status, repeated) from the first non-empty line: ok, warn or crit (anything else is an
    error), and whether the agent marked it `repetido`."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    found = STATUS_LINE.match(first)
    if not found:
        return "error", False
    return found[1].lower(), "repetido" in found[2].lower()


def status_of(text: str) -> str:
    return read(text)[0]


def alerts(status: str) -> bool:
    """Warn and crit are open problems; ok and error are not."""
    return status in FIRING


def notice(
    last: str | None,
    last_at: float | None,
    outcome: str,
    repeated: bool,
    now: float,
    repeat_minutes: int | None,
) -> str | None:
    """What the creator hears after a run: `novo`, `mudou`, `continua`, `normalizou` or nothing.
    An error says nothing and leaves the last notice as it was."""
    if outcome == "ok":
        return "normalizou" if last in FIRING else None
    if outcome not in FIRING:
        return None
    if last not in FIRING:
        return "novo"
    if last != outcome:
        return "mudou"
    if not repeated:
        # Same status, but the agent found something it had not reported.
        return "novo"
    waited = now - (last_at or 0)
    return "continua" if waited >= (repeat_minutes or DEFAULT_REPEAT) * 60 else None


def title(name: str, kind: str, outcome: str, last: str | None) -> str:
    if kind == "normalizou":
        return f"Heartbeat {name}: normalizou"
    if kind == "mudou" and last:
        return f"Heartbeat {name}: {outcome.upper()} (era {last.upper()})"
    if kind == "continua":
        return f"Heartbeat {name}: {outcome.upper()} continua"
    return f"Heartbeat {name}: {outcome.upper()}"


def remembered(prompt: str, last: str | None, when: str | None, text: str | None) -> str:
    """The heartbeat's instruction plus the notice still open (warn or crit), as data: the agent
    marks `repetido` instead of paging again for the same thing."""
    if last not in FIRING or not text:
        return prompt
    body = text.replace("</ultimo_aviso", "</ ultimo_aviso")
    return f'{prompt}\n\n<ultimo_aviso status="{last}" em="{when or ""}">\n{body}\n</ultimo_aviso>'


def already_notified(prompt: str, text: str) -> bool:
    """For the synthetic model (demo, tests): the same report as the open notice is a repeat.
    The notice keeps only its first NOTICE_CHARS, so the report is compared on what was kept."""
    status, _ = read(text)
    body = text.split("\n", 1)[1].strip() if "\n" in text else ""
    kept = body[: NOTICE_CHARS // 2].replace("</ultimo_aviso", "</ ultimo_aviso")
    return bool(kept) and f'<ultimo_aviso status="{status}"' in prompt and kept in prompt
