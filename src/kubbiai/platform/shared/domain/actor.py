"""Who is acting: the gateway session's subject with the roles identity resolved for it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Actor:
    subject: str
    admin: bool
    roles: dict[int, str]
    name: str

    @property
    def team_ids(self) -> list[int]:
        return list(self.roles)

    def role(self, team_id) -> str | None:
        return self.roles.get(team_id) if team_id is not None else None

    def member_of(self, team_id) -> bool:
        return team_id is not None and team_id in self.roles

    def leads(self, team_id) -> bool:
        """Admin, or tech lead of the team: who manages its members, agents and team credentials."""
        return self.admin or self.role(team_id) == "tech_lead"
