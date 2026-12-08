"""Structured mentions in comments: `@[Nome](subject)`, inserted by the autocomplete. A display
name is never resolved to a person; only the subject inside the token counts."""

from __future__ import annotations

import re

MENTION = re.compile(r"@\[([^\]\n]{1,100})\]\(([A-Za-z0-9:._@+-]{1,256})\)")
MAX_MENTIONS = 20


def mentions(body: str) -> list[str]:
    return list(dict.fromkeys(m.group(2) for m in MENTION.finditer(body)))[:MAX_MENTIONS]
