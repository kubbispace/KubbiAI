"""The item's repositories for one agent turn (docs/task-workspaces.md).

Each repository opens on its first tool call, so a turn that reads one repository never pays for the
others, and every one is closed when the turn ends, whatever happened. A repository that cannot be
opened answers its calls with an error the model reads; it never fails the turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from kubbiai.errors import reason
from kubbiai.platform.automation.application.ports import CodeAccess, CodeSession
from kubbiai.platform.automation.domain import code_tools
from kubbiai.platform.shared.domain.errors import DomainError

log = logging.getLogger("kubbiai.platform")


class RepositoryTools:
    def __init__(
        self,
        access: CodeAccess,
        subject: str,
        repos,
        *,
        write: bool = False,
        team_id=None,
        card_id=None,
        refs: dict | None = None,
    ):
        self.access, self.subject = access, subject
        self.repos = list(dict.fromkeys(r for r in repos if isinstance(r, str) and r))[: code_tools.MAX_REPOS]
        self.write, self.team_id, self.card_id = write, team_id, card_id
        self.refs = refs or {}
        self.sessions: dict[str, CodeSession | None] = {}
        self.failures: dict[str, str] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    def definitions(self, *, write: bool | None = None) -> list[dict]:
        found = code_tools.definitions(self.write if write is None else write and self.write)
        if len(self.repos) < 2:
            return found
        return [code_tools.with_repo(definition, self.repos) for definition in found]

    async def call(self, name: str, args: dict) -> dict:
        args = dict(args)
        repo = args.pop("repo", None) or (self.repos[0] if self.repos else None)
        if repo not in self.repos:
            return {"ok": False, "error": "unknown_repository"}
        if name not in code_tools.NAMES:
            return {"ok": False, "error": "unknown_tool"}
        session = await self.session(repo)
        if session is None:
            return {"ok": False, "error": self.failures.get(repo, "repository_unavailable")}
        if name not in code_tools.READ_NAMES and not session.write:
            return {"ok": False, "error": "read_only"}
        try:
            return await session.call(name, args)
        except DomainError as error:
            return {"ok": False, "error": error.code}

    async def session(self, repo: str) -> CodeSession | None:
        lock = self.locks.setdefault(repo, asyncio.Lock())
        async with lock:
            if repo not in self.sessions:
                try:
                    self.sessions[repo] = await self.access.open(
                        self.subject,
                        repo,
                        write=self.write,
                        team_id=self.team_id,
                        card_id=self.card_id,
                        ref=self.refs.get(repo),
                    )
                except DomainError as error:
                    self.sessions[repo], self.failures[repo] = None, error.code
                except Exception as error:  # noqa: BLE001 - a repository that fails to open is an answer
                    log.warning("platform_code_open_failed repo=%s reason=%s", repo, reason(error))
                    self.sessions[repo], self.failures[repo] = None, "repository_unavailable"
            return self.sessions[repo]

    async def environment(self, repo: str) -> dict:
        """The detected environment of an open code workspace (toolchain, checks, hints)."""
        session = self.sessions.get(repo)
        return dict(getattr(session, "env", None) or {})

    async def changes(self, repo: str) -> dict:
        """The checkout's changes and HEAD (`{"ok", "head", "files"}`), from a code workspace only."""
        session = self.sessions.get(repo)
        if session is None or not session.write or not hasattr(session, "changes"):
            return {"ok": False, "error": "no_code_workspace"}
        try:
            return await session.changes()
        except DomainError as error:
            return {"ok": False, "error": error.code}

    async def close(self):
        for session in self.sessions.values():
            if session is not None:
                with contextlib.suppress(Exception):
                    await session.close()
        self.sessions.clear()
