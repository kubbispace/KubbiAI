"""Meeting ingestion, Google Drive/Meet OAuth, lightweight FFmpeg keyframe extraction,
optional BYO transcription fallback, and read-only AI agent meeting tools.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
import time
from pathlib import Path

from kubbiai.platform.integrations.application.ports import GoogleError, MediaError
from kubbiai.platform.integrations.domain import meetings as rules
from kubbiai.platform.integrations.domain.meetings import to_data_url
from kubbiai.platform.shared.application.ports import Audit, Outbox, UnitOfWork
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Forbidden, Invalid, NotFound
from kubbiai.platform.shared.domain.events import MEETING_INGEST, DomainEvent
from kubbiai.platform.shared.domain.time import iso

log = logging.getLogger("kubbiai.platform.meetings")


class MeetingService:
    def __init__(
        self,
        uow: UnitOfWork,
        repo,  # SqlMeetingRepository (adapters), wired by the composition root
        audit: Audit,
        outbox: Outbox,
        storage,
        google,  # GoogleClient: OAuth, Drive and Meet reads
        media,  # MediaProcessor: FFmpeg frames, audio and transcription
        *,
        demo: bool = False,
        default_concurrency: int = rules.DEFAULT_CONCURRENCY,
    ):
        self.uow = uow
        self.repo = repo
        self.audit = audit
        self.outbox = outbox
        self.storage = storage
        self.google = google
        self.media = media
        self.demo = demo
        self._concurrency_limit = max(1, min(default_concurrency, rules.MAX_CONCURRENCY))
        self._semaphore = asyncio.Semaphore(self._concurrency_limit)
        # Composition ports wired in app.py
        self.teams = None  # team(id), actor(subject)
        self.library = None  # Knowledge Library: create(...)

    def _sync_semaphore(self, limit: int):
        bounded = max(1, min(int(limit or rules.DEFAULT_CONCURRENCY), rules.MAX_CONCURRENCY))
        if bounded != self._concurrency_limit:
            self._concurrency_limit = bounded
            self._semaphore = asyncio.Semaphore(bounded)

    # Google OAuth status & account management --------------------------------------------

    def google_status(self, actor: Actor) -> dict:
        account = self.repo.google_account(actor.subject, include_secrets=False)
        return {
            "configured": self.google.configured,
            "demo": self.demo,
            "ffmpeg_available": self.media.available,
            "scopes": rules.GOOGLE_SCOPES.split(),
            "connected": account is not None,
            "email": account["email"] if account else None,
            "display_name": account["display_name"] if account else None,
            "connected_at": iso(account["connected_at"]) if account else None,
        }

    async def link_google(self, subject: str, code: str, verifier: str, redirect_uri: str) -> dict:
        tokens = await self.google.exchange_code(code, verifier, redirect_uri)
        info = await self.google.userinfo(tokens["access_token"])
        with self.uow.begin() as tx:
            self.repo.upsert_google_account(
                tx,
                subject=subject,
                email=info["email"] or subject,
                display_name=info["name"],
                access_token=tokens["access_token"],
                refresh_token=tokens.get("refresh_token"),
                expires_at=tokens.get("expires_at"),
                scopes=tokens.get("scopes") or rules.GOOGLE_SCOPES,
            )
            self.audit.record(tx, subject, "google_connected", {"email": info["email"]})
        return info

    def demo_connect(self, actor: Actor) -> dict:
        if not self.demo:
            raise Forbidden("demo_only")
        email = f"{actor.subject}@kubbiai.demo" if "@" not in actor.subject else actor.subject
        with self.uow.begin() as tx:
            self.repo.upsert_google_account(
                tx,
                subject=actor.subject,
                email=email,
                display_name=actor.name or actor.subject,
                access_token=rules.DEMO_GOOGLE_TOKEN,
                refresh_token=rules.DEMO_GOOGLE_REFRESH,
                expires_at=time.time() + 86400 * 30,
                scopes=rules.GOOGLE_SCOPES,
            )
            self.audit.record(tx, actor.subject, "google_demo_connected", {"email": email})
        return self.google_status(actor)

    def disconnect_google(self, actor: Actor) -> dict:
        with self.uow.begin() as tx:
            self.repo.delete_google_account(tx, actor.subject)
            self.audit.record(tx, actor.subject, "google_disconnected", {})
        return {"connected": False}

    async def _valid_token(self, subject: str) -> str:
        account = await asyncio.to_thread(self.repo.google_account, subject, include_secrets=True)
        if account is None:
            raise Invalid("google_not_connected")
        token = account["access_token"]
        expires_at = account.get("expires_at")
        if expires_at and expires_at - 120 < time.time():
            refresh = account.get("refresh_token")
            if not refresh:
                raise Invalid("google_token_expired")
            refreshed = await self.google.refresh_token(refresh)
            token = refreshed["access_token"]
            with self.uow.begin() as tx:
                self.repo.update_google_access_token(tx, subject, token, refreshed.get("expires_at"))
        return token

    async def list_drive_files(self, actor: Actor, *, q: str = "") -> dict:
        token = await self._valid_token(actor.subject)
        files = await self.google.list_meet_files(token, q=q)
        return {"data": files}

    # Settings (video mode & optional BYO transcription model) ----------------------------

    def settings_view(self, actor: Actor) -> dict:
        data = self.repo.settings(include_secret=False)
        return {
            **data,
            "updated_at": iso(data.get("updated_at")),
            "ffmpeg_available": self.media.available,
            "can_edit": actor.admin,
        }

    def update_settings(self, actor: Actor, body: dict) -> dict:
        if not actor.admin:
            raise Forbidden("admin_required")
        validated = rules.validate_meeting_settings(body, demo=self.demo)
        api_key = body.get("transcription_api_key")
        clear_key = bool(body.get("clear_transcription_api_key", False))
        if api_key is not None:
            if not isinstance(api_key, str) or len(api_key) > 4000:
                raise Invalid("invalid_credential")
            api_key = api_key.strip() or None
        with self.uow.begin() as tx:
            self.repo.save_settings(
                tx,
                validated,
                api_key=api_key,
                clear_api_key=clear_key,
                updated_by=actor.subject,
            )
            self.audit.record(
                tx,
                actor.subject,
                "meeting_settings_updated",
                {
                    "video_mode": validated["video_mode"],
                    "transcription_enabled": validated["transcription_enabled"],
                    "transcription_model": validated["transcription_model"],
                    "max_keyframes": validated["max_keyframes"],
                    "max_concurrency": validated["max_concurrency"],
                },
            )
        self._sync_semaphore(validated["max_concurrency"])
        return self.settings_view(actor)

    # Meeting views & CRUD ----------------------------------------------------------------

    def _frame_view(self, meeting_id: int, frame: dict) -> dict:
        return {
            "id": frame["id"],
            "timestamp_sec": frame["timestamp_sec"],
            "timestamp": rules.format_timestamp(frame["timestamp_sec"]),
            "media_type": frame["media_type"],
            "width": frame["width"],
            "height": frame["height"],
            "size_bytes": frame["size_bytes"],
            "source": frame["source"],
            "caption": frame.get("caption"),
            "url": f"/kubbi/platform/api/meetings/{meeting_id}/frames/{frame['id']}",
            "created_at": iso(frame["created_at"]),
        }

    def _meeting_view(
        self,
        meeting: dict,
        *,
        frames: list[dict] | None = None,
        frame_count: int | None = None,
        detail: bool = False,
    ) -> dict:
        view = {
            "id": meeting["id"],
            "owner": meeting["owner"],
            "scope": meeting["scope"],
            "team_id": meeting["team_id"],
            "title": meeting["title"],
            "status": meeting["status"],
            "transcript_source": meeting["transcript_source"],
            "has_video": bool(meeting.get("drive_video_file_id") or meeting.get("video_object_key")),
            "has_transcript": bool((meeting.get("transcript_text") or "").strip()),
            "drive_video_file_id": meeting.get("drive_video_file_id"),
            "drive_transcript_file_id": meeting.get("drive_transcript_file_id"),
            "duration_seconds": meeting.get("duration_seconds"),
            "duration": rules.format_timestamp(meeting["duration_seconds"])
            if meeting.get("duration_seconds")
            else None,
            "participants": list(meeting.get("participants") or []),
            "knowledge_resource_id": meeting.get("knowledge_resource_id"),
            "frame_count": len(frames) if frames is not None else (frame_count or 0),
            "warning": meeting.get("warning"),
            "error": meeting.get("error"),
            "started_at": iso(meeting.get("started_at")),
            "created_at": iso(meeting["created_at"]),
            "updated_at": iso(meeting["updated_at"]),
        }
        if detail:
            view["transcript_text"] = meeting.get("transcript_text") or ""
            view["segments"] = list(meeting.get("segments") or [])
            view["frames"] = [self._frame_view(meeting["id"], f) for f in (frames or [])]
        return view

    def _visible(self, actor: Actor, meeting_id: int) -> dict:
        found = self.repo.meeting(meeting_id)
        if found is None or not rules.visible_meeting(found, actor.subject, actor.team_ids, actor.admin):
            raise NotFound("meeting_not_found")
        return found

    def list_meetings(
        self, actor: Actor, *, team_id: int | None = None, status: str | None = None, q: str = ""
    ) -> dict:
        rows = [
            m
            for m in self.repo.meetings_list()
            if rules.visible_meeting(m, actor.subject, actor.team_ids, actor.admin)
        ]
        if team_id is not None:
            rows = [m for m in rows if m["team_id"] == team_id]
        if status:
            rows = [m for m in rows if m["status"] == status]
        needle = q.strip().lower()
        if needle:
            rows = [
                m
                for m in rows
                if needle in m["title"].lower() or needle in (m.get("transcript_text") or "").lower()
            ]
        counts = self.repo.frame_counts([m["id"] for m in rows])
        return {"data": [self._meeting_view(m, frame_count=counts.get(m["id"], 0)) for m in rows]}

    def detail(self, actor: Actor, meeting_id: int) -> dict:
        found = self._visible(actor, meeting_id)
        frames = self.repo.frames(meeting_id)
        return self._meeting_view(found, frames=frames, detail=True)

    def frame_content(self, actor: Actor, meeting_id: int, frame_id: int) -> tuple[bytes, str]:
        self._visible(actor, meeting_id)
        frame = self.repo.frame(meeting_id, frame_id)
        if frame is None:
            raise NotFound("frame_not_found")
        try:
            content = self.storage.get(frame["object_key"])
        except FileNotFoundError:
            raise NotFound("frame_not_found") from None
        return content, frame["media_type"]

    def delete_meeting(self, actor: Actor, meeting_id: int) -> dict:
        found = self._visible(actor, meeting_id)
        if not (
            actor.admin
            or found["owner"] == actor.subject
            or (found["team_id"] and actor.leads(found["team_id"]))
        ):
            raise Forbidden()
        frames = self.repo.frames(meeting_id)
        for frame in frames:
            self.storage.delete(frame["object_key"])
        if found.get("video_object_key"):
            self.storage.delete(found["video_object_key"])
        with self.uow.begin() as tx:
            self.repo.delete_meeting(tx, meeting_id)
            self.audit.record(tx, actor.subject, "meeting_deleted", {"meeting_id": meeting_id})
        return {"deleted": True, "id": meeting_id}

    def import_meeting(self, actor: Actor, body: dict) -> dict:
        data = rules.validate_meeting_import(body)
        if data["scope"] == "team":
            if self.teams is not None and (
                self.teams.team(data["team_id"]) is None or not actor.member_of(data["team_id"])
            ):
                raise Forbidden("not_a_team_member")
        if data["drive_video_file_id"] or data["drive_transcript_file_id"] or data["meet_conference_record"]:
            if self.repo.google_account(actor.subject) is None:
                raise Invalid("google_not_connected")
        with self.uow.begin() as tx:
            meeting_id = self.repo.insert_meeting(
                tx,
                {
                    "owner": actor.subject,
                    "scope": data["scope"],
                    "team_id": data["team_id"],
                    "title": data["title"],
                    "status": "queued",
                    "transcript_source": "manual" if data["transcript_text"] else "none",
                    "drive_video_file_id": data["drive_video_file_id"],
                    "drive_transcript_file_id": data["drive_transcript_file_id"],
                    "meet_conference_record": data["meet_conference_record"],
                    "video_object_key": None,
                    "duration_seconds": None,
                    "participants": data["participants"],
                    "transcript_text": data["transcript_text"],
                    "segments": [],
                    "knowledge_resource_id": None,
                    "warning": None,
                    "error": None,
                    "started_at": time.time(),
                },
            )
            self.outbox.publish(tx, DomainEvent(MEETING_INGEST, {"meeting_id": meeting_id}))
            self.audit.record(
                tx,
                actor.subject,
                "meeting_import_queued",
                {"meeting_id": meeting_id, "scope": data["scope"], "team_id": data["team_id"]},
            )
        return self.detail(actor, meeting_id)

    def upload_meeting(
        self,
        actor: Actor,
        *,
        title: str,
        scope: str = "personal",
        team_id: int | None = None,
        video_bytes: bytes | None = None,
        filename: str = "recording.mp4",
        transcript_text: str = "",
        participants: list[str] | None = None,
    ) -> dict:
        """Imports a direct video upload (MP4/WebM) and/or manual transcript without Google Drive."""
        if not video_bytes and not transcript_text.strip():
            raise Invalid("meeting_source_required")
        if video_bytes and len(video_bytes) > rules.MAX_UPLOAD_VIDEO_BYTES:
            raise Invalid("video_too_large")
        data = rules.validate_meeting_import(
            {
                "title": title,
                "scope": scope,
                "team_id": team_id,
                "transcript_text": transcript_text or ("placeholder" if video_bytes else ""),
                "participants": participants or [],
            }
        )
        if data["scope"] == "team":
            if self.teams is not None and (
                self.teams.team(data["team_id"]) is None or not actor.member_of(data["team_id"])
            ):
                raise Forbidden("not_a_team_member")
        clean_transcript = transcript_text.strip()[: rules.MAX_TRANSCRIPT_CHARS]
        video_key = None
        if video_bytes:
            ext = Path(filename).suffix.lower().lstrip(".")
            if ext not in ("mp4", "webm", "mov", "mkv"):
                ext = "mp4"
            digest = hashlib.sha256(video_bytes).hexdigest()[:24]
            video_key = f"meetings/uploads/{digest}.{ext}"
            self.storage.put(video_key, video_bytes)

        with self.uow.begin() as tx:
            meeting_id = self.repo.insert_meeting(
                tx,
                {
                    "owner": actor.subject,
                    "scope": data["scope"],
                    "team_id": data["team_id"],
                    "title": data["title"],
                    "status": "queued",
                    "transcript_source": "manual" if clean_transcript else "none",
                    "drive_video_file_id": None,
                    "drive_transcript_file_id": None,
                    "meet_conference_record": None,
                    "video_object_key": video_key,
                    "duration_seconds": None,
                    "participants": data["participants"],
                    "transcript_text": clean_transcript,
                    "segments": [],
                    "knowledge_resource_id": None,
                    "warning": None,
                    "error": None,
                    "started_at": time.time(),
                },
            )
            self.outbox.publish(tx, DomainEvent(MEETING_INGEST, {"meeting_id": meeting_id}))
            self.audit.record(
                tx,
                actor.subject,
                "meeting_upload_queued",
                {"meeting_id": meeting_id, "has_video": bool(video_key)},
            )
        return self.detail(actor, meeting_id)

    # Asynchronous Outbox Worker ----------------------------------------------------------

    async def ingest(self, event):
        """Processes one meeting asynchronously under a strict concurrency semaphore."""
        payload = event.data if hasattr(event, "data") else (event.get("data") or event)
        meeting_id = int((payload or {}).get("meeting_id") or 0)
        if meeting_id <= 0:
            return
        settings = await asyncio.to_thread(self.repo.settings, include_secret=True)
        self._sync_semaphore(settings.get("max_concurrency", rules.DEFAULT_CONCURRENCY))

        async with self._semaphore:
            await self._process_meeting(meeting_id, settings)

    async def _process_meeting(self, meeting_id: int, settings: dict):
        meeting = await asyncio.to_thread(self.repo.meeting, meeting_id)
        if meeting is None:
            return
        with self.uow.begin() as tx:
            self.repo.update_meeting(tx, meeting_id, {"status": "processing", "error": None})

        warnings: list[str] = []
        transcript_text = (meeting.get("transcript_text") or "").strip()
        segments: list[dict] = list(meeting.get("segments") or [])
        transcript_source = meeting.get("transcript_source") or "none"
        duration_seconds = meeting.get("duration_seconds")

        try:
            token: str | None = None
            needs_google = bool(
                meeting.get("drive_transcript_file_id")
                or meeting.get("meet_conference_record")
                or meeting.get("drive_video_file_id")
            )
            if needs_google:
                token = await self._valid_token(meeting["owner"])

            # 1. Prefer Google's native transcript (zero audio CPU cost!)
            if not transcript_text and meeting.get("meet_conference_record") and token:
                entries = await self.google.list_transcript_entries(token, meeting["meet_conference_record"])
                if entries:
                    transcript_text, segments = rules.parse_google_transcript_entries(entries)
                    transcript_source = "google_native"

            if not transcript_text and meeting.get("drive_transcript_file_id") and token:
                raw_doc = await self.google.export_doc_text(token, meeting["drive_transcript_file_id"])
                transcript_text, segments = rules.parse_transcript_text(raw_doc)
                if transcript_text:
                    transcript_source = "google_native"
            elif transcript_text and not segments:
                transcript_text, segments = rules.parse_transcript_text(transcript_text)

            # 2. Download video to ephemeral tmp dir (deleted automatically on exit!)
            has_video = bool(meeting.get("drive_video_file_id") or meeting.get("video_object_key"))
            if has_video:
                with tempfile.TemporaryDirectory(prefix=f"kubbiai-meet-{meeting_id}-") as tmp:
                    tmp_dir = Path(tmp)
                    video_path = tmp_dir / "recording.mp4"
                    if meeting.get("video_object_key"):
                        video_path.write_bytes(
                            await asyncio.to_thread(self.storage.get, meeting["video_object_key"])
                        )
                    elif meeting.get("drive_video_file_id") and token:
                        await self.google.download_video_to_path(
                            token,
                            meeting["drive_video_file_id"],
                            video_path,
                            media_processor=self.media,
                        )

                    if video_path.exists() and video_path.stat().st_size > 0:
                        duration_seconds = await self.media.probe_duration(video_path) or duration_seconds

                        # 2a. Optional BYO transcription fallback ONLY when native transcript is missing
                        if not transcript_text:
                            if settings.get("transcription_enabled") and settings.get(
                                "transcription_base_url"
                            ):
                                if self.media.available:
                                    audio_path, mime = await self.media.extract_audio_compact(
                                        video_path, tmp_dir / "audio"
                                    )
                                    transcript_text, segments = await self.media.transcribe_audio(
                                        audio_path,
                                        mime,
                                        base_url=settings["transcription_base_url"],
                                        model=settings["transcription_model"],
                                        api_key=settings.get("transcription_api_key"),
                                        language=settings.get("transcription_language") or "",
                                    )
                                    transcript_source = "byo_transcription"
                                else:
                                    warnings.append("ffmpeg_not_installed_for_audio_fallback")
                            else:
                                warnings.append("missing_transcript_no_fallback_model")

                        # 2b. Lightweight FFmpeg keyframe extraction (`-skip_frame nokey`)
                        if settings.get("video_mode") == "ffmpeg_keyframes":
                            if self.media.available:
                                extracted = await self.media.extract_keyframes_light(
                                    video_path,
                                    tmp_dir / "frames",
                                    max_frames=int(settings.get("max_keyframes") or rules.DEFAULT_KEYFRAMES),
                                )
                                with self.uow.begin() as tx:
                                    for idx, frame in enumerate(extracted):
                                        sec = int(frame["timestamp_sec"])
                                        obj_key = f"meetings/{meeting_id}/kf_{idx:03d}_{sec}.{frame['ext']}"
                                        self.storage.put(obj_key, frame["content"])
                                        self.repo.insert_frame(
                                            tx,
                                            {
                                                "meeting_id": meeting_id,
                                                "timestamp_sec": frame["timestamp_sec"],
                                                "object_key": obj_key,
                                                "media_type": frame["media_type"],
                                                "width": frame["width"],
                                                "height": frame["height"],
                                                "size_bytes": frame["size_bytes"],
                                                "source": "keyframe",
                                                "caption": frame.get("caption"),
                                            },
                                        )
                            else:
                                warnings.append("ffmpeg_not_installed")

            status = "ready" if transcript_text else ("partial" if has_video else "failed")
            warning_text = "; ".join(warnings)[:400] if warnings else None

            # Update meeting record first
            with self.uow.begin() as tx:
                self.repo.update_meeting(
                    tx,
                    meeting_id,
                    {
                        "status": status,
                        "transcript_source": transcript_source,
                        "duration_seconds": duration_seconds,
                        "transcript_text": transcript_text,
                        "segments": segments,
                        "warning": warning_text,
                        "error": None,
                    },
                )

            # 3. Publish structured meeting document into Knowledge Library (FTS + pgvector + ACL!)
            updated = await asyncio.to_thread(self.repo.meeting, meeting_id)
            frames = await asyncio.to_thread(self.repo.frames, meeting_id)
            if updated is not None and self.library is not None and not updated.get("knowledge_resource_id"):
                resource_id = await asyncio.to_thread(self._index_in_library, updated, frames)
                if resource_id:
                    with self.uow.begin() as tx:
                        self.repo.update_meeting(tx, meeting_id, {"knowledge_resource_id": resource_id})

            with self.uow.begin() as tx:
                self.audit.record(
                    tx,
                    meeting["owner"],
                    "meeting_ingested",
                    {
                        "meeting_id": meeting_id,
                        "status": status,
                        "transcript_source": transcript_source,
                        "frames": len(frames),
                    },
                )
        except (GoogleError, MediaError, Invalid) as error:
            code = getattr(error, "code", str(error))[:400]
            log.warning("meeting_ingest_failed id=%s code=%s", meeting_id, code)
            with self.uow.begin() as tx:
                self.repo.update_meeting(tx, meeting_id, {"status": "failed", "error": code})
        except Exception:  # noqa: BLE001
            log.exception("meeting_ingest_error id=%s", meeting_id)
            with self.uow.begin() as tx:
                self.repo.update_meeting(
                    tx, meeting_id, {"status": "failed", "error": "internal_ingest_error"}
                )

    def _index_in_library(self, meeting: dict, frames: list[dict]) -> int | None:
        if self.library is None:
            return None
        owner = meeting["owner"]
        if self.teams is not None:
            actor = self.teams.actor(owner)
        else:
            roles = {meeting["team_id"]: "dev"} if meeting.get("team_id") else {}
            actor = Actor(owner, False, roles, owner)
        md = rules.build_meeting_markdown(meeting, frames)
        created = self.library.create(
            actor,
            {
                "kind": "document",
                "title": f"Meeting: {meeting['title']}"[:200],
                "description": (
                    f"Meeting transcript & {len(frames)} extracted keyframes "
                    f"(source: {meeting.get('transcript_source') or 'none'})"
                )[:300],
                "scope": meeting["scope"],
                "team_id": meeting["team_id"],
                "tags": ["meeting", "google-meet", meeting.get("transcript_source") or "none"],
                "metadata": {"meeting_id": str(meeting["id"])},
                "content_md": md,
            },
        )
        return created["id"]

    # On-demand frame inspection (`ffmpeg -ss <timestamp>`) -------------------------------

    async def inspect_frame(self, actor: Actor, meeting_id: int, timestamp_value) -> dict:
        """Returns the closest cached keyframe (within ±3s) or fast-seeks the video via FFmpeg
        (`-ss` before `-i`) in <1s and stores the resulting frame."""
        meeting = await asyncio.to_thread(self._visible, actor, meeting_id)
        ts = rules.parse_timestamp(timestamp_value)
        existing_frames = await asyncio.to_thread(self.repo.frames, meeting_id)

        # Reuse cached frame if already within tolerance
        for frame in existing_frames:
            if abs(float(frame["timestamp_sec"]) - ts) <= rules.FRAME_MATCH_TOLERANCE_SECONDS:
                raw = await asyncio.to_thread(self.storage.get, frame["object_key"])
                return {
                    "frame": self._frame_view(meeting_id, frame),
                    "cached": True,
                    "image_data_url": to_data_url(raw, frame["media_type"]),
                }

        has_video = bool(meeting.get("video_object_key") or meeting.get("drive_video_file_id"))
        if not has_video:
            raise Invalid("meeting_has_no_video")
        if not self.media.available:
            raise Invalid("ffmpeg_not_installed")

        with tempfile.TemporaryDirectory(prefix=f"kubbiai-inspect-{meeting_id}-") as tmp:
            tmp_dir = Path(tmp)
            video_path = tmp_dir / "recording.mp4"
            if meeting.get("video_object_key"):
                video_path.write_bytes(await asyncio.to_thread(self.storage.get, meeting["video_object_key"]))
            else:
                token = await self._valid_token(meeting["owner"])
                await self.google.download_video_to_path(
                    token, meeting["drive_video_file_id"], video_path, media_processor=self.media
                )

            extracted = await self.media.extract_frame_at(video_path, ts, tmp_dir / "inspect")
            obj_key = f"meetings/{meeting_id}/inspect_{int(ts * 100)}_{int(time.time())}.{extracted['ext']}"
            self.storage.put(obj_key, extracted["content"])
            with self.uow.begin() as tx:
                frame_id = self.repo.insert_frame(
                    tx,
                    {
                        "meeting_id": meeting_id,
                        "timestamp_sec": extracted["timestamp_sec"],
                        "object_key": obj_key,
                        "media_type": extracted["media_type"],
                        "width": extracted["width"],
                        "height": extracted["height"],
                        "size_bytes": extracted["size_bytes"],
                        "source": "on_demand",
                        "caption": extracted["caption"],
                    },
                )
            saved = await asyncio.to_thread(self.repo.frame, meeting_id, frame_id)
            return {
                "frame": self._frame_view(meeting_id, saved),
                "cached": False,
                "image_data_url": to_data_url(extracted["content"], extracted["media_type"]),
            }

    # Read-only AI Agent Tools ------------------------------------------------------------

    def has_visible_meetings(self, subject: str, team_ids) -> bool:
        for m in self.repo.meetings_list():
            if rules.visible_meeting(m, subject, team_ids, False):
                return True
        return False

    async def agent_call(self, action: str, subject: str, team_ids, arguments: dict) -> dict:
        actor = Actor(subject, False, dict.fromkeys(team_ids, "dev"), subject)
        if action == "list":
            q = str(arguments.get("query") or "")
            data = await asyncio.to_thread(self.list_meetings, actor, q=q)
            items = [
                {
                    "id": m["id"],
                    "title": m["title"],
                    "status": m["status"],
                    "transcript_source": m["transcript_source"],
                    "has_video": m["has_video"],
                    "frame_count": m["frame_count"],
                    "duration": m["duration"],
                    "participants": m["participants"],
                    "knowledge_resource_id": m["knowledge_resource_id"],
                }
                for m in data["data"][:20]
            ]
            return {"items": items}

        meeting_id = arguments.get("meeting_id")
        if not isinstance(meeting_id, int) or isinstance(meeting_id, bool) or meeting_id <= 0:
            raise Invalid("invalid_meeting_id")

        if action == "read_transcript":
            meeting = await asyncio.to_thread(self._visible, actor, meeting_id)
            frames = await asyncio.to_thread(self.repo.frames, meeting_id)
            start_sec = (
                rules.parse_timestamp(arguments["start_time"])
                if arguments.get("start_time") not in (None, "")
                else None
            )
            end_sec = (
                rules.parse_timestamp(arguments["end_time"])
                if arguments.get("end_time") not in (None, "")
                else None
            )
            excerpt = rules.extract_transcript_excerpt(
                meeting.get("segments") or [],
                meeting.get("transcript_text") or "",
                query=arguments.get("query"),
                start_sec=start_sec,
                end_sec=end_sec,
            )
            nearby_frames = [
                {
                    "frame_id": f["id"],
                    "timestamp": rules.format_timestamp(f["timestamp_sec"]),
                    "timestamp_sec": f["timestamp_sec"],
                    "caption": f.get("caption"),
                }
                for f in frames
                if (start_sec is None or float(f["timestamp_sec"]) >= start_sec - 5)
                and (end_sec is None or float(f["timestamp_sec"]) <= end_sec + 5)
            ]
            return {
                "meeting_id": meeting["id"],
                "title": meeting["title"],
                "transcript_source": meeting["transcript_source"],
                "participants": meeting.get("participants") or [],
                "has_video": bool(meeting.get("drive_video_file_id") or meeting.get("video_object_key")),
                "warning": meeting.get("warning"),
                "keyframes": nearby_frames[:30],
                **excerpt,
            }

        if action == "inspect_frame":
            ts = arguments.get("timestamp")
            inspected = await self.inspect_frame(actor, meeting_id, ts)
            return {
                "meeting_id": meeting_id,
                "frame": inspected["frame"],
                "cached": inspected["cached"],
                "image_data_url": inspected["image_data_url"],
            }

        raise Invalid("unknown_meeting_tool")
