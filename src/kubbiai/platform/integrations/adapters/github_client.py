"""GitHub App client: App JWT, cached installation tokens, user authorization and the API used.

Every request goes through one pooled async client. Tokens live only in memory (installation)
or Fernet-encrypted in the store (user); errors carry a code, never a token or a response body.
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from kubbiai.platform.integrations.application.ports import GitHubError
from kubbiai.platform.integrations.domain.github import (
    challenge,
    check_rows,
    epoch,
    granted_permissions,
    required_contexts,
    slug,
)

API_VERSION = "2022-11-28"
RESPONSE_BYTES = 5_000_000
MAX_PAGES = 10
TOKEN_CACHE = 256
PROTECTION_SECONDS = 300
PERMISSIONS = {
    "metadata": "read",
    "contents": "write",
    "pull_requests": "write",
    "checks": "read",
    "actions": "read",
    "members": "read",
}


class GitHubClient:
    def __init__(self, config, *, transport=None, verify=True):
        self.app_id = config.platform_github_app_id
        self.app_slug = config.platform_github_app_slug
        self.key_file: Path | None = config.platform_github_private_key_file
        self.client_id = config.platform_github_client_id
        self.client_secret_file: Path | None = config.platform_github_client_secret_file
        self.webhook_secret_file: Path | None = config.platform_github_webhook_secret_file
        self.api_url = config.platform_github_api_url.rstrip("/")
        self.web_url = config.platform_github_web_url.rstrip("/")
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            timeout=httpx.Timeout(20),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        # A server configuration wins; without one, the App the platform created (`use_app`).
        self.source = "server" if self.app_id else None
        self.key_text: str | None = None
        self.webhook_text: bytes | None = None
        self.client_secret_text: str | None = None
        self.app_owner: str | None = None
        self.tokens: OrderedDict[tuple, tuple[str, float]] = OrderedDict()
        # What each installation granted (GitHub answers 422 to a token asking for more).
        self.granted: OrderedDict[int, dict | None] = OrderedDict()
        self.protection: OrderedDict[tuple, tuple[float, list[str] | None]] = OrderedDict()

    @property
    def configured(self) -> bool:
        return bool(
            self.app_id
            and (self.key_file or self.key_text)
            and (self.webhook_secret_file or self.webhook_text)
        )

    @property
    def user_auth(self) -> bool:
        return bool(
            self.configured and self.client_id and (self.client_secret_file or self.client_secret_text)
        )

    def use_app(self, app: dict) -> bool:
        """The App the platform created (docs/github.md); a server configuration is never replaced."""
        if self.source == "server":
            return False
        self.app_id, self.app_slug, self.client_id = app["app_id"], app["slug"], app["client_id"]
        self.key_text, self.client_secret_text = app["private_key"], app["client_secret"]
        self.webhook_text = app["webhook_secret"].encode()
        self.app_owner = app["owner"]
        self.source = "platform"
        self.tokens.clear()
        self.granted.clear()
        return True

    @property
    def install_url(self) -> str | None:
        return (
            f"{self.web_url}/apps/{self.app_slug}/installations/new"
            if self.configured and self.app_slug
            else None
        )

    async def webhook_secret(self) -> bytes:
        if self.webhook_text is not None:
            return self.webhook_text
        return (await asyncio.to_thread(self.webhook_secret_file.read_bytes)).strip()

    def _app_jwt(self) -> str:
        now = int(time.time())
        key = self.key_text or self.key_file.read_text()
        return jwt.encode(
            {"iat": now - 60, "exp": now + 540, "iss": str(self.app_id)}, key, algorithm="RS256"
        )

    async def _send(
        self, method, url, *, token=None, json=None, params=None, allow=(), accept=None
    ) -> httpx.Response:
        headers = {"Accept": accept or "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            response = await self.http.request(method, url, headers=headers, json=json, params=params)
        except httpx.HTTPError as error:
            raise GitHubError("github_unavailable:" + type(error).__name__) from None
        if len(response.content) > RESPONSE_BYTES:
            raise GitHubError("github_response_too_large")
        if response.status_code >= 400 and response.status_code not in allow:
            raise GitHubError(f"github_http_{response.status_code}", response.status_code)
        return response

    async def app_request(self, method, path, **kwargs) -> httpx.Response:
        token = await asyncio.to_thread(self._app_jwt)
        return await self._send(method, self.api_url + path, token=token, **kwargs)

    async def installation_token(
        self, installation_id: int, repositories: tuple[str, ...] = (), permissions: dict | None = None
    ) -> str:
        """Cached until two minutes before expiry; a repository-scoped token is cached separately, and
        so is one with narrower permissions (a task workspace's clone: contents read only)."""
        key = (installation_id, repositories, tuple(sorted((permissions or {}).items())))
        cached = self.tokens.get(key)
        if cached and cached[1] - 120 > time.time():
            return cached[0]
        body = {"permissions": permissions or await self._default_permissions(installation_id)}
        if repositories:
            body["repositories"] = list(repositories)
        data = (
            await self.app_request("POST", f"/app/installations/{installation_id}/access_tokens", json=body)
        ).json()
        expires = epoch(data.get("expires_at")) or time.time() + 3000
        self.tokens[key] = (data["token"], expires)
        self.tokens.move_to_end(key)
        while len(self.tokens) > TOKEN_CACHE:
            self.tokens.popitem(last=False)
        return data["token"]

    async def _default_permissions(self, installation_id: int) -> dict:
        """PERMISSIONS within what the installation granted: an installation on a personal account
        never has organization permissions (members), and asking for them fails the token."""
        if installation_id not in self.granted:
            found = (await self.installation(installation_id)).get("permissions")
            self.granted[installation_id] = found if isinstance(found, dict) else None
            while len(self.granted) > TOKEN_CACHE:
                self.granted.popitem(last=False)
        return granted_permissions(PERMISSIONS, self.granted[installation_id])

    async def request(self, method, path, installation_id, *, repositories=(), **kwargs) -> httpx.Response:
        token = await self.installation_token(installation_id, tuple(repositories))
        return await self._send(method, self.api_url + path, token=token, **kwargs)

    async def paginate(self, path, installation_id, *, key=None, params=None) -> list:
        token = await self.installation_token(installation_id)
        url, items = self.api_url + path, []
        params = {"per_page": 100, **(params or {})}
        for _ in range(MAX_PAGES):
            response = await self._send("GET", url, token=token, params=params)
            data = response.json()
            items.extend(data[key] if key else data)
            following = response.links.get("next", {}).get("url")
            # Never send the token to a host other than the configured API.
            if not following or not following.startswith(self.api_url + "/"):
                break
            url, params = following, None
        return items

    # Installation and organization ---------------------------------------------------------

    async def installations(self) -> list[dict]:
        return (await self.app_request("GET", "/app/installations", params={"per_page": 100})).json()

    async def installation(self, installation_id: int) -> dict:
        return (await self.app_request("GET", f"/app/installations/{installation_id}")).json()

    async def snapshot(
        self, installation_id: int, org: str, account_type: str = "Organization"
    ) -> tuple[list[dict], list[dict]]:
        repositories = await self.paginate("/installation/repositories", installation_id, key="repositories")
        # A personal account has repositories but no teams (its people are linked in the platform).
        teams = [] if account_type == "User" else await self.paginate(f"/orgs/{org}/teams", installation_id)
        result = []
        for team in teams:
            base = f"/orgs/{org}/teams/{team['slug']}"
            maintainers = await self.paginate(
                base + "/members", installation_id, params={"role": "maintainer"}
            )
            regular = await self.paginate(base + "/members", installation_id, params={"role": "member"})
            team_repos = await self.paginate(base + "/repos", installation_id)
            people = [
                {"id": m["id"], "login": m["login"], "role": "maintainer", "avatar_url": m.get("avatar_url")}
                for m in maintainers
            ]
            people += [
                {"id": m["id"], "login": m["login"], "role": "member", "avatar_url": m.get("avatar_url")}
                for m in regular
                if m["id"] not in {p["id"] for p in people}
            ]
            result.append(
                {
                    "id": team["id"],
                    "slug": team["slug"],
                    "name": team["name"],
                    "description": team.get("description") or "",
                    "members": people,
                    "repos": [
                        {
                            "full_name": r["full_name"],
                            "permission": next(
                                (k for k, v in (r.get("permissions") or {}).items() if v), None
                            ),
                        }
                        for r in team_repos
                    ],
                }
            )
        return repositories, result

    async def user_profile(self, installation_id: int, login: str) -> dict:
        return (await self.request("GET", f"/users/{login}", installation_id)).json()

    # Repository files (knowledge kept in the repository) --------------------------------

    async def branch_head(self, installation_id: int, repo: str, branch: str) -> str:
        data = (await self.request("GET", f"/repos/{repo}/branches/{branch}", installation_id)).json()
        return data["commit"]["sha"]

    async def tree(self, installation_id: int, repo: str, sha: str) -> list[dict]:
        data = (
            await self.request(
                "GET", f"/repos/{repo}/git/trees/{sha}", installation_id, params={"recursive": "1"}
            )
        ).json()
        return [item for item in data.get("tree") or [] if item.get("type") == "blob"]

    async def file(self, installation_id: int, repo: str, path: str, ref: str) -> str:
        data = (
            await self.request("GET", f"/repos/{repo}/contents/{path}", installation_id, params={"ref": ref})
        ).json()
        return base64.b64decode(data["content"]).decode("utf-8", "replace")

    async def search_code(self, installation_id: int, repo: str, term: str) -> list[dict]:
        """Code search in one repository (its default branch), with the matching fragments; a token
        restricted to that repository and read-only."""
        scope = (repo.split("/", 1)[1],)
        token = await self.installation_token(
            installation_id, scope, {"contents": "read", "metadata": "read"}
        )
        quoted = '"' + term.replace('"', " ") + '"'
        response = await self._send(
            "GET",
            self.api_url + "/search/code",
            token=token,
            params={"q": f"{quoted} repo:{repo}", "per_page": 50},
            accept="application/vnd.github.text-match+json",
        )
        return response.json().get("items") or []

    # Checks ------------------------------------------------------------------------------

    async def required_checks(self, installation_id: int, repo: str, branch: str) -> list[str] | None:
        """Required status checks of the base branch, or None when it is not protected."""
        key = (repo, branch)
        cached = self.protection.get(key)
        if cached and cached[0] > time.time():
            return cached[1]
        response = await self.request(
            "GET", f"/repos/{repo}/branches/{branch}", installation_id, allow=(404,)
        )
        required = required_contexts(response.json()) if response.status_code == 200 else None
        self.protection[key] = (time.time() + PROTECTION_SECONDS, required)
        while len(self.protection) > TOKEN_CACHE:
            self.protection.popitem(last=False)
        return required

    async def head_checks(self, installation_id: int, repo: str, sha: str) -> list[dict]:
        runs = await self.paginate(
            f"/repos/{repo}/commits/{sha}/check-runs", installation_id, key="check_runs"
        )
        combined = (await self.request("GET", f"/repos/{repo}/commits/{sha}/status", installation_id)).json()
        return check_rows(runs, combined.get("statuses") or [])

    # Execution: branch, plan file and draft pull request -----------------------------------

    async def open_draft_pr(
        self, installation_id: int, repo: str, key: str, title: str, plan: str, spec: str
    ) -> dict:
        """Uses a token restricted to this repository; reuses the branch, file and PR when they exist."""
        scope = (repo.split("/", 1)[1],)
        info = (await self.request("GET", f"/repos/{repo}", installation_id, repositories=scope)).json()
        base = info.get("default_branch") or "main"
        branch = f"feat/{key}/{slug(title)}"
        head = await self.request(
            "GET", f"/repos/{repo}/git/ref/heads/{base}", installation_id, repositories=scope
        )
        created = await self.request(
            "POST",
            f"/repos/{repo}/git/refs",
            installation_id,
            repositories=scope,
            json={"ref": f"refs/heads/{branch}", "sha": head.json()["object"]["sha"]},
            allow=(422,),
        )
        if created.status_code == 422 and "already exists" not in created.text.lower():
            raise GitHubError("github_branch_failed", 422)
        path = f"docs/plans/{key}.md"
        existing = await self.request(
            "GET",
            f"/repos/{repo}/contents/{path}",
            installation_id,
            repositories=scope,
            params={"ref": branch},
            allow=(404,),
        )
        content = {
            "message": f"docs({key}): implementation plan",
            "content": base64.b64encode(plan.encode()).decode(),
            "branch": branch,
        }
        if existing.status_code == 200:
            content["sha"] = existing.json()["sha"]
        await self.request(
            "PUT", f"/repos/{repo}/contents/{path}", installation_id, repositories=scope, json=content
        )
        opened = await self.request(
            "POST",
            f"/repos/{repo}/pulls",
            installation_id,
            repositories=scope,
            json={
                "title": f"feat({key}): {title}",
                "head": branch,
                "base": base,
                "body": spec[:60_000],
                "draft": True,
            },
            allow=(422,),
        )
        if opened.status_code == 422:
            owner = repo.split("/", 1)[0]
            found = (
                await self.request(
                    "GET",
                    f"/repos/{repo}/pulls",
                    installation_id,
                    repositories=scope,
                    params={"head": f"{owner}:{branch}", "state": "open"},
                )
            ).json()
            if not found:
                raise GitHubError("github_pull_request_failed", 422)
            return found[0]
        return opened.json()

    # The AI's code (docs/task-workspaces.md §6): Git Data API, fast-forward only ------------------

    async def _scoped(self, installation_id: int, repo: str, permissions: dict) -> str:
        return await self.installation_token(installation_id, (repo.split("/", 1)[1],), permissions)

    async def ref_head(self, installation_id: int, repo: str, branch: str) -> str | None:
        """The branch's head commit, or None when the branch does not exist."""
        token = await self._scoped(installation_id, repo, {"contents": "read", "metadata": "read"})
        response = await self._send(
            "GET", f"{self.api_url}/repos/{repo}/git/ref/heads/{branch}", token=token, allow=(404,)
        )
        return response.json()["object"]["sha"] if response.status_code == 200 else None

    async def push_files(
        self, installation_id: int, repo: str, branch: str, parent: str, files: list[dict], message: str
    ) -> str:
        """One commit with the files on top of `parent`, then the branch moves to it: created when
        missing, fast-forwarded otherwise (never forced). A branch that moved since `parent` is refused."""
        token = await self._scoped(installation_id, repo, {"contents": "write", "metadata": "read"})
        base = f"{self.api_url}/repos/{repo}/git"
        current = await self._send("GET", f"{base}/ref/heads/{branch}", token=token, allow=(404,))
        exists = current.status_code == 200
        if exists and current.json()["object"]["sha"] != parent:
            raise GitHubError("branch_moved", 409)
        tree = (await self._send("GET", f"{base}/commits/{parent}", token=token)).json()["tree"]["sha"]
        entries = []
        for item in files:
            if item["status"] == "deleted":
                entries.append({"path": item["path"], "mode": "100644", "type": "blob", "sha": None})
                continue
            blob = await self._send(
                "POST",
                f"{base}/blobs",
                token=token,
                json={"content": item["content_b64"], "encoding": "base64"},
            )
            entries.append(
                {"path": item["path"], "mode": item["mode"], "type": "blob", "sha": blob.json()["sha"]}
            )
        made = await self._send(
            "POST", f"{base}/trees", token=token, json={"base_tree": tree, "tree": entries}
        )
        commit = (
            await self._send(
                "POST",
                f"{base}/commits",
                token=token,
                json={"message": message, "tree": made.json()["sha"], "parents": [parent]},
            )
        ).json()["sha"]
        if exists:
            moved = await self._send(
                "PATCH",
                f"{base}/refs/heads/{branch}",
                token=token,
                json={"sha": commit, "force": False},
                allow=(422,),
            )
        else:
            moved = await self._send(
                "POST",
                f"{base}/refs",
                token=token,
                json={"ref": f"refs/heads/{branch}", "sha": commit},
                allow=(422,),
            )
        if moved.status_code == 422:
            raise GitHubError("branch_moved", 409)
        return commit

    async def delete_branch(self, installation_id: int, repo: str, branch: str) -> bool:
        """Deletes an AI branch (`kubbi/` only); a branch already gone counts as deleted."""
        if not branch.startswith("kubbi/") or ".." in branch:
            raise GitHubError("branch_not_allowed", 422)
        token = await self._scoped(installation_id, repo, {"contents": "write", "metadata": "read"})
        response = await self._send(
            "DELETE", f"{self.api_url}/repos/{repo}/git/refs/heads/{branch}", token=token, allow=(404, 422)
        )
        return response.status_code in (204, 404, 422)

    async def draft_pull_request(
        self, installation_id: int, repo: str, branch: str, base: str, title: str, body: str
    ) -> dict:
        """The branch's open pull request with this body, or a new draft one."""
        token = await self._scoped(
            installation_id, repo, {"pull_requests": "write", "contents": "read", "metadata": "read"}
        )
        url = f"{self.api_url}/repos/{repo}/pulls"
        owner = repo.split("/", 1)[0]
        found = (
            await self._send("GET", url, token=token, params={"head": f"{owner}:{branch}", "state": "open"})
        ).json()
        if found:
            return (
                await self._send("PATCH", f"{url}/{found[0]['number']}", token=token, json={"body": body})
            ).json()
        return (
            await self._send(
                "POST",
                url,
                token=token,
                json={"title": title, "head": branch, "base": base, "body": body, "draft": True},
            )
        ).json()

    # User authorization ------------------------------------------------------------------

    def authorize_url(self, redirect_uri: str, state: str, verifier: str) -> str:
        return (
            self.web_url
            + "/login/oauth/authorize?"
            + urlencode(
                {
                    "client_id": self.client_id,
                    "redirect_uri": redirect_uri,
                    "state": state,
                    "code_challenge": challenge(verifier),
                    "code_challenge_method": "S256",
                }
            )
        )

    async def convert_manifest(self, code: str) -> dict:
        """GitHub's answer to a confirmed manifest: the App's id, key and secrets, given once."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", code or ""):
            raise GitHubError("invalid_manifest_code", 400)
        data = (await self._send("POST", f"{self.api_url}/app-manifests/{code}/conversions")).json()
        try:
            owner = data.get("owner") or {}
            return {
                "app_id": int(data["id"]),
                "slug": str(data["slug"]),
                "name": str(data.get("name") or data["slug"]),
                "owner": str(owner.get("login") or "?"),
                "owner_type": str(owner.get("type") or "User"),
                "html_url": data.get("html_url"),
                "private_key": str(data["pem"]),
                "webhook_secret": str(data.get("webhook_secret") or ""),
                "client_id": str(data["client_id"]),
                "client_secret": str(data["client_secret"]),
            }
        except (KeyError, TypeError, ValueError):
            raise GitHubError("invalid_manifest_answer", 502) from None

    async def _token_grant(self, fields: dict) -> dict:
        secret = (
            self.client_secret_text or (await asyncio.to_thread(self.client_secret_file.read_text)).strip()
        )
        try:
            response = await self.http.post(
                self.web_url + "/login/oauth/access_token",
                data={"client_id": self.client_id, "client_secret": secret, **fields},
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as error:
            raise GitHubError("github_unavailable:" + type(error).__name__) from None
        if response.status_code >= 400 or len(response.content) > 65_536:
            raise GitHubError(f"github_http_{response.status_code}", response.status_code)
        data = response.json()
        if "access_token" not in data:
            raise GitHubError("github_grant_rejected")
        now = time.time()
        return {
            "token": data["access_token"],
            "refresh": data.get("refresh_token"),
            "expires_at": now + int(data["expires_in"]) if data.get("expires_in") else None,
        }

    async def exchange_code(self, code: str, verifier: str, redirect_uri: str) -> dict:
        return await self._token_grant(
            {"code": code, "code_verifier": verifier, "redirect_uri": redirect_uri}
        )

    async def refresh(self, refresh_token: str) -> dict:
        return await self._token_grant({"grant_type": "refresh_token", "refresh_token": refresh_token})

    async def user(self, token: str) -> dict:
        return (await self._send("GET", self.api_url + "/user", token=token)).json()

    async def user_teams(self, token: str) -> list[dict]:
        data = (
            await self._send("GET", self.api_url + "/user/teams", token=token, params={"per_page": 100})
        ).json()
        return [
            {"org": t["organization"]["login"], "slug": t["slug"], "name": t["name"]}
            for t in data
            if isinstance(t, dict) and t.get("organization")
        ]

    def same_origin(self, url: str) -> bool:
        return urlsplit(url).netloc == urlsplit(self.web_url).netloc

    async def aclose(self):
        await self.http.aclose()
