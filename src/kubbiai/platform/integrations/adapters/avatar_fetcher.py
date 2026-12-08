"""Downloads a photo: allowed hosts only, no credentials, no redirect elsewhere, 256 KB, image bytes."""

from __future__ import annotations

from urllib.parse import urljoin

import httpx

from kubbiai.platform.integrations.application.ports import AvatarError
from kubbiai.platform.integrations.domain.avatars import (
    AVATAR_BYTES,
    TYPES,
    allowed_hosts,
    declared_type_ok,
    permitted,
    sniff,
)

REDIRECTS = 2


class AvatarFetcher:
    def __init__(self, http: httpx.AsyncClient, *, web_url: str, api_url: str):
        self.http = http
        self.allowed = allowed_hosts(web_url, api_url)

    def permitted(self, url: str) -> bool:
        return permitted(url, self.allowed)

    async def fetch(self, url: str, etag: str | None = None) -> tuple[bytes, str, str | None] | None:
        """Returns (bytes, sniffed type, upstream ETag), or None when unchanged (304)."""
        for _ in range(REDIRECTS + 1):
            if not self.permitted(url):
                raise AvatarError("host_not_allowed")
            headers = {"Accept": ", ".join(TYPES)}
            if etag:
                headers["If-None-Match"] = etag
            try:
                async with self.http.stream("GET", url, headers=headers) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code == 304:
                        return None
                    if response.status_code != 200:
                        raise AvatarError(f"http_{response.status_code}")
                    if not declared_type_ok(response.headers.get("content-type", "")):
                        raise AvatarError("invalid_type")
                    length = response.headers.get("content-length", "")
                    if length.isdigit() and int(length) > AVATAR_BYTES:
                        raise AvatarError("too_large")
                    received = bytearray()
                    async for chunk in response.aiter_bytes():
                        received.extend(chunk)
                        if len(received) > AVATAR_BYTES:
                            raise AvatarError("too_large")
                    kind = sniff(bytes(received))
                    if kind is None:
                        raise AvatarError("invalid_type")
                    return bytes(received), kind, response.headers.get("etag")
            except httpx.HTTPError as error:
                raise AvatarError("unavailable:" + type(error).__name__) from None
        raise AvatarError("too_many_redirects")
