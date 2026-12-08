"""Ports of the automation context: the model, card briefs, connector tools, memberships and the
repository code the agent reads or changes (docs/task-workspaces.md)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

# The model a run resolved at its start (person, team, area, provider, model): every model call of
# the run goes through it, so the gateway applies the policy and records the usage per run.
RUN_MODEL: ContextVar[dict | None] = ContextVar("platform_run_model", default=None)


class ModelError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class BudgetExceeded(ModelError):
    def __init__(self):
        super().__init__("budget_exceeded")


class RunFailed(ModelError):
    """A run that cannot go on, with the reason the people see (no runner, plan changed...)."""


@dataclass
class Completion:
    content: str
    tool_calls: list[dict]
    tokens_in: int
    tokens_out: int


class Model(Protocol):
    synthetic: bool
    configured: bool

    async def chat(self, messages: list[dict], *, model=None, tools=None, max_tokens=4096) -> Completion: ...

    def stream(self, messages: list[dict], *, model=None, max_tokens=4096) -> AsyncIterator[tuple]:
        """("text", piece) as the model writes, then ("usage", (input, output)) — ADR 0008."""


class Cards(Protocol):
    """Work: what a run knows about its card, and the rules its output must follow."""

    def brief(self, card_id: int, kind: str, run_input: str, run_id: int | None = None) -> dict: ...

    def has_document(self, card_id: int, kind: str) -> bool:
        """The card already has the document a turn of this kind writes (spec or plan)."""

    def output_errors(self, kind: str, text: str) -> list[str]: ...

    def spec_errors(self, text: str) -> list[str]: ...

    def plan_errors(self, text: str) -> list[str]: ...

    def plan_approval(self, card_id: int) -> dict | None:
        """`{"version", "approved_by"}` when a person approved the item's latest plan version."""

    def visible_card_ids(self, actor) -> list[int]: ...

    def visible_card_id(self, actor, key: str) -> int: ...

    def keys(self, card_ids) -> dict[int, str]: ...


class Tools(Protocol):
    """Integrations: read-only connector operations an agent may call, with the requester's key.

    A binding is a dict with `name`, `definition`, `connector_name`, `operation_id` and
    `required_params`; it is handed back unchanged to `call`."""

    def bindings(self, agent: dict, subject: str, team_ids) -> list[dict]: ...

    async def call(self, run: dict, team_ids, binding: dict, arguments: dict) -> dict: ...

    def usable(self, connector_id: int, team_id: int, subject: str) -> bool:
        """The connector belongs to the agent's team or to the person configuring the agent."""


class Memberships(Protocol):
    """Identity: the teams a person belongs to."""

    def team_ids(self, subject: str) -> list[int]: ...


class Models(Protocol):
    """Integrations: resolution of the run's model (ADR 0006) and the usage the proxy measured."""

    def resolve(self, subject: str, area: str, *, team_id=None, choice=None, protocol=None) -> dict: ...

    def run_usage(self, run_ref: str) -> dict: ...

    def check_choice(self, subject: str, area: str, choice: dict, *, team_id=None) -> dict:
        """`{provider_id, model}` usable as is, or `Invalid` with the reason."""

    def provider_names(self, ids) -> dict: ...


class CodeSession(Protocol):
    """One repository open for an agent turn: a task workspace or, read-only, the code host's API."""

    repo: str
    write: bool

    async def call(self, name: str, args: dict) -> dict:
        """A code tool (`code_tools` names): `{"ok": bool, ...}`, never raises for the tool's own errors."""

    async def close(self) -> None: ...


class Publisher(Protocol):
    """Integrations: the item's branch and draft pull request on the code host (docs/task-workspaces.md
    §6). Pushes go only to `kubbi/` branches, fast-forward only, and are audited with the approval."""

    async def prepare_branch(self, repo: str, branch: str) -> dict:
        """`{"ref": what to check out, "base": the default branch, "exists": bool}`."""

    async def publish_code(
        self,
        *,
        card_id: int,
        run_id: int,
        repo: str,
        branch: str,
        base: str,
        parent: str,
        files: list[dict],
        message: str,
        title: str,
        body: str,
        approval: dict,
    ) -> dict:
        """`{"commit", "pr_url", "number"}`; raises with a code when the branch moved or is refused."""


class CodeAccess(Protocol):
    """Operations: opens a card's repository for a turn. `write` asks for a code workspace (toolchain,
    dependencies, commands); reads only may fall back to the code host's API. None when the repository
    is not reachable (not managed, no runner for writes)."""

    async def open(
        self, subject: str, repo: str, *, write: bool, team_id=None, card_id=None, ref: str | None = None
    ) -> CodeSession | None: ...
