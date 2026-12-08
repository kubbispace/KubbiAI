"""What a finished item turn may teach (docs/memory.md): the summary the memory proposals read.

Only turns with a signal go to the model — people corrected or asked something, a reviewer asked
for changes, or a check failed (fixed or not) or did not finish — so a quiet turn costs no tokens.
A turn that failed on its own (invalid output, the model or the code host unavailable) teaches
nothing about the work. Tool output never goes in: it is untrusted and the proposals must not copy it.
"""

from __future__ import annotations

PART_CHARS = 1500
TURN_CHARS = 8000
KINDS = {"refinement": "specification", "execution": "plan", "reply": "answer", "implementation": "code"}


def _cut(text: str, limit: int = PART_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _checks(rounds: list[list[dict]]) -> list[str]:
    """One line per check: its outcome in each round, the exit code and how long it took."""
    by_name: dict[str, list[dict]] = {}
    for results in rounds:
        for result in results:
            by_name.setdefault(result["name"], []).append(result)
    lines = []
    for name, runs in by_name.items():
        outcomes = [
            "did not finish" if r.get("unfinished") else "passed" if r.get("passed") else "failed"
            for r in runs
        ]
        last = runs[-1]
        took = f", {last['seconds']} s" if last.get("seconds") is not None else ""
        lines.append(f"- {name}: {' → '.join(outcomes)} (exit {last.get('exit_code')}{took})")
    return lines


def signal(material: dict, rounds: list[list[dict]]) -> bool:
    """Whether the turn may have taught something worth a model call."""
    if material.get("messages") or material.get("review"):
        return True
    return any(not r.get("passed") for results in rounds for r in results)


def digest(material: dict, status: str, error: str | None, note: str, rounds: list[list[dict]]) -> str:
    """The turn in a few sections, bounded (TURN_CHARS)."""
    kind = KINDS.get(material.get("kind") or "", material.get("kind") or "turn")
    parts = [
        f"Item {material.get('key')}: {_cut(material.get('title') or '', 200)}",
        f"Turn: {kind} · repository: {material.get('repo') or '-'} · outcome: {status}"
        + (f" ({error})" if error else ""),
    ]
    if material.get("messages"):
        parts.append(
            "What people wrote to this turn:\n"
            + "\n".join(f"- {m['author']}: {_cut(m['text'], 600)}" for m in material["messages"][:10])
        )
    if material.get("review"):
        parts.append("Review that asked for changes:\n" + _cut(material["review"]))
    lines = _checks(rounds)
    if lines:
        parts.append("Checks the platform ran (each round):\n" + "\n".join(lines[:20]))
    if note:
        parts.append("The AI's note at the end of the turn:\n" + _cut(note))
    return _cut("\n\n".join(parts), TURN_CHARS)
