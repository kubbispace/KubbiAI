"""The item's repositories for an agent turn (automation's CodeAccess port; docs/task-workspaces.md).

A task workspace on the cluster when a runner serves them: a plan workspace (checkout only) for
reads, a code workspace (toolchain, dependencies, commands) for writes. Without one, reads fall back
to the code host's API; writes need a workspace and are refused.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import OrderedDict

from kubbiai.platform.operations.application.workspaces import WorkspaceService
from kubbiai.platform.operations.domain import workspace_env
from kubbiai.platform.operations.domain import workspaces as rules
from kubbiai.platform.shared.domain.errors import Conflict, DomainError, NotFound

# Detected environments kept per (repository, commit) for the Environments view.
DETECTED = 64

# The agent's tool names and the workspace server's.
TOOLS = {
    "read_file": "read",
    "find_files": "glob",
    "search_code": "grep",
    "run_command": "exec",
    "write_file": "write",
    "edit_file": "edit",
}


class WorkspaceCode:
    def __init__(self, workspaces: WorkspaceService, *, fallback=None, environment=None):
        self.workspaces = workspaces
        # The code host's API (integrations): `default_ref(repo)` and `open(repo, ref=)` for reads.
        self.fallback = fallback
        # async (repo, ref) -> the environment of a code workspace; by default, detection over the
        # repository's files read through the code host's API.
        self.environment = environment or self.detect
        # Organization-wide tool versions and defaults (docs/task-workspaces.md §4.1, first rule).
        self.overrides: dict = {}
        self.defaults: dict = {}
        self.detected: OrderedDict[tuple[str, str], dict] = OrderedDict()

    async def describe(self, repo: str) -> dict:
        """The Environments view: what detection finds on the default branch (cached per commit)
        and how the repository's last workspace went."""
        if self.fallback is None:
            raise NotFound("repository_not_managed")
        try:
            sha = await self.fallback.head(repo)
        except DomainError:
            raise
        except Exception as error:  # noqa: BLE001 - the code host's failure is the answer
            raise Conflict(getattr(error, "code", None) or "code_host_unavailable") from None
        key = (repo, sha)
        if key in self.detected:
            self.detected.move_to_end(key)
            env = self.detected[key]
        else:
            try:
                env = await self.detect(repo, sha)
            except DomainError:
                raise
            except Exception as error:  # noqa: BLE001
                raise Conflict(getattr(error, "code", None) or "code_host_unavailable") from None
            self.detected[key] = env
            while len(self.detected) > DETECTED:
                self.detected.popitem(last=False)
        last = await asyncio.to_thread(self.workspaces.repo.last_for_repo, repo)
        return {"repo": repo, "sha": sha, "environment": env, "last_workspace": _last(last)}

    async def detect(self, repo: str, ref: str | None) -> dict:
        if self.fallback is None:
            return {}
        snapshot = await self.fallback.snapshot(
            repo, ref, workspace_env.wanted, max_bytes=workspace_env.MAX_FILE_BYTES
        )
        env = workspace_env.detect(
            snapshot["paths"], snapshot["files"], overrides=self.overrides, defaults=self.defaults
        )
        return {**env, "sha": snapshot["sha"]}

    async def open(
        self, subject: str, repo: str, *, write: bool, team_id=None, card_id=None, ref: str | None = None
    ):
        serving = await asyncio.to_thread(self.workspaces.available)
        if not serving:
            if write:
                raise Conflict("no_workspace_runner")
            if self.fallback is None:
                raise Conflict("no_code_access")
            return await self.fallback.open(repo, ref=ref)
        target = ref or (await self.fallback.default_ref(repo) if self.fallback else None)
        if not target:
            raise NotFound("repository_not_managed")
        kind = "code" if write else "plan"
        env = await self.environment(repo, target) if write else {}
        opened = await asyncio.to_thread(
            lambda: self.workspaces.open(
                subject, kind=kind, repo=repo, ref=target, env=env, team_id=team_id, card_id=card_id
            )
        )
        try:
            ready = await self.workspaces.ready(opened["id"], wait_seconds=rules.READY_SECONDS[kind])
        except DomainError:
            if write or self.fallback is None:
                raise
            # A read turn still reads: the API answers when the workspace could not be prepared.
            return await self.fallback.open(repo, ref=ref)
        except BaseException:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self.workspaces.close, opened["id"], "turn_ended")
            raise
        return WorkspaceSession(self.workspaces, opened["id"], repo, write, ready.get("head_sha"), env)


def _last(found: dict | None) -> dict | None:
    if found is None:
        return None
    prepared = found["ready_at"] - found["created_at"] if found.get("ready_at") else None
    return {
        **WorkspaceService.view(found),
        "prepare_seconds": round(prepared) if prepared is not None else None,
    }


class WorkspaceSession:
    """CodeSession (automation port) on one task workspace; closing it deletes the pod."""

    def __init__(
        self,
        workspaces: WorkspaceService,
        workspace_id: int,
        repo: str,
        write: bool,
        head: str | None,
        env: dict | None = None,
    ):
        self.workspaces, self.workspace_id, self.repo, self.write, self.head = (
            workspaces,
            workspace_id,
            repo,
            write,
            head,
        )
        # The detected environment (toolchain, checks, hints) the workspace was prepared with.
        self.env = env or {}

    async def call(self, name: str, args: dict) -> dict:
        tool = TOOLS.get(name)
        if tool is None:
            return {"ok": False, "error": "unknown_tool"}
        return await self.workspaces.call(self.workspace_id, tool, args)

    async def changes(self) -> dict:
        """The checkout's changes (path, status, mode, base64 content) and its HEAD, for publishing."""
        return await self.workspaces.call(self.workspace_id, "changes", {})

    async def close(self) -> None:
        with contextlib.suppress(NotFound):
            await asyncio.to_thread(self.workspaces.close, self.workspace_id)
