"""People's photos: which hosts may serve them and which bytes are an image (pure)."""

from __future__ import annotations

from urllib.parse import urlsplit

AVATAR_BYTES = 256 * 1024
REFRESH_SECONDS = 86400
GITHUB_AVATARS = "avatars.githubusercontent.com"
TYPES = ("image/jpeg", "image/png", "image/webp")


def sniff(content: bytes) -> str | None:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def allowed_hosts(web_url: str, api_url: str) -> dict[str, str]:
    """Host (with port) -> the only scheme accepted: GitHub's avatar CDN and the configured GitHub."""
    allowed = {GITHUB_AVATARS: "https"}
    for configured in (web_url, api_url):
        parts = urlsplit(configured)
        allowed.setdefault(parts.netloc.lower(), parts.scheme)
    return allowed


def permitted(url: str, allowed: dict[str, str]) -> bool:
    parts = urlsplit(url)
    return (
        not parts.username
        and not parts.password
        and parts.hostname is not None
        and allowed.get(parts.netloc.lower()) == parts.scheme
    )


def declared_type_ok(content_type: str) -> bool:
    declared = content_type.split(";")[0].strip().lower()
    return not declared or declared in (*TYPES, "application/octet-stream")
