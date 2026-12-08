"""People's photos: fetched at most once a day per person, served from the gateway's own origin."""

from __future__ import annotations

import asyncio
import logging
import time

from kubbiai.platform.integrations.application.ports import AvatarError
from kubbiai.platform.integrations.domain.avatars import REFRESH_SECONDS

log = logging.getLogger("kubbiai.platform")


class Avatars:
    def __init__(self, repo, fetcher):
        self.repo, self.fetcher = repo, fetcher

    def ids(self) -> set[int]:
        return self.repo.avatar_ids()

    def get(self, github_id: int) -> dict | None:
        return self.repo.avatar(github_id)

    async def refresh(self, github_id: int, url: str | None) -> bool:
        """Fetches or revalidates one photo, at most once a day. Never raises: photos are optional."""
        if not url:
            return False
        meta = await asyncio.to_thread(self.repo.avatar_meta, github_id)
        if meta and meta["checked_at"] > time.time() - REFRESH_SECONDS:
            return False
        same = meta is not None and meta["source_url"] == url
        try:
            result = await self.fetcher.fetch(url, meta["source_etag"] if same else None)
        except AvatarError as error:
            log.info("platform_avatar_skipped github_id=%s reason=%s", github_id, error.code)
            if meta:
                await asyncio.to_thread(self.repo.avatar_checked, github_id)
            return False
        if result is None:
            await asyncio.to_thread(self.repo.avatar_checked, github_id)
            return False
        content, kind, etag = result
        await asyncio.to_thread(self.repo.put_avatar, github_id, url, content, kind, etag)
        return True

    async def refresh_many(self, items: list[tuple[int, str | None]]):
        limit = asyncio.Semaphore(4)

        async def one(github_id, url):
            async with limit:
                await self.refresh(github_id, url)

        await asyncio.gather(*(one(i, u) for i, u in dict(items).items()))
