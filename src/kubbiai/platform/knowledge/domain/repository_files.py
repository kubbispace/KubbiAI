"""Knowledge kept in repositories: `.agents/skills/**/SKILL.md` (frontmatter `name` and
`description` plus the skill's `references/`), `.github/instructions/*.md` and `AGENTS.md`."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

MAX_FILES = 200
MAX_FILE_BYTES = 256 * 1024
_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


def wanted(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if path == "AGENTS.md":
        return True
    if len(parts) == 3 and parts[:2] == (".github", "instructions") and path.endswith(".md"):
        return True
    return len(parts) >= 3 and parts[:2] == (".agents", "skills") and path.endswith(".md")


def frontmatter(text: str) -> tuple[dict, str]:
    """Simple `key: value` frontmatter (no YAML objects needed for name and description)."""
    found = _FRONTMATTER.match(text)
    if not found:
        return {}, text
    fields = {}
    for line in found[1].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, text[found.end() :]


def knowledge_items(files: dict[str, str]) -> list[dict]:
    """Resources of one commit: one skill per SKILL.md (with its references), one instruction per
    instructions file and per AGENTS.md. Keys are repository paths."""
    items = []
    for path in sorted(files):
        parts = PurePosixPath(path).parts
        if parts[:2] == (".agents", "skills") and parts[-1] == "SKILL.md":
            folder = PurePosixPath(path).parent
            fields, body = frontmatter(files[path])
            name = fields.get("name") or folder.name
            references = [
                (p, files[p])
                for p in sorted(files)
                if PurePosixPath(p).parent == folder / "references" and p.endswith(".md")
            ]
            content = f"# {name}\n\n{body.strip()}\n"
            for reference, text in references:
                content += f"\n## Referência: {PurePosixPath(reference).name}\n\n{text.strip()}\n"
            items.append(
                {
                    "path": path,
                    "kind": "skill",
                    "title": name,
                    "description": (fields.get("description") or name)[:300],
                    "content": content,
                }
            )
        elif path == "AGENTS.md" or parts[:2] == (".github", "instructions"):
            name = "AGENTS.md" if path == "AGENTS.md" else PurePosixPath(path).name.removesuffix(".md")
            fields, body = frontmatter(files[path])
            items.append(
                {
                    "path": path,
                    "kind": "instruction",
                    "title": name,
                    "description": (fields.get("description") or f"Instruções de {path}")[:300],
                    "content": body if body.lstrip().startswith("#") else f"# {name}\n\n{body}",
                }
            )
    return items
