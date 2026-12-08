"""Per-user skills and curated catalog use cases (ADR 0018).

Every person chooses, installs, edits and toggles their own skills (`scope = personal` for copies,
and per-user `enabled` overrides in `platform_knowledge_user_skills` so pausing a skill never
affects teammates).
"""

from __future__ import annotations

from kubbiai.platform.knowledge.application.library import MAX_PAGE, PAGE, Library, resource_view
from kubbiai.platform.knowledge.domain.access import (
    RunScope,
    allowed_actions,
    teams_of,
    visible,
    visible_to_run,
)
from kubbiai.platform.knowledge.domain.ranking import plain
from kubbiai.platform.knowledge.domain.skill_catalog import (
    CATEGORIES,
    CATEGORY_LABELS,
    MAX_SKILL_BODY_CHARS,
    CatalogSkill,
    format_active_skills_index,
    matches_catalog,
)
from kubbiai.platform.shared.application.ports import Audit, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Conflict, Invalid, NotFound

SCOPE_ORDER = {"personal": 0, "team": 1, "organization": 2}


class UserSkills:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,
        library: Library,
        catalog: dict[str, CatalogSkill],
        audit: Audit,
    ):
        self.uow, self.repo, self.library, self.catalog, self.audit = uow, repo, library, catalog, audit

    def _installed_by_slug(self, subject: str) -> dict[str, int]:
        found: dict[str, int] = {}
        for item in self.repo.resources(kind="skill", scope="personal", status="active"):
            if item["owner"] != subject:
                continue
            slug = (item.get("meta") or {}).get("catalog_id")
            if isinstance(slug, str) and slug and slug not in found:
                found[slug] = int(item["id"])
        return found

    def _skill_view(self, reader, resource: dict, states: dict[int, bool], people) -> dict:
        actions = allowed_actions(reader, resource)
        own_personal = resource["scope"] == "personal" and resource["owner"] == reader.subject
        meta = resource.get("meta") or {}
        catalog_id = meta.get("catalog_id") if isinstance(meta.get("catalog_id"), str) else None
        category = meta.get("category") if isinstance(meta.get("category"), str) else None
        return {
            **resource_view(resource, people),
            "enabled": states.get(int(resource["id"]), True),
            "editable": own_personal and "new_version" in actions,
            "archivable": own_personal and "archive" in actions,
            "promotable": own_personal and "promote" in actions,
            "catalog_id": catalog_id,
            "category": category if category in CATEGORY_LABELS else None,
            "category_label": CATEGORY_LABELS.get(category) if category else None,
        }

    # Curated catalog ---------------------------------------------------------------------

    def catalog_list(self, actor: Actor, *, category: str | None = None, q: str | None = None) -> dict:
        if category and category not in CATEGORY_LABELS:
            raise Invalid("invalid_category")
        installed = self._installed_by_slug(actor.subject)
        states = self.repo.user_skill_states(actor.subject)
        items = [
            skill.summary(
                installed_resource_id=installed.get(skill.slug),
                enabled=states.get(installed[skill.slug], True) if skill.slug in installed else None,
            )
            for skill in self.catalog.values()
            if matches_catalog(skill, category=category, q=q)
        ]
        return {
            "categories": [{"id": key, "label": label} for key, label in CATEGORIES],
            "data": items,
            "total": len(items),
        }

    def catalog_detail(self, actor: Actor, slug: str) -> dict:
        skill = self.catalog.get(slug)
        if skill is None:
            raise NotFound("catalog_skill_not_found")
        installed = self._installed_by_slug(actor.subject)
        resource_id = installed.get(skill.slug)
        states = self.repo.user_skill_states(actor.subject) if resource_id is not None else {}
        return skill.detail(
            installed_resource_id=resource_id,
            enabled=states.get(resource_id, True) if resource_id is not None else None,
        )

    def install_from_catalog(self, actor: Actor, slug: str) -> dict:
        skill = self.catalog.get(slug)
        if skill is None:
            raise NotFound("catalog_skill_not_found")
        installed = self._installed_by_slug(actor.subject)
        if skill.slug in installed:
            raise Conflict("already_installed")
        created = self.library.create(
            actor,
            {
                "kind": "skill",
                "title": skill.title,
                "description": skill.description,
                "scope": "personal",
                "tags": list(skill.tags),
                "metadata": {
                    "catalog_id": skill.slug,
                    "category": skill.category,
                    "origin": skill.origin,
                    "license": skill.license,
                },
                "content_md": skill.content_md,
            },
        )
        with self.uow.begin() as tx:
            self.repo.set_user_skill_state(tx, actor.subject, int(created["id"]), True)
        return {**created, "enabled": True}

    def copy_to_personal(self, actor: Actor, resource_id: int) -> dict:
        reader = self.library.reader(actor)
        resource = self.library.visible_resource(reader, resource_id)
        if resource["kind"] != "skill" or resource["status"] != "active":
            raise NotFound("skill_not_found")
        current = self.repo.version(resource_id, resource["current_version"])
        if current is None or not (current.get("content_md") or "").strip():
            raise Conflict("skill_not_ready")
        suffix = " (minha cópia)"
        title = resource["title"].strip()
        if not title.endswith(suffix):
            title = title[: 200 - len(suffix)].rstrip() + suffix
        meta = dict(resource.get("meta") or {})
        meta.pop("catalog_id", None)
        meta["copied_from"] = str(resource_id)
        created = self.library.create(
            actor,
            {
                "kind": "skill",
                "title": title,
                "description": resource["description"] or title,
                "scope": "personal",
                "tags": list(resource.get("tags") or []),
                "metadata": meta,
                "content_md": current["content_md"],
            },
        )
        with self.uow.begin() as tx:
            self.repo.set_user_skill_state(tx, actor.subject, int(created["id"]), True)
        return {**created, "enabled": True}

    # User skill management ---------------------------------------------------------------

    def mine(
        self,
        actor: Actor,
        *,
        scope: str | None = None,
        enabled: bool | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict:
        if scope and scope not in SCOPE_ORDER:
            raise Invalid("invalid_scope")
        reader = self.library.reader(actor)
        states = self.repo.user_skill_states(actor.subject)
        people = self.library.people()
        all_visible = [
            r
            for r in self.repo.resources(kind="skill", status="active")
            if visible(reader, r) and (r["scope"] != "personal" or r["owner"] == actor.subject)
        ]
        all_visible.sort(key=lambda r: (SCOPE_ORDER.get(r["scope"], 9), -float(r["updated_at"])))
        active_count = sum(1 for r in all_visible if states.get(int(r["id"]), True))
        personal_count = sum(1 for r in all_visible if r["scope"] == "personal")
        needle = plain(q or "").strip()
        filtered = []
        for item in all_visible:
            if scope and item["scope"] != scope:
                continue
            item_enabled = states.get(int(item["id"]), True)
            if enabled is not None and item_enabled is not enabled:
                continue
            if needle:
                haystack = plain(
                    " ".join((item["title"], item.get("description") or "", *(item.get("tags") or [])))
                )
                if needle not in haystack:
                    continue
            filtered.append(self._skill_view(reader, item, states, people))
        size = min(max(int(limit or PAGE), 1), MAX_PAGE)
        start = max(int(offset or 0), 0)
        page = filtered[start : start + size]
        following = start + size if start + size < len(filtered) else None
        return {
            "data": page,
            "total": len(filtered),
            "next_offset": following,
            "active_count": active_count,
            "personal_count": personal_count,
        }

    def set_state(self, actor: Actor, resource_id: int, enabled: bool) -> dict:
        reader = self.library.reader(actor)
        resource = self.library.visible_resource(reader, resource_id)
        if resource["kind"] != "skill" or resource["status"] != "active":
            raise NotFound("skill_not_found")
        if resource["scope"] == "personal" and resource["owner"] != actor.subject:
            raise NotFound("skill_not_found")
        with self.uow.begin() as tx:
            self.repo.set_user_skill_state(tx, actor.subject, resource_id, bool(enabled))
            self.audit.record(
                tx,
                actor.subject,
                "knowledge_skill_state",
                {"resource_id": resource_id, "enabled": bool(enabled)},
            )
        states = self.repo.user_skill_states(actor.subject)
        return self._skill_view(reader, resource, states, self.library.people())

    # Chat / run progressive loading ------------------------------------------------------

    def active_for_run(self, subject: str, team_ids) -> list[dict]:
        """Active skills enabled for `subject` in their teams + personal + org (personal first)."""
        scope = RunScope(subject, frozenset(team_ids))
        states = self.repo.user_skill_states(subject)
        items = [
            r
            for r in self.repo.resources(kind="skill", status="active")
            if visible_to_run(r, scope) and states.get(int(r["id"]), True)
        ]
        items.sort(key=lambda r: (SCOPE_ORDER.get(r["scope"], 9), -float(r["updated_at"])))
        return [
            {
                "id": int(r["id"]),
                "title": r["title"],
                "description": r.get("description") or "",
                "scope": r["scope"],
                "team_ids": teams_of(r),
                "version": int(r["current_version"]),
            }
            for r in items
        ]

    def index_prompt_for_run(self, subject: str, team_ids) -> tuple[str, list[dict]]:
        active = self.active_for_run(subject, team_ids)
        return format_active_skills_index(active), active

    def read_for_run(self, subject: str, team_ids, resource_id: int) -> dict | None:
        """Reads the full Markdown body of one active enabled skill for a Chat/agent run."""
        scope = RunScope(subject, frozenset(team_ids))
        resource = self.repo.resource(resource_id)
        if resource is None or resource["kind"] != "skill" or not visible_to_run(resource, scope):
            return None
        states = self.repo.user_skill_states(subject)
        if not states.get(int(resource["id"]), True):
            return None
        version = self.repo.version(resource_id, resource["current_version"])
        if version is None or version["status"] == "rejected":
            return None
        text = version.get("content_md") or ""
        truncated = len(text) > MAX_SKILL_BODY_CHARS
        body = text[:MAX_SKILL_BODY_CHARS] if truncated else text
        with self.uow.begin() as tx:
            self.repo.add_uses(
                tx,
                [
                    {
                        "run_id": scope.run_id,
                        "subject": subject,
                        "resource_id": int(resource["id"]),
                        "version": int(version["number"]),
                        "anchor": None,
                        "tool": "read",
                        "cited": False,
                    }
                ],
            )
        return {
            "id": int(resource["id"]),
            "title": resource["title"],
            "description": resource.get("description") or "",
            "scope": resource["scope"],
            "version": int(version["number"]),
            "content": body,
            "truncated": truncated,
        }
