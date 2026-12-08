"""Google Workspace (Drive Meet artifacts + Meet REST API v2) OAuth 2.0 & HTTP client.

Uses least-privilege scopes (`drive.meet.readonly`, `meetings.space.readonly`, `calendar.readonly`).
In demo mode, exposes realistic synthetic Meet recordings and transcripts so users can test the
full meeting-to-spec pipeline without Google Cloud credentials.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

from kubbiai.platform.integrations.application.ports import GoogleError
from kubbiai.platform.integrations.domain.meetings import (
    DEMO_GOOGLE_TOKEN,
    GOOGLE_SCOPES,
    MAX_VIDEO_BYTES,
    pkce_challenge,
)

DEMO_DRIVE_MEETINGS = [
    {
        "id": "demo-meet-checkout-v2",
        "title": "Checkout v2 Discovery & Figma Walkthrough",
        "started_at": "2026-12-06T14:00:00Z",
        "participants": ["Fernanda Lima (PO)", "Bob Silva (Dev)", "Alice Chen (Staff Eng)"],
        "drive_transcript_file_id": "demo-doc-checkout-v2",
        "drive_video_file_id": "demo-vid-checkout-v2",
        "has_transcript": True,
        "has_video": True,
        "demo_variant": "checkout",
    },
    {
        "id": "demo-meet-payments-postmortem",
        "title": "Incident Postmortem — Payments Webhook Timeout (Video Only)",
        "started_at": "2026-12-06T17:30:00Z",
        "participants": ["Diego Ferraz (SecOps)", "Bob Silva (Dev)"],
        "drive_transcript_file_id": None,
        "drive_video_file_id": "demo-vid-payments-postmortem",
        "has_transcript": False,
        "has_video": True,
        "demo_variant": "postmortem",
    },
]

DEMO_TRANSCRIPTS = {
    "demo-doc-checkout-v2": (
        "[00:00] Fernanda Lima (PO): Welcome everyone. Goal of Checkout v2 is reducing card-decline "
        "drop-off by supporting instant PIX fallback and saved cards.\n"
        "[00:02] Bob Silva (Dev): Looking at the Figma screen shared right now, the payment selector "
        "needs three explicit states: loading, retryable_decline, and pix_qr_ready.\n"
        "[00:04] Alice Chen (Staff Eng): Agreed. Requirement: every checkout submit must send an "
        "Idempotency-Key header, and webhook reconciliation must complete under 5 seconds p95.\n"
        "[00:05] Fernanda Lima (PO): Out of scope for v2: international multi-currency billing. "
        "Open question: confirm legal retention period for failed payment telemetry with Compliance."
    ),
}


class GoogleClient:
    def __init__(self, config, *, transport=None, verify=True, demo: bool = False):
        self.client_id = getattr(config, "platform_google_client_id", "") or ""
        self.client_secret_file: Path | None = getattr(config, "platform_google_client_secret_file", None)
        self.oauth_url = (
            getattr(config, "platform_google_oauth_url", "https://accounts.google.com/o/oauth2/v2/auth")
        ).rstrip("/")
        self.token_url = (
            getattr(config, "platform_google_token_url", "https://oauth2.googleapis.com/token")
        ).rstrip("/")
        self.api_url = (getattr(config, "platform_google_api_url", "https://www.googleapis.com")).rstrip("/")
        self.meet_api_url = (
            getattr(config, "platform_google_meet_api_url", "https://meet.googleapis.com")
        ).rstrip("/")
        self.demo = demo
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            timeout=httpx.Timeout(30, connect=10),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret_file)

    async def aclose(self):
        await self.http.aclose()

    async def _client_secret(self) -> str:
        if not self.client_secret_file:
            raise GoogleError("google_not_configured")
        return (await asyncio.to_thread(self.client_secret_file.read_text, encoding="utf-8")).strip()

    def authorize_url(self, redirect_uri: str, state: str, verifier: str) -> str:
        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": f"openid email profile {GOOGLE_SCOPES}",
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
        return f"{self.oauth_url}?{urlencode(params)}"

    async def exchange_code(self, code: str, verifier: str, redirect_uri: str) -> dict:
        secret = await self._client_secret()
        try:
            response = await self.http.post(
                self.token_url,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": self.client_id,
                    "client_secret": secret,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                },
            )
        except httpx.HTTPError as error:
            raise GoogleError("google_token_unreachable:" + type(error).__name__) from None
        if response.status_code >= 400:
            raise GoogleError(f"google_token_http_{response.status_code}", response.status_code)
        data = response.json()
        if not data.get("access_token"):
            raise GoogleError("google_missing_access_token")
        return {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token"),
            "expires_at": time.time() + float(data.get("expires_in") or 3600),
            "scopes": str(data.get("scope") or GOOGLE_SCOPES),
        }

    async def refresh_token(self, refresh_token: str) -> dict:
        secret = await self._client_secret()
        try:
            response = await self.http.post(
                self.token_url,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": self.client_id,
                    "client_secret": secret,
                },
            )
        except httpx.HTTPError as error:
            raise GoogleError("google_refresh_unreachable:" + type(error).__name__) from None
        if response.status_code >= 400:
            raise GoogleError(f"google_refresh_http_{response.status_code}", response.status_code)
        data = response.json()
        if not data.get("access_token"):
            raise GoogleError("google_missing_access_token")
        return {
            "access_token": data["access_token"],
            "expires_at": time.time() + float(data.get("expires_in") or 3600),
        }

    async def userinfo(self, access_token: str) -> dict:
        try:
            response = await self.http.get(
                f"{self.api_url}/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.HTTPError as error:
            raise GoogleError("google_userinfo_unreachable:" + type(error).__name__) from None
        if response.status_code >= 400:
            raise GoogleError(f"google_userinfo_http_{response.status_code}", response.status_code)
        data = response.json()
        return {
            "email": str(data.get("email") or "")[:254],
            "name": str(data.get("name") or data.get("email") or "Google User")[:120],
        }

    async def list_meet_files(self, access_token: str, *, q: str = "", limit: int = 30) -> list[dict]:
        """Lists Google Meet recordings & transcripts visible to the user (`drive.meet.readonly`)."""
        if self.demo and access_token == DEMO_GOOGLE_TOKEN:
            term = q.strip().lower()
            return [item for item in DEMO_DRIVE_MEETINGS if not term or term in item["title"].lower()]
        query_parts = [
            "trashed = false",
            "(mimeType = 'application/vnd.google-apps.document' or mimeType contains 'video/')",
        ]
        if q.strip():
            safe = q.strip().replace("\\", "").replace("'", "")[:100]
            query_parts.append(f"name contains '{safe}'")
        params = {
            "q": " and ".join(query_parts),
            "orderBy": "modifiedTime desc",
            "pageSize": str(min(max(limit, 1), 50)),
            "fields": "files(id,name,mimeType,modifiedTime,size,webViewLink)",
            "includeItemsFromAllDrives": "true",
            "supportsAllDrives": "true",
        }
        try:
            response = await self.http.get(
                f"{self.api_url}/drive/v3/files",
                headers={"Authorization": f"Bearer {access_token}"},
                params=params,
            )
        except httpx.HTTPError as error:
            raise GoogleError("google_drive_unreachable:" + type(error).__name__) from None
        if response.status_code >= 400:
            raise GoogleError(f"google_drive_http_{response.status_code}", response.status_code)
        files = response.json().get("files") or []
        return [
            {
                "id": f["id"],
                "title": f.get("name") or f["id"],
                "mime_type": f.get("mimeType") or "",
                "started_at": f.get("modifiedTime"),
                "size": int(f["size"]) if str(f.get("size", "")).isdigit() else None,
                "has_transcript": f.get("mimeType") == "application/vnd.google-apps.document",
                "has_video": str(f.get("mimeType") or "").startswith("video/"),
                "drive_transcript_file_id": (
                    f["id"] if f.get("mimeType") == "application/vnd.google-apps.document" else None
                ),
                "drive_video_file_id": (
                    f["id"] if str(f.get("mimeType") or "").startswith("video/") else None
                ),
            }
            for f in files
        ]

    async def export_doc_text(self, access_token: str, file_id: str) -> str:
        """Exports a Google Docs Meet transcript or 'Take notes for me' document as plain text."""
        if self.demo and access_token == DEMO_GOOGLE_TOKEN:
            if file_id in DEMO_TRANSCRIPTS:
                return DEMO_TRANSCRIPTS[file_id]
            raise GoogleError("google_doc_not_found", 404)
        try:
            response = await self.http.get(
                f"{self.api_url}/drive/v3/files/{file_id}/export",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"mimeType": "text/plain"},
            )
        except httpx.HTTPError as error:
            raise GoogleError("google_export_unreachable:" + type(error).__name__) from None
        if response.status_code == 403:
            raise GoogleError("google_drive_forbidden_organizer_required", 403)
        if response.status_code >= 400:
            raise GoogleError(f"google_export_http_{response.status_code}", response.status_code)
        return response.text

    async def list_transcript_entries(self, access_token: str, conference_record: str) -> list[dict]:
        """Reads structured speaker/timestamp entries from Google Meet REST API v2."""
        if self.demo and access_token == DEMO_GOOGLE_TOKEN:
            return []
        headers = {"Authorization": f"Bearer {access_token}"}
        try:
            tr_resp = await self.http.get(
                f"{self.meet_api_url}/v2/{conference_record}/transcripts", headers=headers
            )
            if tr_resp.status_code >= 400:
                raise GoogleError(f"google_meet_http_{tr_resp.status_code}", tr_resp.status_code)
            transcripts = tr_resp.json().get("transcripts") or []
            if not transcripts:
                return []
            name = transcripts[0]["name"]
            entries_resp = await self.http.get(
                f"{self.meet_api_url}/v2/{name}/entries", headers=headers, params={"pageSize": "100"}
            )
            if entries_resp.status_code >= 400:
                raise GoogleError(
                    f"google_meet_entries_http_{entries_resp.status_code}", entries_resp.status_code
                )
            return entries_resp.json().get("transcriptEntries") or []
        except httpx.HTTPError as error:
            raise GoogleError("google_meet_unreachable:" + type(error).__name__) from None

    async def download_video_to_path(
        self, access_token: str, file_id: str, dest: Path, *, media_processor=None
    ) -> Path:
        """Streams a Google Drive video recording to a temporary local path with a hard size cap."""
        if self.demo and access_token == DEMO_GOOGLE_TOKEN:
            if media_processor is None:
                raise GoogleError("media_processor_required")
            variant = "postmortem" if "postmortem" in file_id else "checkout"
            return await media_processor.generate_demo_video(dest, variant=variant)

        await asyncio.to_thread(dest.parent.mkdir, parents=True, exist_ok=True)
        total = 0
        chunks: list[bytes] = []
        try:
            async with self.http.stream(
                "GET",
                f"{self.api_url}/drive/v3/files/{file_id}",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"alt": "media", "supportsAllDrives": "true"},
            ) as response:
                if response.status_code == 403:
                    raise GoogleError("google_drive_forbidden_organizer_required", 403)
                if response.status_code >= 400:
                    raise GoogleError(f"google_download_http_{response.status_code}", response.status_code)
                async for chunk in response.aiter_bytes(chunk_size=256 * 1024):
                    total += len(chunk)
                    if total > MAX_VIDEO_BYTES:
                        raise GoogleError("video_too_large")
                    chunks.append(chunk)
                    if len(chunks) >= 16:
                        batch = b"".join(chunks)
                        chunks.clear()
                        await asyncio.to_thread(_append_bytes, dest, batch)
                if chunks:
                    await asyncio.to_thread(_append_bytes, dest, b"".join(chunks))
        except httpx.HTTPError as error:
            await asyncio.to_thread(dest.unlink, missing_ok=True)
            raise GoogleError("google_download_unreachable:" + type(error).__name__) from None
        except GoogleError:
            await asyncio.to_thread(dest.unlink, missing_ok=True)
            raise
        return dest


def _append_bytes(path: Path, data: bytes) -> None:
    with open(path, "ab") as handle:
        handle.write(data)
