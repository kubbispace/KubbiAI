"""Read-only code tools over the GitHub API (docs/task-workspaces.md): the fallback for the spec and
plan turns' research when no cluster runner serves task workspaces. One commit is pinned per session,
so every read of a turn sees the same tree; the token never leaves the platform."""

from __future__ import annotations

import asyncio

from kubbiai.platform.integrations.domain import repository_code as rules
from kubbiai.platform.shared.domain.errors import NotFound

TREE_TIMEOUT = 30


class RepositoryCode:
    def __init__(self, github, repo):
        # github: the GitHub client (branch_head, tree, file, search_code); repo: managed repositories.
        self.github, self.repo = github, repo

    async def default_ref(self, full_name: str) -> str | None:
        found = await asyncio.to_thread(self.repo.managed, full_name)
        if found is None or not self.github.configured:
            return None
        return found.get("default_branch") or "main"

    async def open(self, full_name: str, *, ref: str | None = None) -> ApiSession:
        found = await asyncio.to_thread(self.repo.managed, full_name)
        if found is None or not self.github.configured:
            raise NotFound("repository_not_managed")
        installation = found["installation_id"]
        branch = ref or found.get("default_branch") or "main"
        sha = (
            branch if rules.is_sha(branch) else await self.github.branch_head(installation, full_name, branch)
        )
        return ApiSession(
            self.github, installation, full_name, sha, default=branch == found.get("default_branch")
        )

    async def head(self, full_name: str, ref: str | None = None) -> str:
        """The commit a branch (the default one without `ref`) points at."""
        found = await asyncio.to_thread(self.repo.managed, full_name)
        if found is None or not self.github.configured:
            raise NotFound("repository_not_managed")
        branch = ref or found.get("default_branch") or "main"
        return (
            branch
            if rules.is_sha(branch)
            else await self.github.branch_head(found["installation_id"], full_name, branch)
        )

    async def snapshot(
        self, full_name: str, ref: str | None, wanted, *, max_files: int = 60, max_bytes: int = 256_000
    ) -> dict:
        """The commit, every path, and the files `wanted(path)` picks (bounded): what environment
        detection reads before a code workspace exists."""
        session = await self.open(full_name, ref=ref)
        paths = await session.tree()
        files: dict[str, str] = {}
        for path in sorted(p for p in paths if wanted(p)):
            if len(files) >= max_files:
                break
            if paths[path] <= max_bytes:
                files[path] = await self.github.file(session.installation_id, full_name, path, session.sha)
        return {"sha": session.sha, "paths": sorted(paths), "files": files}


class ApiSession:
    """CodeSession (automation port), reads only."""

    write = False

    def __init__(self, github, installation_id: int, repo: str, sha: str, *, default: bool):
        self.github, self.installation_id, self.repo, self.sha = github, installation_id, repo, sha
        # Code search covers the default branch only; elsewhere it would answer about other code.
        self.default = default
        self.paths: dict[str, int] | None = None
        self.lock = asyncio.Lock()

    async def tree(self) -> dict[str, int]:
        async with self.lock:
            if self.paths is None:
                items = await self.github.tree(self.installation_id, self.repo, self.sha)
                self.paths = {item["path"]: item.get("size") or 0 for item in items}
            return self.paths

    async def call(self, name: str, args: dict) -> dict:
        try:
            if name == "read_file":
                return await self._read(args)
            if name == "find_files":
                return rules.find(list(await self.tree()), args.get("pattern"))
            if name == "search_code":
                return await self._search(args)
        except Exception as error:  # noqa: BLE001 - the API's failures are answers for the model
            return {"ok": False, "error": getattr(error, "code", None) or "code_host_unavailable"}
        return {"ok": False, "error": "tool_not_allowed"}

    async def _read(self, args: dict) -> dict:
        path = rules.clean_path(args.get("path"))
        if not path:
            return {"ok": False, "error": "invalid_path"}
        paths = await self.tree()
        if path not in paths:
            return {"ok": False, "error": "not_found"}
        if paths[path] > rules.FILE_BYTES:
            return {"ok": False, "error": "file_too_large"}
        text = await self.github.file(self.installation_id, self.repo, path, self.sha)
        return rules.page(text, args.get("offset"), args.get("limit"))

    async def _search(self, args: dict) -> dict:
        if not self.default:
            return {"ok": False, "error": "search_default_branch_only"}
        pattern = args.get("pattern")
        term = rules.search_term(pattern)
        if term is None:
            return {"ok": False, "error": "invalid_pattern"}
        directory = rules.clean_path(args["path"]) if args.get("path") else None
        items = await self.github.search_code(self.installation_id, self.repo, term)
        return rules.matches(items, pattern, directory, args.get("glob"))

    async def close(self) -> None:
        self.paths = None
