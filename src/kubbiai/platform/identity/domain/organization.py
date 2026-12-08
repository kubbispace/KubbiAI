"""Organization chart visibility: what part of the org a person sees (pure)."""

from __future__ import annotations

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.roles import ROLE_ORDER


def visible_teams(actor: Actor, teams: list[dict]) -> tuple[list[dict], set[int]]:
    """Admins see everything. Others see the GitHub orgs where they have a team (all its teams)
    and their own manual teams; people and agents only of the teams they belong to."""
    mine = set(actor.roles)
    orgs = {t["installation_id"] for t in teams if t["id"] in mine and t["source"] == "github"}
    visible = [
        t
        for t in teams
        if actor.admin or t["id"] in mine or (t["source"] == "github" and t["installation_id"] in orgs)
    ]
    detailed = {t["id"] for t in visible if actor.admin or t["id"] in mine}
    return visible, detailed


def ordered(people: list[dict]) -> list[dict]:
    return sorted(people, key=lambda p: (ROLE_ORDER.get(p["role"], 9), p["display_name"]))
