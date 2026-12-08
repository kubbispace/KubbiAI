"""HTTP routes for Google Meet / Drive OAuth (least-privilege `drive.meet.readonly`),
meeting video/transcription settings, meeting imports/uploads, and on-demand frame inspection.
"""

from __future__ import annotations

import secrets
import time
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field

from kubbiai.auth import AuthenticationError
from kubbiai.gateway_store import hashed
from kubbiai.platform.integrations.adapters.google_client import GoogleError
from kubbiai.platform.integrations.application.meetings import MeetingService
from kubbiai.platform.shared.adapters.http import API, Web, call, number, parse
from kubbiai.platform.shared.domain.errors import Invalid, NotFound, Unauthenticated
from kubbiai.policy import Denied

LINK_SECONDS = 600
RETURNS = ("integracoes", "boas-vindas")


class MeetingSettingsIn(BaseModel):
    transcription_enabled: bool = False
    transcription_base_url: str = Field(default="", max_length=300)
    transcription_model: str = Field(default="", max_length=160)
    transcription_language: str = Field(default="", max_length=16)
    transcription_api_key: str | None = Field(default=None, max_length=4000)
    clear_transcription_api_key: bool = False
    video_mode: str = Field(default="ffmpeg_keyframes", max_length=24)
    max_keyframes: int = Field(default=20, ge=1, le=30)
    max_concurrency: int = Field(default=2, ge=1, le=8)


class MeetingImportIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    scope: str = Field(default="personal", max_length=12)
    team_id: int | None = None
    drive_video_file_id: str | None = Field(default=None, max_length=200)
    drive_transcript_file_id: str | None = Field(default=None, max_length=200)
    meet_conference_record: str | None = Field(default=None, max_length=200)
    transcript_text: str = Field(default="", max_length=500_000)
    participants: list[str] = Field(default_factory=list, max_length=100)


class InspectFrameIn(BaseModel):
    timestamp: str | int | float


