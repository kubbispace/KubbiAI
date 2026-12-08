"""Curated skills shipped with the platform (`knowledge/catalog/*.md`), parsed and checked at import.

Any broken frontmatter, unknown category, secret or guardrail violation stops startup immediately.
"""

from __future__ import annotations

from pathlib import Path

from kubbiai.platform.knowledge.domain.skill_catalog import CatalogSkill, parse_catalog_skill

FOLDER = Path(__file__).resolve().parents[1] / "catalog"


def load(folder: Path = FOLDER) -> dict[str, CatalogSkill]:
    found: list[CatalogSkill] = []
    for path in sorted(folder.glob("*.md")):
        skill = parse_catalog_skill(path.stem, path.read_text(encoding="utf-8"))
        found.append(skill)
    found.sort(key=lambda item: (item.order, item.title.lower()))
    return {item.slug: item for item in found}


SKILL_CATALOG = load()
