"""Ports of the integrations context: GitHub client errors and what it reads from other contexts."""

from __future__ import annotations

from typing import Protocol


class GitHubError(Exception):
    """A GitHub call that failed; carries a code, never a token or a response body."""

    def __init__(self, code: str, status: int | None = None):
        super().__init__(code)
        self.code, self.status = code, status


class GoogleError(Exception):
    """A Google API call that failed (meetings); carries a code and the status, never a token."""

    def __init__(self, code: str, status: int | None = None):
        super().__init__(code)
        self.code, self.status = code, status


class MediaError(Exception):
    """A media step that failed (FFmpeg frames, audio, transcription); carries a code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Cards(Protocol):
    """Work: the card a PR names, and the product settings of its pipeline."""

    def card_ref(self, key: str) -> dict | None:
        """id, key, repo, team_id and stage of the card."""

    def product_settings(self, card_id: int) -> dict:
        """`dev_workflow` and `verify_check` of the card's product."""


class Teams(Protocol):
    """Identity: GitHub teams and people."""

    def team(self, team_id) -> dict | None: ...

    def apply_github_teams(self, installation_id: int, org: str, items: list[dict]) -> dict: ...

    def unnamed_guests(self) -> list[tuple[int, str]]: ...

    def name_guest(self, github_id: int, name: str): ...

    def link_github(self, subject: str, github_id: int, login: str): ...

    def unlink_github(self, subject: str) -> int | None: ...

    def person(self, subject: str) -> dict | None: ...


class AvatarError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
