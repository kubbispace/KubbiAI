"""Team roles. GitHub has no PO: maintainers become tech leads, members become devs."""

from __future__ import annotations

ROLES = ("po", "tech_lead", "dev", "qa", "secops")
REVIEWERS = frozenset({"po", "tech_lead"})
EXECUTORS = frozenset({"dev", "qa", "secops"})
ROLE_ORDER = {"tech_lead": 0, "po": 1, "dev": 2, "qa": 3, "secops": 4}


def from_github(team_role: str) -> str:
    return "tech_lead" if team_role == "maintainer" else "dev"
