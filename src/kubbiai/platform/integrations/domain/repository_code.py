"""Reading a repository through the code host's API when no task workspace can be opened
(docs/task-workspaces.md): the same answers as the workspace server's read, glob and grep, within
the API's limits (one request per file, code search on the default branch only, literal terms)."""

from __future__ import annotations

import fnmatch
import posixpath
import re

READ_LINES = 2000
FILE_BYTES = 1_000_000  # the contents API's own limit
LIST_LIMIT = 500
MATCH_LIMIT = 100
SKIPPED = ("node_modules/", ".git/", ".venv/", "__pycache__/")
_SHA = re.compile(r"[0-9a-f]{40}")


def is_sha(ref: str | None) -> bool:
    return bool(ref) and bool(_SHA.fullmatch(ref))


def clean_path(raw) -> str | None:
    """A path from the repository root, or None when it would leave it."""
    if not isinstance(raw, str) or len(raw) > 1000 or "\x00" in raw:
        return None
    path = posixpath.normpath(raw.strip().lstrip("/"))
    if path in (".", "") or path == ".." or path.startswith("../"):
        return "" if path in (".", "") else None
    return path


def glob_regex(pattern: str) -> re.Pattern | None:
    """`**` crosses directories, `*` and `?` do not (the workspace server's rules)."""
    if not isinstance(pattern, str) or not pattern or len(pattern) > 500:
        return None
    pattern = pattern.removeprefix("./")
    out, i = ["^"], 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*" and pattern[i + 1 : i + 2] == "*":
            i += 1
            if pattern[i + 1 : i + 2] == "/":
                i += 1
                out.append("(?:.*/)?")
            else:
                out.append(".*")
        elif c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    out.append("$")
    return re.compile("".join(out))


def find(paths: list[str], pattern: str) -> dict:
    match = glob_regex(pattern)
    if match is None:
        return {"ok": False, "error": "invalid_pattern"}
    found = sorted(p for p in paths if match.match(p) and not p.startswith(SKIPPED))
    return {"ok": True, "paths": found[:LIST_LIMIT], "truncated": len(found) > LIST_LIMIT}


def page(text: str, offset, limit) -> dict:
    """Lines `offset` (1-based) to `offset + limit - 1`, like the workspace server's read."""
    if "\x00" in text:
        return {"ok": False, "error": "binary_file"}
    lines = text.splitlines(keepends=True)
    start = max(1, offset if isinstance(offset, int) else 1) - 1
    count = min(READ_LINES, max(1, limit if isinstance(limit, int) else READ_LINES))
    end = min(start + count, len(lines))
    return {
        "ok": True,
        "content": "".join(lines[start:end]) if start < len(lines) else "",
        "total_lines": len(lines),
        "truncated": end < len(lines),
    }


def search_term(pattern: str) -> str | None:
    """Code search takes words, not regular expressions: the longest literal run of the pattern."""
    if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > 1000:
        return None
    runs = re.split(r"\\[a-zA-Z]|[\\^$.|?*+()\[\]{}]", pattern)
    best = max((r.strip() for r in runs), key=len, default="")
    return best[:128] if len(best) >= 2 else None


def in_scope(path: str, directory: str | None, only: str | None) -> bool:
    if directory and not (path == directory or path.startswith(directory.rstrip("/") + "/")):
        return False
    return not only or fnmatch.fnmatch(posixpath.basename(path), only) or fnmatch.fnmatch(path, only)


def matches(items: list[dict], pattern: str, directory: str | None, only: str | None) -> dict:
    """Search results as the workspace server's grep answers them: one row per matching fragment
    line (line numbers are unknown through the API)."""
    try:
        regex = re.compile(pattern)
    except re.error:
        regex = None
    found: list[dict] = []
    for item in items:
        path = item.get("path") or ""
        if not in_scope(path, directory, only):
            continue
        lines = [
            line.strip()
            for match in item.get("text_matches") or []
            for line in (match.get("fragment") or "").splitlines()
            if line.strip() and (regex is None or regex.search(line))
        ]
        found.extend({"path": path, "line": None, "text": line[:300]} for line in lines[:5] or [""])
    return {"ok": True, "matches": found[:MATCH_LIMIT], "truncated": len(found) > MATCH_LIMIT}
