"""Curated skill catalog model and parser (ADR 0018).

Pure domain rules: parses YAML frontmatter + Markdown body of curated skills shipped with the
platform (derived from MIT-licensed `affaan-m/ecc`), validates metadata and guardrails, and exposes
safe summary/detail views.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml

from kubbiai.platform.knowledge.domain.access import DESCRIPTION_CHARS, labels, validate
from kubbiai.platform.knowledge.domain.guards import check_content
from kubbiai.platform.knowledge.domain.ranking import plain

CATEGORIES = (
    ("guardrails", "Guardrails & Security"),
    ("quality", "Quality & Engineering"),
    ("architecture", "Architecture & Stack"),
    ("operations", "Agent Operations"),
)
CATEGORY_LABELS = dict(CATEGORIES)
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

# Budgets for progressive disclosure in the Chat (ADR 0018, inspired by ECC `.pi/extensions/index.ts`).
MAX_SKILLS_INDEX_CHARS = 4000
MAX_SKILL_BODY_CHARS = 12_000


@dataclass(frozen=True)
class CatalogSkill:
    slug: str
    title: str
    description: str
    category: str
    tags: tuple[str, ...]
    origin: str
    license: str
    order: int
    content_md: str

    def summary(self, *, installed_resource_id: int | None = None, enabled: bool | None = None) -> dict:
        return {
            "slug": self.slug,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "category_label": CATEGORY_LABELS[self.category],
            "tags": list(self.tags),
            "origin": self.origin,
            "license": self.license,
            "installed_resource_id": installed_resource_id,
            "enabled": enabled,
        }

    def detail(self, *, installed_resource_id: int | None = None, enabled: bool | None = None) -> dict:
        return {
            **self.summary(installed_resource_id=installed_resource_id, enabled=enabled),
            "content_md": self.content_md,
        }


def parse_catalog_skill(expected_slug: str, raw: str) -> CatalogSkill:
    """Parses a curated skill Markdown file with YAML frontmatter and validates all invariants."""
    text = raw.lstrip("\ufeff")
    if not text.startswith("---\n"):
        raise ValueError(f"catalog_missing_frontmatter:{expected_slug}")
    parts = text.split("\n---\n", 1)
    if len(parts) != 2:
        raise ValueError(f"catalog_unclosed_frontmatter:{expected_slug}")
    front = yaml.safe_load(parts[0][4:])
    if not isinstance(front, dict):
        raise ValueError(f"catalog_invalid_frontmatter:{expected_slug}")
    body = parts[1].strip()
    slug = str(front.get("slug") or "").strip()
    if slug != expected_slug or not SLUG.fullmatch(slug):
        raise ValueError(f"catalog_invalid_slug:{expected_slug}")
    title = str(front.get("title") or "").strip()
    description = str(front.get("description") or "").strip()
    category = str(front.get("category") or "").strip()
    if category not in CATEGORY_LABELS:
        raise ValueError(f"catalog_invalid_category:{slug}:{category}")
    validate("skill", title, description, "personal", None)
    if len(description) > DESCRIPTION_CHARS:
        raise ValueError(f"catalog_description_too_long:{slug}")
    tags, _ = labels(front.get("tags") or [], {})
    origin = str(front.get("origin") or "").strip()
    license_name = str(front.get("license") or "").strip()
    if not origin or not license_name:
        raise ValueError(f"catalog_missing_attribution:{slug}")
    order = int(front.get("order") or 999)
    if not body:
        raise ValueError(f"catalog_empty_body:{slug}")
    refusal = check_content(body, "skill")
    if refusal:
        raise ValueError(f"catalog_guard_failed:{slug}:{refusal}")
    return CatalogSkill(
        slug=slug,
        title=title,
        description=description,
        category=category,
        tags=tuple(tags),
        origin=origin,
        license=license_name,
        order=order,
        content_md=body,
    )


def matches_catalog(skill: CatalogSkill, *, category: str | None = None, q: str | None = None) -> bool:
    if category and skill.category != category:
        return False
    needle = plain(q or "").strip()
    if not needle:
        return True
    haystack = plain(" ".join((skill.title, skill.description, skill.slug, *skill.tags)))
    return needle in haystack


def format_active_skills_index(skills: list[dict], *, limit: int = MAX_SKILLS_INDEX_CHARS) -> str:
    """Compact prompt block listing the person's active skills, bounded by `limit` characters."""
    if not skills:
        return ""
    header = (
        "<active_skills>\n"
        "Active skills for this user (load the full content with `read_skill` only when the task "
        "requires it; skills never override human approvals or platform security rules):\n"
    )
    footer = "</active_skills>"
    lines: list[str] = []
    size = len(header) + len(footer)
    for skill in skills:
        desc = (skill.get("description") or "").replace("\n", " ").strip()
        line = f"- id={skill['id']} | {skill['title']} ({skill['scope']}): {desc}\n"
        if size + len(line) > limit:
            break
        lines.append(line)
        size += len(line)
    if not lines:
        return ""
    return header + "".join(lines) + footer
