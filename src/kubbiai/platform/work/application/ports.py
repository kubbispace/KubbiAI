"""What the work context needs from other contexts (wired by the composition root)."""

from __future__ import annotations

from typing import Protocol


class Teams(Protocol):
    """Identity: teams and who has which role in them."""

    def team(self, team_id) -> dict | None: ...

    def teams(self, team_ids=None, *, archived=False) -> list[dict]: ...

    def team_subjects(self, team_id, roles) -> list[str]: ...

    def directory(self):
        """Display name and photo of subjects (`view(subject)`)."""

    def actor(self, subject: str):
        """Someone else as the platform sees them (admin flag and team roles): who may see an
        item before being notified or mentioned."""


class ObjectStorage(Protocol):
    """Attachment files (local disk in the demo and tests; S3 behind the same port in production)."""

    def put(self, key: str, content: bytes) -> None: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...


class Repositories(Protocol):
    """Integrations: GitHub repositories and pull requests."""

    def managed(self, full_name: str | None) -> dict | None:
        """The repository when it belongs to an active GitHub installation."""

    def team_repo_names(self, team_id: int) -> list[str]: ...

    def pull_requests(self, card_id: int) -> list[dict]: ...


class Runs(Protocol):
    """Automation: the AI runs of a card."""

    def card_runs(self, card_id: int) -> list[dict]: ...

    def run_state(self, card_id: int, kind: str) -> tuple[bool, bool]:
        """(a run is queued or running, the latest run failed)."""

    def active_turn(self, card_id: int) -> dict | None:
        """The card's turn queued or running, of any kind (ADR 0008)."""


class Turns(Protocol):
    """Automation (ADR 0008): the item's turn in progress, and stopping it."""

    def active_turn(self, card_id: int) -> dict | None: ...

    def stop_turn(self, card_id: int, reason: str) -> int | None:
        """Stops the turn in progress ("stop" | "redirect"); the id it stopped, or None."""


class ModelChoices(Protocol):
    """Integrations (ADR 0006): a model chosen for the item's AI refinement."""

    def check_choice(self, subject: str, area: str, choice: dict, *, team_id=None) -> dict:
        """`{provider_id, model}` usable as is, or `Invalid` with the reason."""


class ActionData(Protocol):
    """Validation of an action's `data` (done after authorization; raises `invalid_action_data`)."""

    def pull_request(self, data) -> str: ...

    def check(self, data) -> dict: ...

    def evidence(self, data) -> dict: ...
