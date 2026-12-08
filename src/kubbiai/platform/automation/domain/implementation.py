"""The AI writing an approved plan's code (docs/task-workspaces.md): the branch, what the agent is
told about the environment, the checks it must pass, and the commit and pull request text."""

from __future__ import annotations

import json
import re

BRANCH_PREFIX = "kubbi/"
# The agent's loop: model rounds and tool calls at most, and the rounds to fix failed checks.
ROUNDS = 40
CALLS = 150
FIX_ROUNDS = 2
# Older tool results shrink to this many characters so a long session fits the model's context.
KEEP_RESULTS = 12
ELIDED_CHARS = 400
CHECKS = 5
CHECK_SECONDS = 900
CHECK_OUTPUT = 3_000


def branch_for(key: str) -> str:
    """`kubbi/<card-key>`: the only branches the AI pushes to (never default or protected ones)."""
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", key).strip("-.")[:80] or "item"
    return BRANCH_PREFIX + clean


def plan_version(run_input: str | None) -> int | None:
    try:
        data = json.loads(run_input or "")
    except ValueError:
        return None
    version = data.get("plan_version") if isinstance(data, dict) else None
    return version if isinstance(version, int) and not isinstance(version, bool) else None


def review(run_input: str | None) -> str | None:
    """The review that asked for changes on the AI's pull request (a follow-up turn)."""
    try:
        data = json.loads(run_input or "")
    except ValueError:
        return None
    text = data.get("review") if isinstance(data, dict) else None
    return text[:4000] if isinstance(text, str) and text.strip() else None


def checks_to_run(env: dict) -> list[dict]:
    """Declared checks first; without any, the inferred ones (never a CI workflow's steps, which may
    need CI-only secrets and services)."""
    declared = [c for c in env.get("checks") or [] if isinstance(c, dict) and c.get("run")]
    if declared:
        return declared[:CHECKS]
    inferred = [
        h
        for h in env.get("hints") or []
        if isinstance(h, dict) and h.get("run") and not str(h.get("source", "")).startswith(".github/")
    ]
    return inferred[:CHECKS]


def environment_note(env: dict, checks: list[dict]) -> str:
    """What the agent is told about the checkout it works in."""
    lines = []
    tools = env.get("tools") or {}
    if tools:
        lines.append(
            "Toolchain: " + ", ".join(f"{name} {spec.get('version')}" for name, spec in sorted(tools.items()))
        )
    if checks:
        lines.append("Checks the platform runs after you finish (they must pass):")
        lines += [f"- {c.get('name') or c['run']}: `{c['run']}`" for c in checks]
    hints = [h for h in env.get("hints") or [] if h not in checks]
    if hints:
        lines.append("Other commands the repository uses (CI steps may need services you do not have):")
        lines += [f"- `{h['run']}` ({h.get('source', '')})" for h in hints[:8]]
    return "\n".join(lines)


# Exit codes of a command stopped from outside: timeout(1), SIGKILL (also the OOM killer), SIGTERM.
STOPPED_EXITS = (124, 137, 143)


def unfinished(result: dict) -> bool:
    """A check that did not finish (its time ran out or it was killed): the environment's problem,
    not the code's. Sending the agent to "fix the code" makes it chase the test infrastructure."""
    return bool(result.get("timed_out")) or result.get("exit_code") in STOPPED_EXITS


def failures(results: list[dict]) -> str:
    parts = [
        f"## {r['name']} — `{r['run']}` exited {r.get('exit_code')}\n{r.get('output', '')}"
        for r in results
        if not r["passed"]
    ]
    return "\n\n".join(parts)


def commit_message(key: str, title: str, version: int, approved_by: str | None) -> str:
    subject = f"feat({key}): {title}".strip()
    subject = subject if len(subject) <= 72 else subject[:71].rstrip() + "…"
    who = f", approved by {approved_by}" if approved_by else ""
    return f"{subject}\n\nWritten by the KubbiAI agent from plan v{version}{who}."


def pull_request_body(spec: str | None, version: int, approved_by: str | None, summary: str, results) -> str:
    lines = [
        f"Written by the KubbiAI agent from plan v{version}"
        + (f", approved by {approved_by}." if approved_by else "."),
        "",
        "## Summary",
        "",
        summary.strip() or "_No summary._",
    ]
    if results:
        lines += [
            "",
            "## Checks run in the task workspace",
            "",
            "| Check | Command | Result |",
            "|---|---|---|",
        ]
        for r in results:
            if r["passed"]:
                outcome = "pass"
            elif r.get("unfinished"):
                outcome = f"did not finish (exit {r.get('exit_code')})"
            else:
                outcome = f"fail (exit {r.get('exit_code')})"
            lines.append(f"| {r['name']} | `{r['run']}` | {outcome} |")
    if spec:
        lines += ["", "<details><summary>Spec</summary>", "", spec.strip(), "", "</details>"]
    return "\n".join(lines)[:60_000]


def compact(messages: list[dict]) -> None:
    """Tool results older than the last KEEP_RESULTS shrink in place (the model saw them already)."""
    tools = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    for index in tools[:-KEEP_RESULTS]:
        content = messages[index]["content"]
        if len(content) > ELIDED_CHARS:
            messages[index] = {
                **messages[index],
                "content": content[:ELIDED_CHARS] + "\n… (older result shortened)",
            }


def demo_change(key: str, plan: str | None) -> tuple[str, str]:
    """The demo model's change: a notes file listing the plan's tasks (no real code is guessed)."""
    tasks = []
    section = False
    for line in (plan or "").splitlines():
        if line.startswith("## "):
            section = line.strip().lower() == "## tasks"
            continue
        if section and line.strip():
            tasks.append(line.rstrip())
    body = "\n".join(tasks) or "- (the plan has no tasks section)"
    return f"docs/implementation/{key}.md", f"# {key}: implementation notes\n\n{body}\n"
