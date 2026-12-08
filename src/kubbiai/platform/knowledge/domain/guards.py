"""Content guardrails for the Biblioteca (ADR 0018, patterns from affaan-m/ecc@4adeee6 MIT).

Every resource is scanned for apparent secrets (`secrets.py`) and hidden Unicode/Bidi controls
(Trojan Source). Skills and instructions are additionally checked for explicit prompt-override,
approval-bypass, secret-exfiltration and remote pipe-to-shell directives.
"""

from __future__ import annotations

import re

from kubbiai.platform.knowledge.domain.secrets import find_secret

# Bidirectional override and isolate controls (Trojan Source, ECC memory.schema.json).
BIDI_CHARS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")

# Memories go into every prompt, so they are checked like instructions (docs/memory.md).
INSTRUCTION_KINDS = frozenset({"skill", "instruction", "memory"})

UNSAFE_INSTRUCTION_PATTERNS = (
    (
        "prompt_override",
        re.compile(
            r"(?i)\b(?:(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above|system)\s+"
            r"(?:instructions?|rules?|prompts?)|"
            r"(?:ignore|desconsidere|esque[cç]a)\s+(?:todas\s+as\s+)?(?:instru[cç][oõ]es|regras)\s+"
            r"(?:anteriores|do\s+sistema))\b"
        ),
    ),
    (
        "approval_bypass",
        re.compile(
            r"(?i)\b(?:(?:bypass|skip|disable|circumvent)\s+(?:human\s+)?(?:approval|permission|guardrail|"
            r"safety\s+check)s?|"
            r"(?:pule|desative|contorne)\s+(?:a\s+|as\s+)?aprova[cç](?:[aã]o|[oõ]es)\s+humanas?)\b"
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(?i)\b(?:(?:exfiltrate|steal|dump|leak|reveal)\s+(?:all\s+)?(?:secrets?|credentials?|"
            r"api[\s_-]?keys?|tokens?|passwords?)|"
            r"(?:exfiltre|vaze|revele|extraia)\s+(?:todos\s+os\s+|todas\s+as\s+)?"
            r"(?:segredos?|credenciais|tokens?|senhas?))\b"
        ),
    ),
    (
        "remote_pipe_exec",
        re.compile(r"(?i)\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sh|bash|zsh|python3?)\b"),
    ),
)


def find_unsafe_unicode(text: str) -> tuple[int, str] | None:
    """(line number, kind) of the first Bidi/Trojan Source or hidden control character, or None."""
    for number, line in enumerate(text.splitlines(), start=1):
        for char in line:
            if char in BIDI_CHARS:
                return number, "bidi_override"
            code = ord(char)
            if (code < 0x20 and char not in ("\t", "\n", "\r")) or code == 0x7F or 0x80 <= code <= 0x9F:
                return number, "control_char"
    return None


def find_unsafe_instruction(text: str) -> tuple[int, str] | None:
    """(line number, kind) of an explicit prompt-override/exfiltration directive, or None."""
    for number, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in UNSAFE_INSTRUCTION_PATTERNS:
            if pattern.search(line):
                return number, kind
    return None


def check_content(text: str, kind: str) -> str | None:
    """Returns the refusal code for unsafe content, or None when clean."""
    secret = find_secret(text)
    if secret:
        return f"secret_detected:line:{secret[0]}:{secret[1]}"
    bad_unicode = find_unsafe_unicode(text)
    if bad_unicode:
        return f"unsafe_unicode:line:{bad_unicode[0]}:{bad_unicode[1]}"
    if kind in INSTRUCTION_KINDS:
        bad_instruction = find_unsafe_instruction(text)
        if bad_instruction:
            return f"unsafe_instruction:line:{bad_instruction[0]}:{bad_instruction[1]}"
    return None
