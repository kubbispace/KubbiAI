"""What identity needs from other contexts (wired by the composition root)."""

from __future__ import annotations

from typing import Protocol


class Products(Protocol):
    def for_teams(self, team_ids) -> list[dict]:
        """Products (id, key, name, team_id) owned by these teams."""


class TeamRepositories(Protocol):
    def names(self, team_id: int) -> list[str]: ...


class Avatars(Protocol):
    def ids(self) -> set[int]:
        """GitHub ids that have a stored photo."""


class Agents(Protocol):
    def for_teams(self, team_ids) -> list[dict]:
        """Agents with `last_run` and `running`."""


class Installations(Protocol):
    def list(self) -> list[dict]: ...


class Humans(Protocol):
    def is_human(self, subject: str) -> bool:
        """Someone the gateway would log in (the policy's human identities)."""
