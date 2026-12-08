"""Literal and regular-expression search inside sections (`knowledge.grep`): for identifiers, error
codes and exact phrases that ranking would blur. Patterns are short and screened for catastrophic
backtracking; lines are capped."""

from __future__ import annotations

import re

from kubbiai.platform.knowledge.domain.ranking import plain
from kubbiai.platform.shared.domain.errors import Invalid

MAX_PATTERN = 200
MAX_LINE = 1000
# Nested quantifiers such as (a+)+ or (\w*)* and back references: the shapes that explode.
_NESTED = re.compile(r"\((?:[^()\\]|\\.)*[*+](?:[^()\\]|\\.)*\)\s*[*+{]")
_BACKREF = re.compile(r"\\[1-9]|\(\?P=")


def matcher(pattern: str, regex: bool):
    """A function line → bool. Literal search ignores case and accents."""
    if not pattern.strip() or len(pattern) > MAX_PATTERN:
        raise Invalid("invalid_pattern")
    if not regex:
        needle = plain(pattern)
        return lambda line: needle in plain(line[:MAX_LINE])
    if _NESTED.search(pattern) or _BACKREF.search(pattern):
        raise Invalid("pattern_not_allowed")
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        raise Invalid("invalid_pattern") from None
    return lambda line: compiled.search(line[:MAX_LINE]) is not None


def matching_lines(text: str, test) -> list[tuple[int, str]]:
    return [(number, line.strip()) for number, line in enumerate(text.splitlines(), start=1) if test(line)]
