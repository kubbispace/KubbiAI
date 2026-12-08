"""Google Meet / Drive meeting ingestion, lightweight FFmpeg keyframes, optional BYO audio
transcription fallback, ACL isolation, and multimodal Chat/Agent frame inspection."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from kubbiai.platform.integrations.adapters.media_processor import MediaProcessor
from kubbiai.platform.integrations.adapters.tables import meeting_settings
from kubbiai.platform.integrations.domain.meetings import (
    extract_transcript_excerpt,
    format_timestamp,
    parse_timestamp,
    parse_transcript_text,
    validate_meeting_settings,
    visible_meeting,
)
from kubbiai.platform.shared.domain.errors import Invalid
from tests.platform_fixtures import (  # noqa: F401 - fixtures
    ADMIN,
    OTHER,
    THIRD,
    completion,
    organization,
    platform,
    real_model,
)


def test_meeting_domain_rules_and_parsers():
    assert parse_timestamp("00:14:22") == 862.0
    assert parse_timestamp("14:22") == 862.0
    assert parse_timestamp(45) == 45.0
    assert format_timestamp(862) == "14:22"
    assert format_timestamp(3665) == "01:01:05"
    with pytest.raises(Invalid):
        parse_timestamp("-5")
    with pytest.raises(Invalid):
        parse_timestamp("00:99")

    # WebVTT parsing
    vtt = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:04.000\n"
        "Fernanda: Checkout v2 needs instant PIX fallback.\n\n"
        "00:00:05.000 --> 00:00:09.000\n"
        "Bob: Let's add an Idempotency-Key header.\n"
    )
    formatted, segments = parse_transcript_text(vtt)
    assert len(segments) == 2
    assert segments[0]["speaker"] == "Fernanda"
    assert segments[0]["start_sec"] == 1.0
    assert "[00:05] Bob:" in formatted

    # Keyword + time window excerpting
    excerpt = extract_transcript_excerpt(segments, formatted, query="Idempotency-Key")
    assert "Idempotency-Key" in excerpt["excerpt"]
    assert excerpt["total_segments"] == 2

    # Settings validation: HTTPS required outside demo mode
    with pytest.raises(Invalid):
        validate_meeting_settings(
            {
                "transcription_enabled": True,
                "transcription_base_url": "http://api.example.com/v1",
                "transcription_model": "whisper-1",
            },
            demo=False,
        )
    valid = validate_meeting_settings(
        {
            "transcription_enabled": True,
            "transcription_base_url": "https://api.groq.com/openai/v1",
            "transcription_model": "whisper-large-v3-turbo",
            "transcription_language": "pt",
            "video_mode": "ffmpeg_keyframes",
            "max_keyframes": 15,
            "max_concurrency": 2,
        },
        demo=False,
    )
    assert valid["transcription_model"] == "whisper-large-v3-turbo"
    assert valid["max_keyframes"] == 15

    # Strict ACL checks
    personal = {"scope": "personal", "owner": "alice", "team_id": None}
    team = {"scope": "team", "owner": "alice", "team_id": 7}
    assert visible_meeting(personal, "alice", set(), admin=False) is True
    assert visible_meeting(personal, "bob", {7}, admin=True) is False
    assert visible_meeting(team, "bob", {7}, admin=False) is True
    assert visible_meeting(team, "carol", {9}, admin=False) is False


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg binary required")
def test_google_drive_native_transcript_and_lightweight_ffmpeg_keyframes(platform):  # noqa: F811
    assert platform.post(ADMIN, "/integrations/google/demo-connect", {}).status_code == 200

    status = platform.get(ADMIN, "/integrations/google")
    assert status.status_code == 200
    assert status.json()["connected"] is True
    assert status.json()["ffmpeg_available"] is True

    drive = platform.get(ADMIN, "/integrations/google/drive-files")
    assert drive.status_code == 200
    files = drive.json()["data"]
    checkout = next(f for f in files if f["id"] == "demo-meet-checkout-v2")
    assert checkout["has_transcript"] is True
    assert checkout["has_video"] is True

    created = platform.post(
        ADMIN,
        "/meetings/import",
        {
            "title": checkout["title"],
            "scope": "personal",
            "drive_video_file_id": checkout["drive_video_file_id"],
            "drive_transcript_file_id": checkout["drive_transcript_file_id"],
            "participants": checkout["participants"],
        },
    )
    assert created.status_code == 201, created.text
    meeting_id = created.json()["id"]
    platform.settle()

    detail = platform.get(ADMIN, f"/meetings/{meeting_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "ready"
    assert body["transcript_source"] == "google_native"
    assert "Idempotency-Key" in body["transcript_text"]
    assert body["frame_count"] >= 1
    assert body["knowledge_resource_id"] is not None

    # Extracted keyframe is served as real image bytes with private caching
    frame_id = body["frames"][0]["id"]
    img = platform.get(ADMIN, f"/meetings/{meeting_id}/frames/{frame_id}")
    assert img.status_code == 200
    assert img.headers["content-type"].startswith("image/")
    assert len(img.content) > 100

    # Meeting document is searchable in Knowledge Library
    resource = platform.get(ADMIN, f"/knowledge/resources/{body['knowledge_resource_id']}")
    assert resource.status_code == 200
    assert "Checkout v2" in resource.json()["title"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg binary required")
def test_video_only_partial_without_fallback_then_ready_with_byo_transcription(platform):  # noqa: F811
    seen_auth: list[str] = []
    seen_model: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            seen_auth.append(request.headers.get("authorization", ""))
            body_text = request.content.decode("latin-1", errors="ignore")
            seen_model.append("whisper-large-v3-turbo" if "whisper-large-v3-turbo" in body_text else "")
            return httpx.Response(
                200,
                json={
                    "text": "Webhook timeouts resolved with exponential backoff.",
                    "segments": [
                        {"start": 0.0, "end": 2.5, "text": "Webhook timeouts hit 15s limit."},
                        {"start": 2.5, "end": 5.0, "text": "Add exponential backoff and p95 alert."},
                    ],
                },
            )
        return httpx.Response(404)

    platform.connector_reply = handler
    assert platform.post(ADMIN, "/integrations/google/demo-connect", {}).status_code == 200

    # 1. Without BYO transcription configured -> partial status with clear warning (never crashes)
    first = platform.post(
        ADMIN,
        "/meetings/import",
        {
            "title": "Postmortem Without Transcript",
            "scope": "personal",
            "drive_video_file_id": "demo-vid-payments-postmortem",
        },
    )
    assert first.status_code == 201
    platform.settle()
    first_detail = platform.get(ADMIN, f"/meetings/{first.json()['id']}").json()
    assert first_detail["status"] == "partial"
    assert first_detail["transcript_source"] == "none"
    assert first_detail["warning"] == "missing_transcript_no_fallback_model"
    assert first_detail["frame_count"] >= 1

    # 2. Admin configures optional BYO transcription provider (Fernet-encrypted API key)
    secret_key = "gsk_super_secret_audio_key_9988"
    saved = platform.put(
        ADMIN,
        "/integrations/meetings/settings",
        {
            "transcription_enabled": True,
            "transcription_base_url": "https://api.groq.com/openai/v1",
            "transcription_model": "whisper-large-v3-turbo",
            "transcription_language": "en",
            "transcription_api_key": secret_key,
            "video_mode": "ffmpeg_keyframes",
            "max_keyframes": 10,
            "max_concurrency": 2,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["has_transcription_api_key"] is True
    assert secret_key not in json.dumps(saved.json())

    # Verify API key is Fernet-encrypted in DB (never plaintext)
    with platform.platform.db.read() as conn:
        raw_cipher = conn.execute(select(meeting_settings.c.transcription_api_key)).scalar_one()
    assert raw_cipher and secret_key not in raw_cipher

    # Non-admin cannot modify settings
    denied = platform.put(OTHER, "/integrations/meetings/settings", {"video_mode": "disabled"})
    assert denied.status_code == 403

    # 3. Re-import video-only recording -> BYO audio fallback transcribes automatically!
    second = platform.post(
        ADMIN,
        "/meetings/import",
        {
            "title": "Postmortem With BYO Fallback",
            "scope": "personal",
            "drive_video_file_id": "demo-vid-payments-postmortem",
        },
    )
    assert second.status_code == 201
    platform.settle()
    second_detail = platform.get(ADMIN, f"/meetings/{second.json()['id']}").json()
    assert second_detail["status"] == "ready"
    assert second_detail["transcript_source"] == "byo_transcription"
    assert "exponential backoff" in second_detail["transcript_text"]
    assert seen_auth == [f"Bearer {secret_key}"]
    assert seen_model == ["whisper-large-v3-turbo"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg binary required")
def test_on_demand_timestamp_frame_inspection_and_acl_isolation(platform):  # noqa: F811
    org = organization(platform)
    team_id = org["secops"]["id"]
    assert platform.post(ADMIN, "/integrations/google/demo-connect", {}).status_code == 200

    # Personal meeting (strictly ADMIN only)
    personal = platform.post(
        ADMIN,
        "/meetings/import",
        {
            "title": "Private Exec Sync",
            "scope": "personal",
            "drive_video_file_id": "demo-vid-checkout-v2",
            "drive_transcript_file_id": "demo-doc-checkout-v2",
        },
    )
    # Team meeting (visible to ADMIN and OTHER, hidden from THIRD)
    team_meet = platform.post(
        ADMIN,
        "/meetings/import",
        {
            "title": "Team Architecture Review",
            "scope": "team",
            "team_id": team_id,
            "drive_video_file_id": "demo-vid-checkout-v2",
            "drive_transcript_file_id": "demo-doc-checkout-v2",
        },
    )
    platform.settle()

    pid = personal.json()["id"]
    tid = team_meet.json()["id"]

    # OTHER cannot see ADMIN's personal meeting or inspect its frames
    assert platform.get(OTHER, f"/meetings/{pid}").status_code == 404
    assert platform.post(OTHER, f"/meetings/{pid}/inspect-frame", {"timestamp": "00:05"}).status_code == 404

    # OTHER CAN see and inspect team meeting; THIRD cannot
    assert platform.get(OTHER, f"/meetings/{tid}").status_code == 200
    assert platform.get(THIRD, f"/meetings/{tid}").status_code == 404

    # On-demand FFmpeg fast-seek at timestamp 00:05.5
    inspected = platform.post(OTHER, f"/meetings/{tid}/inspect-frame", {"timestamp": "00:05.5"})
    assert inspected.status_code == 200, inspected.text
    frame = inspected.json()["frame"]
    assert frame["timestamp_sec"] >= 0
    img = platform.get(OTHER, f"/meetings/{tid}/frames/{frame['id']}")
    assert img.status_code == 200 and len(img.content) > 100

    # Repeating the exact timestamp hits cache
    cached = platform.post(OTHER, f"/meetings/{tid}/inspect-frame", {"timestamp": "00:05.5"})
    assert cached.status_code == 200
    assert cached.json()["cached"] is True


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg binary required")
def test_chat_agent_reads_meeting_and_receives_multimodal_video_frame(real_model):  # noqa: F811
    env = real_model
    assert env.post(ADMIN, "/integrations/google/demo-connect", {}).status_code == 200
    created = env.post(
        ADMIN,
        "/meetings/import",
        {
            "title": "Checkout v2 Discovery & Figma Walkthrough",
            "scope": "personal",
            "drive_video_file_id": "demo-vid-checkout-v2",
            "drive_transcript_file_id": "demo-doc-checkout-v2",
        },
    )
    assert created.status_code == 201
    mid = created.json()["id"]
    env.settle()

    session_id = env.post(ADMIN, "/chat/sessions").json()["data"]["id"]
    env.model_replies += [
        completion(
            tool_calls=[
                {
                    "id": "call_list",
                    "type": "function",
                    "function": {"name": "list_meetings", "arguments": json.dumps({"query": "Checkout"})},
                }
            ]
        ),
        completion(
            tool_calls=[
                {
                    "id": "call_read",
                    "type": "function",
                    "function": {
                        "name": "read_meeting_transcript",
                        "arguments": json.dumps({"meeting_id": mid, "query": "Figma"}),
                    },
                },
                {
                    "id": "call_frame",
                    "type": "function",
                    "function": {
                        "name": "inspect_meeting_frame",
                        "arguments": json.dumps({"meeting_id": mid, "timestamp": "00:02"}),
                    },
                },
            ]
        ),
        completion(
            "## Checkout v2 Spec Draft\n"
            "- Confirmed [00:02]: Three payment selector states from Figma frame.\n"
            "- Confirmed [00:04]: Idempotency-Key required on submit."
        ),
    ]

    prompt = env.post(
        ADMIN,
        f"/chat/sessions/{session_id}/prompt",
        {
            "text": (
                "Generate the Checkout v2 spec from today's discovery meeting and inspect the Figma screen."
            )
        },
    )
    assert prompt.status_code in (200, 202), prompt.text
    env.settle()

    # All 3 read-only meeting tools were bound automatically
    first_tools = {t["function"]["name"] for t in (env.model_requests[0].get("tools") or [])}
    assert {"list_meetings", "read_meeting_transcript", "inspect_meeting_frame"} <= first_tools

    # Final model round included the multimodal `image_url` frame extracted by FFmpeg!
    final_msgs = env.model_requests[-1]["messages"]
    image_parts = [
        part
        for msg in final_msgs
        if isinstance(msg.get("content"), list)
        for part in msg["content"]
        if part.get("type") == "image_url"
    ]
    assert len(image_parts) == 1
    assert image_parts[0]["image_url"]["url"].startswith("data:image/")

    ctx = env.get(ADMIN, f"/chat/sessions/{session_id}/context").json()["data"]
    assistant_reply = [m["text"] for m in ctx["messages"] if m["role"] == "assistant"][-1]
    assert "Checkout v2 Spec Draft" in assistant_reply


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg binary required")
def test_direct_video_upload_and_delete_cleanup(platform, tmp_path: Path):  # noqa: F811
    async def make_video() -> bytes:
        processor = MediaProcessor(demo=True)
        try:
            path = await processor.generate_demo_video(tmp_path / "sample.mp4")
            return path.read_bytes()
        finally:
            await processor.aclose()

    sample_bytes = asyncio.run(make_video())
    resp = platform.client.post(
        "/kubbi/platform/api/meetings/upload",
        data={
            "title": "Local Sprint Review",
            "scope": "personal",
            "transcript_text": "[00:01] Alice: Ship Google Meet integration with FFmpeg keyframes.",
            "participants": "Alice, Bob",
        },
        files={"video": ("sample.mp4", sample_bytes, "video/mp4")},
        headers=platform.headers(ADMIN),
    )
    assert resp.status_code == 201, resp.text
    mid = resp.json()["id"]
    platform.settle()

    detail = platform.get(ADMIN, f"/meetings/{mid}").json()
    assert detail["status"] == "ready"
    assert detail["transcript_source"] == "manual"
    assert detail["frame_count"] >= 1

    deleted = platform.delete(ADMIN, f"/meetings/{mid}")
    assert deleted.status_code == 200
    assert platform.get(ADMIN, f"/meetings/{mid}").status_code == 404
