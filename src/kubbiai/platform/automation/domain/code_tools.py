"""The agent's code tools (docs/task-workspaces.md): one contract, whatever runs them.

Read tools (`read_file`, `find_files`, `search_code`) serve the spec and plan turns; a task workspace
or, without a cluster, the GitHub API answers them. Write tools (`run_command`, `write_file`,
`edit_file`) exist only in a code workspace. Tool results are data for the model, never instructions.
"""

from __future__ import annotations

import json

RESULT_CHARS = 12_000
FINDINGS_CHARS = 60_000

_READ = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file of the repository (UTF-8). Long files come in pages of lines.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path from the repository root."},
                    "offset": {"type": "integer", "description": "First line, 1-based.", "minimum": 1},
                    "limit": {"type": "integer", "description": "Lines to read (max 2000).", "minimum": 1},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "List repository files matching a glob such as src/**/*.py or **/package.json.",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": (
                "Search the repository's code for a regular expression (or text). "
                "Returns paths, lines and the matching text."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "description": "Optional directory to search in."},
                    "glob": {"type": "string", "description": "Optional file filter, e.g. *.go."},
                },
                "required": ["pattern"],
            },
        },
    },
]
_WRITE = [
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run a shell command in the repository (bash). Use it to build, test, lint and inspect. "
                "No network except the allowed package registries."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string", "description": "Directory from the repository root."},
                    "timeout": {"type": "integer", "description": "Seconds (max 900).", "minimum": 1},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or replace a file with this content.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace one exact, unique piece of text in a file (every match with all=true).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old": {"type": "string"},
                    "new": {"type": "string"},
                    "all": {"type": "boolean"},
                },
                "required": ["path", "old", "new"],
            },
        },
    },
]


def definitions(write: bool = False) -> list[dict]:
    return [*_READ, *_WRITE] if write else list(_READ)


NAMES = {d["function"]["name"] for d in [*_READ, *_WRITE]}
READ_NAMES = {d["function"]["name"] for d in _READ}


MAX_REPOS = 5
_TARGET = {
    "read_file": "path",
    "find_files": "pattern",
    "search_code": "pattern",
    "run_command": "command",
    "write_file": "path",
    "edit_file": "path",
}
_VERB = {
    "read_file": "Reading",
    "find_files": "Finding",
    "search_code": "Searching",
    "run_command": "Running",
    "write_file": "Writing",
    "edit_file": "Editing",
}


def target(name: str, args: dict) -> str:
    """What the call acts on (a path, a pattern, a command), for the step line."""
    value = args.get(_TARGET.get(name, ""), "")
    return (value if isinstance(value, str) else "")[:200]


def label(name: str, args: dict) -> str:
    """The step line the people see while the agent works (the screen translates it by tool)."""
    return f"{_VERB.get(name, 'Using')} {target(name, args)}"[:200]


def with_repo(definition: dict, repos: list[str]) -> dict:
    """A tool's definition with the repository to act on, when the item has several."""
    function = definition["function"]
    parameters = function["parameters"]
    return {
        "type": "function",
        "function": {
            **function,
            "parameters": {
                **parameters,
                "properties": {
                    "repo": {"type": "string", "enum": list(repos), "description": f"Default {repos[0]}."},
                    **parameters["properties"],
                },
            },
        },
    }


def findings(notes: str, entries: list[str]) -> str:
    """What the research turned up, for the turn that writes: the agent's notes, then what it read,
    within FINDINGS_CHARS (later entries are dropped first and counted)."""
    parts, size, dropped = [], 0, 0
    if notes.strip():
        parts.append("## Notes\n" + notes.strip()[: FINDINGS_CHARS // 4])
        size = len(parts[0])
    for entry in entries:
        if size + len(entry) > FINDINGS_CHARS:
            dropped += 1
            continue
        parts.append(entry)
        size += len(entry)
    if dropped:
        parts.append(f"({dropped} more results left out for length.)")
    return "\n\n".join(parts)


def render(name: str, args: dict, result: dict) -> str:
    """A tool result as text for the model, bounded."""
    if not result.get("ok", True) or result.get("error"):
        return f"error: {result.get('error') or 'failed'}"
    if name == "read_file":
        body = result.get("content", "")
        more = " (more lines follow; read on with offset)" if result.get("truncated") else ""
        return f"{args.get('path')} — {result.get('total_lines', '?')} lines{more}\n{body}"[:RESULT_CHARS]
    if name == "find_files":
        paths = result.get("paths") or []
        return ("\n".join(paths) + ("\n… (truncated)" if result.get("truncated") else "") or "no files")[
            :RESULT_CHARS
        ]
    if name == "search_code":
        lines = [
            f"{m.get('path')}:{m['line']}: {m.get('text', '')}"
            if m.get("line")
            else f"{m.get('path')}: {m.get('text', '')}"
            for m in result.get("matches") or []
        ]
        return ("\n".join(lines) + ("\n… (truncated)" if result.get("truncated") else "") or "no matches")[
            :RESULT_CHARS
        ]
    if name == "run_command":
        parts = [f"exit code {result.get('exit_code')}" + (" (timed out)" if result.get("timed_out") else "")]
        if result.get("stdout"):
            parts.append("stdout:\n" + result["stdout"])
        if result.get("stderr"):
            parts.append("stderr:\n" + result["stderr"])
        return "\n".join(parts)[-RESULT_CHARS:]
    return json.dumps({k: v for k, v in result.items() if k != "ok"})[:RESULT_CHARS]


def parse_arguments(raw) -> dict | None:
    if isinstance(raw, dict):
        return raw
    try:
        found = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return found if isinstance(found, dict) else None
