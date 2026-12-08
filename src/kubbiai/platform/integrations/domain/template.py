"""The connector manifests' interpolation (ADR 0009): `${root.path|filter}` and nothing else.

Airbyte uses sandboxed Jinja and the Sentinel CCP fixed placeholders; Jinja's sandbox has had breakouts
and evaluates expressions, so ours only resolves names and a closed list of filters:
- each manifest section allows its own roots (`secrets` only in `auth`, `record` only in `mapping`);
- a placeholder that is the whole value keeps its type (a list stays a list in a JSON body);
- errors name the placeholder, never its value (secrets never reach a log or a message).
Paths read flat keys with dots (Elastic's `kibana.alert.uuid`) as well as nested objects.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

TOKEN = re.compile(r"\$\{([a-z_]+)((?:\.[^|}]+)?)((?:\|[a-z0-9_]+)*)\}")


class TemplateError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def pick(obj, dotted: str):
    """`a.b.c` from nested objects, flat keys with dots, or a mix (the longest key that exists wins)."""
    if not dotted:
        return obj
    parts = dotted.split(".")
    i = 0
    while i < len(parts):
        if isinstance(obj, list) and parts[i].isdigit():
            index = int(parts[i])
            obj, i = (obj[index] if index < len(obj) else None), i + 1
            continue
        if not isinstance(obj, dict):
            return None
        for j in range(len(parts), i, -1):
            key = ".".join(parts[i:j])
            if key in obj:
                obj, i = obj[key], j
                break
        else:
            return None
    return obj


# Dates ----------------------------------------------------------------------------------------

FRACTION = re.compile(r"\.(\d+)")


def parse_time(value) -> float | None:
    """RFC 3339 with up to nanoseconds (the Falcon sends 9 digits), or epoch seconds/milliseconds."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value) / (1000 if value > 1e11 else 1)
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00").replace("z", "+00:00")
    text = FRACTION.sub(lambda m: "." + m[1][:6].ljust(6, "0"), text, count=1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


def rfc3339(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# Filters ---------------------------------------------------------------------------------------


def _rfc3339(value):
    moment = parse_time(value)
    if moment is None:
        raise TemplateError("filter_rfc3339")
    return rfc3339(moment)


def _fql_str(value):
    # FQL strings are single-quoted: escape the backslash and the quote (no filter injection).
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _epoch_ms(value):
    moment = parse_time(value)
    if moment is None:
        raise TemplateError("filter_epoch_ms")
    return int(moment * 1000)


FILTERS = {
    "rfc3339": _rfc3339,
    "fql_str": _fql_str,
    "epoch_ms": _epoch_ms,
    "json": lambda value: json.dumps(value, ensure_ascii=False),
    "lower": lambda value: str(value).lower(),
    # A value inside an XML command (PAN-OS `cmd=<show>…</show>`): no markup injection.
    "xml": lambda value: (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    ),
}


# Rendering --------------------------------------------------------------------------------------


def _resolve(match, context: dict, roots: frozenset):
    root, rest, filters = match[1], match[2], match[3]
    name = root + rest
    if root not in roots:
        raise TemplateError(f"root_not_allowed:{root}")
    if root not in context:
        raise TemplateError(f"missing:{name}")
    value = pick(context[root], rest[1:]) if rest else context[root]
    if value is None:
        raise TemplateError(f"missing:{name}")
    for item in filter(None, filters.split("|")):
        if item not in FILTERS:
            raise TemplateError(f"unknown_filter:{item}")
        value = FILTERS[item](value)
    return value


def render(value, context: dict, roots) -> object:
    """Renders strings, lists and objects (keys are never templated)."""
    allowed = frozenset(roots)
    if isinstance(value, dict):
        return {k: render(v, context, allowed) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, context, allowed) for v in value]
    if not isinstance(value, str) or "${" not in value:
        return value
    whole = TOKEN.fullmatch(value)
    if whole:
        return _resolve(whole, context, allowed)

    def text(match):
        resolved = _resolve(match, context, allowed)
        if isinstance(resolved, dict | list) or isinstance(resolved, bool):
            raise TemplateError(f"not_text:{match[1]}{match[2]}")
        return str(resolved)

    rendered = TOKEN.sub(text, value)
    if "${" in rendered:
        raise TemplateError("malformed_placeholder")
    return rendered


def placeholders(value) -> set[str]:
    """The roots a manifest value refers to (to check each section only uses its own)."""
    if isinstance(value, dict):
        return set().union(*(placeholders(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(placeholders(v) for v in value)) if value else set()
    if isinstance(value, str):
        return {m[1] for m in TOKEN.finditer(value)}
    return set()
