"""A person's GitHub authorization: link (code + PKCE), refresh, their teams on GitHub, unlink."""

from __future__ import annotations

import asyncio
import time

from kubbiai.platform.integrations.application.avatars import Avatars
from kubbiai.platform.integrations.application.ports import Teams
from kubbiai.platform.shared.domain.errors import NotFound


class GitHubAccounts:
    def __init__(self, repo, client, avatars: Avatars):
        self.repo, self.client, self.avatars = repo, client, avatars
        self.teams: Teams | None = None

    async def link(self, subject: str, code: str, verifier: str, redirect_uri: str):
        """Raises GitHubError (grant refused) or Conflict (account linked to someone else)."""
        granted = await self.client.exchange_code(code, verifier, redirect_uri)
        user = await self.client.user(granted["token"])
        await asyncio.to_thread(self.teams.link_github, subject, user["id"], user["login"])
        await asyncio.to_thread(
            self.repo.save_account,
            subject,
            user["id"],
            granted["token"],
            granted["refresh"],
            granted["expires_at"],
        )
        await self.avatars.refresh(user["id"], user.get("avatar_url"))

    async def user_token(self, subject: str) -> str | None:
        found = await asyncio.to_thread(self.repo.account_tokens, subject)
        if found is None:
            return None
        token, refresh, expires = found
        if expires and expires - 60 < time.time() and refresh:
            granted = await self.client.refresh(refresh)
            person = await asyncio.to_thread(self.teams.person, subject)
            await asyncio.to_thread(
                self.repo.save_account,
                subject,
                person["github_id"],
                granted["token"],
                granted["refresh"],
                granted["expires_at"],
            )
            token = granted["token"]
        return token

    def unlink(self, subject: str):
        if self.teams.unlink_github(subject) is None:
            raise NotFound("github_not_connected")
        self.repo.delete_account(subject)