def install_meeting_routes(app, gateway, web: Web, service: MeetingService):
    # Per-user Google Workspace OAuth (state + PKCE bound to session & origin) -----------

    @app.get(API + "/google/connect")
    async def google_connect(request: Request):
        await web.actor(request)

        def start():
            try:
                token, data = gateway.session(request)
            except (Denied, ValueError, AuthenticationError):
                raise Unauthenticated() from None
            if not service.google.configured:
                raise NotFound("google_not_configured")
            back = request.query_params.get("return", "integracoes")
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            gateway.store.put(
                "google_link",
                {
                    "subject": data["subject"],
                    "session": hashed(token),
                    "verifier": verifier,
                    "return": back if back in RETURNS else "integracoes",
                    "origin": gateway.origin(request),
                },
                time.time() + LINK_SECONDS,
                key=state,
            )
            return service.google.authorize_url(
                gateway.origin(request) + "/kubbi/platform/google/callback", state, verifier
            )

        return RedirectResponse(await call(start), status_code=302)

    @app.get("/kubbi/platform/google/callback")
    async def google_callback(request: Request, code: str = "", state: str = ""):
        try:
            token, data = await call(gateway.session, request, csrf=False)
        except (Denied, ValueError, AuthenticationError):
            return RedirectResponse("/kubbi/login?next=/kubbi/app/integracoes", status_code=302)

        def validate(record):
            if (
                record["subject"] != data["subject"]
                or not secrets.compare_digest(record["session"], hashed(token))
                or record["origin"] != gateway.origin(request)
            ):
                raise Denied()

        try:
            record = await call(gateway.store.take, "google_link", state, validate)
        except (ValueError, Denied):
            return RedirectResponse("/kubbi/app/integracoes?" + urlencode({"google": "invalid_state"}), 302)
        back = "/kubbi/app/" + record["return"]
        if not code:
            return RedirectResponse(back + "?" + urlencode({"google": "cancelled"}), 302)
        try:
            await service.link_google(
                data["subject"],
                code,
                record["verifier"],
                record["origin"] + "/kubbi/platform/google/callback",
            )
        except GoogleError as error:
            return RedirectResponse(back + "?" + urlencode({"google": error.code}), 302)
        return RedirectResponse(back + "?google=connected", 302)

    @app.get(API + "/integrations/google")
    async def google_status(request: Request):
        actor = await web.actor(request)
        return await call(service.google_status, actor)

    @app.post(API + "/integrations/google/demo-connect")
    async def google_demo_connect(request: Request):
        actor = await web.actor(request)
        return await call(service.demo_connect, actor)

    @app.delete(API + "/me/google")
    async def google_disconnect(request: Request):
        actor = await web.actor(request)
        return await call(service.disconnect_google, actor)

    @app.get(API + "/integrations/google/drive-files")
    async def google_drive_files(request: Request):
        actor = await web.actor(request)
        q = request.query_params.get("q", "")
        try:
            return await service.list_drive_files(actor, q=q)
        except GoogleError as error:
            raise Invalid(error.code) from None

    # Video & BYO Transcription settings --------------------------------------------------

    @app.get(API + "/integrations/meetings/settings")
    async def get_settings(request: Request):
        actor = await web.actor(request)
        return await call(service.settings_view, actor)

    @app.put(API + "/integrations/meetings/settings")
    async def put_settings(request: Request):
        actor = await web.actor(request)
        body = await parse(request, MeetingSettingsIn)
        return await call(service.update_settings, actor, body.model_dump())

    # Meetings & Frames -------------------------------------------------------------------

    @app.get(API + "/meetings")
    async def list_meetings(request: Request):
        actor = await web.actor(request)
        team_param = request.query_params.get("team_id")
        team_id = number(team_param) if team_param else None
        status = request.query_params.get("status") or None
        q = request.query_params.get("q") or ""
        return await call(service.list_meetings, actor, team_id=team_id, status=status, q=q)

    @app.post(API + "/meetings/import", status_code=201)
    async def import_meeting(request: Request):
        actor = await web.actor(request)
        body = await parse(request, MeetingImportIn)
        return await call(service.import_meeting, actor, body.model_dump())

    @app.post(API + "/meetings/upload", status_code=201)
    async def upload_meeting(request: Request):
        actor = await web.actor(request)
        form = await request.form()
        title = str(form.get("title") or "").strip()
        scope = str(form.get("scope") or "personal").strip()
        raw_team = form.get("team_id")
        team_id = number(str(raw_team)) if raw_team not in (None, "") else None
        transcript_text = str(form.get("transcript_text") or "")
        raw_participants = str(form.get("participants") or "")
        participants = [p.strip() for p in raw_participants.split(",") if p.strip()]
        upload = form.get("video")
        video_bytes = None
        filename = "recording.mp4"
        if upload is not None and hasattr(upload, "read"):
            video_bytes = await upload.read()
            filename = getattr(upload, "filename", None) or "recording.mp4"
        return await call(
            service.upload_meeting,
            actor,
            title=title,
            scope=scope,
            team_id=team_id,
            video_bytes=video_bytes,
            filename=filename,
            transcript_text=transcript_text,
            participants=participants,
        )

    @app.get(API + "/meetings/{meeting_id}")
    async def get_meeting(meeting_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.detail, actor, number(meeting_id))

    @app.delete(API + "/meetings/{meeting_id}")
    async def delete_meeting(meeting_id: str, request: Request):
        actor = await web.actor(request)
        return await call(service.delete_meeting, actor, number(meeting_id))

    @app.get(API + "/meetings/{meeting_id}/frames/{frame_id}")
    async def get_frame(meeting_id: str, frame_id: str, request: Request):
        actor = await web.actor(request)
        content, media_type = await call(service.frame_content, actor, number(meeting_id), number(frame_id))
        return Response(
            content=content,
            media_type=media_type,
            headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
        )

    @app.post(API + "/meetings/{meeting_id}/inspect-frame")
    async def inspect_frame(meeting_id: str, request: Request):
        actor = await web.actor(request)
        body = await parse(request, InspectFrameIn)
        result = await service.inspect_frame(actor, number(meeting_id), body.timestamp)
        return {"frame": result["frame"], "cached": result["cached"]}
