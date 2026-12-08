"""Pure domain rules for Google Meet / Drive meeting ingestion, lightweight video keyframes,
and optional BYO audio transcription fallback (no I/O, no SQL).
"""

from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import urlsplit

from kubbiai.platform.shared.domain.errors import Invalid

# Demo mode's synthetic Google tokens (never sent anywhere: the demo client answers locally).
DEMO_GOOGLE_TOKEN = "demo-google-token"  # nosec B105
DEMO_GOOGLE_REFRESH = "demo-google-refresh"  # nosec B105

# Least-privilege Google OAuth scopes: Meet artifacts only, never the user's entire Drive.
GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/drive.meet.readonly "
    "https://www.googleapis.com/auth/meetings.space.readonly "
    "https://www.googleapis.com/auth/calendar.readonly"
)

MEETING_SCOPES = ("personal", "team")
MEETING_STATUSES = ("queued", "processing", "ready", "partial", "failed")
TRANSCRIPT_SOURCES = ("google_native", "byo_transcription", "manual", "none")
VIDEO_MODES = ("ffmpeg_keyframes", "native_video", "disabled")

MAX_KEYFRAMES = 30
DEFAULT_KEYFRAMES = 20
MAX_CONCURRENCY = 8
DEFAULT_CONCURRENCY = 2
MAX_VIDEO_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB safety cap for temporary downloads
MAX_UPLOAD_VIDEO_BYTES = 100 * 1024 * 1024  # 100 MiB direct HTTP upload cap
MAX_AUDIO_BYTES = 50 * 1024 * 1024  # 50 MiB compressed audio cap
MAX_TRANSCRIPT_CHARS = 500_000
FRAME_MATCH_TOLERANCE_SECONDS = 3.0

_DRIVE_ID = re.compile(r"^[A-Za-z0-9._:/-]{1,200}$")
_LANG = re.compile(r"^[a-z]{2}(?:-[A-Za-z]{2,4})?$")
_TS_BRACKET = re.compile(r"^\[?(\d{1,2}):(\d{2})(?::(\d{2}))?\]?\s*(.*)$")
_VTT_CUE = re.compile(r"(\d{1,2}:)?(\d{2}):(\d{2})[.,]\d{1,3}\s*-->\s*(\d{1,2}:)?(\d{2}):(\d{2})[.,]\d{1,3}")


def pkce_challenge(verifier: str) -> str:
    """RFC 7636 S256 PKCE code challenge."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def parse_timestamp(value: str | int | float) -> float:
    """Parses `HH:MM:SS`, `MM:SS`, or numeric seconds into bounded non-negative seconds."""
    if isinstance(value, bool) or value is None:
        raise Invalid("invalid_timestamp")
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        raw = str(value).strip().strip("[]")
        if not raw:
            raise Invalid("invalid_timestamp")
        if ":" in raw:
            parts = raw.split(":")
            if len(parts) not in (2, 3):
                raise Invalid("invalid_timestamp")
            try:
                nums = [float(p) for p in parts]
            except ValueError:
                raise Invalid("invalid_timestamp") from None
            if any(n < 0 for n in nums):
                raise Invalid("invalid_timestamp")
            if len(nums) == 2:
                minutes, secs = nums
                if secs >= 60:
                    raise Invalid("invalid_timestamp")
                seconds = minutes * 60 + secs
            else:
                hours, minutes, secs = nums
                if minutes >= 60 or secs >= 60:
                    raise Invalid("invalid_timestamp")
                seconds = hours * 3600 + minutes * 60 + secs
        else:
            try:
                seconds = float(raw)
            except ValueError:
                raise Invalid("invalid_timestamp") from None
    if not (0.0 <= seconds <= 86_400.0):
        raise Invalid("timestamp_out_of_range")
    return round(seconds, 2)


def format_timestamp(seconds: float | int | None) -> str:
    """Formats seconds as `HH:MM:SS` (or `MM:SS` under one hour)."""
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def visible_meeting(meeting: dict, subject: str, team_ids, admin: bool = False) -> bool:
    """ACL isolation: personal meetings belong to owner; team meetings follow Space membership."""
    if meeting["scope"] == "personal":
        return meeting["owner"] == subject
    if meeting["scope"] == "team":
        return admin or meeting["team_id"] in team_ids
    return False


def validate_meeting_settings(values: dict, *, demo: bool = False) -> dict:
    """Validates video processing mode, worker concurrency, and optional BYO transcription provider."""
    video_mode = str(values.get("video_mode") or "ffmpeg_keyframes").strip()
    if video_mode not in VIDEO_MODES:
        raise Invalid("invalid_video_mode")

    try:
        max_keyframes = int(values.get("max_keyframes", DEFAULT_KEYFRAMES))
    except (TypeError, ValueError):
        raise Invalid("invalid_max_keyframes") from None
    if not 1 <= max_keyframes <= MAX_KEYFRAMES:
        raise Invalid("invalid_max_keyframes")

    try:
        max_concurrency = int(values.get("max_concurrency", DEFAULT_CONCURRENCY))
    except (TypeError, ValueError):
        raise Invalid("invalid_max_concurrency") from None
    if not 1 <= max_concurrency <= MAX_CONCURRENCY:
        raise Invalid("invalid_max_concurrency")

    enabled = bool(values.get("transcription_enabled", False))
    base_url = str(values.get("transcription_base_url") or "").strip().rstrip("/")
    model = str(values.get("transcription_model") or "").strip()
    language = str(values.get("transcription_language") or "").strip()

    if language and language.lower() != "auto":
        if not _LANG.fullmatch(language):
            raise Invalid("invalid_transcription_language")
    else:
        language = ""

    if enabled:
        if not base_url or not model or len(model) > 160:
            raise Invalid("transcription_url_and_model_required")
        if base_url == "demo://transcription":
            if not demo:
                raise Invalid("https_base_url_required")
        else:
            parts = urlsplit(base_url)
            local = parts.hostname in ("127.0.0.1", "localhost") and parts.scheme == "http"
            if (
                (parts.scheme != "https" and not (demo and local))
                or not parts.hostname
                or parts.username
                or parts.password
                or parts.query
                or parts.fragment
                or len(base_url) > 300
            ):
                raise Invalid("https_base_url_required")
    elif base_url:
        if base_url != "demo://transcription":
            parts = urlsplit(base_url)
            local = parts.hostname in ("127.0.0.1", "localhost") and parts.scheme == "http"
            if (
                (parts.scheme != "https" and not (demo and local))
                or not parts.hostname
                or parts.username
                or parts.password
            ):
                raise Invalid("https_base_url_required")

    return {
        "transcription_enabled": enabled,
        "transcription_base_url": base_url,
        "transcription_model": model[:160],
        "transcription_language": language,
        "video_mode": video_mode,
        "max_keyframes": max_keyframes,
        "max_concurrency": max_concurrency,
    }


def validate_meeting_import(values: dict) -> dict:
    """Validates a meeting import request (Google Drive files, Meet record, or manual transcript)."""
    title = str(values.get("title") or "").strip()
    if not 1 <= len(title) <= 240:
        raise Invalid("invalid_meeting_title")

    scope = str(values.get("scope") or "personal").strip()
    if scope not in MEETING_SCOPES:
        raise Invalid("invalid_scope")

    team_id = values.get("team_id") if scope == "team" else None
    if scope == "team":
        if not isinstance(team_id, int) or isinstance(team_id, bool) or team_id <= 0:
            raise Invalid("team_required")

    drive_video = _clean_id(values.get("drive_video_file_id"), "invalid_drive_file_id")
    drive_transcript = _clean_id(values.get("drive_transcript_file_id"), "invalid_drive_file_id")
    conference = _clean_id(values.get("meet_conference_record"), "invalid_conference_record")
    transcript_text = str(values.get("transcript_text") or "").strip()
    if len(transcript_text) > MAX_TRANSCRIPT_CHARS:
        raise Invalid("transcript_too_large")

    if not any((drive_video, drive_transcript, conference, transcript_text)):
        raise Invalid("meeting_source_required")

    raw_participants = values.get("participants") or []
    if not isinstance(raw_participants, list) or len(raw_participants) > 100:
        raise Invalid("invalid_participants")
    participants = [str(p).strip()[:120] for p in raw_participants if str(p).strip()]

    return {
        "title": title,
        "scope": scope,
        "team_id": team_id,
        "drive_video_file_id": drive_video,
        "drive_transcript_file_id": drive_transcript,
        "meet_conference_record": conference,
        "transcript_text": transcript_text,
        "participants": participants,
    }


def _clean_id(value, error_code: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if not _DRIVE_ID.fullmatch(text) or ".." in text:
        raise Invalid(error_code)
    return text


def parse_google_transcript_entries(entries: list[dict]) -> tuple[str, list[dict]]:
    """Converts Google Meet REST API v2 `transcriptEntries` into canonical segments + formatted text."""
    segments: list[dict] = []
    lines: list[str] = []
    origin_ts: float | None = None
    for entry in entries:
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        speaker = str(entry.get("participant_name") or entry.get("participant") or "Speaker").strip()[:80]
        start_sec = _offset_seconds(entry.get("start_offset"), entry.get("start_time"), origin_ts)
        if origin_ts is None and isinstance(entry.get("start_time"), (int, float)):
            origin_ts = float(entry["start_time"])
            start_sec = 0.0
        end_sec = _offset_seconds(entry.get("end_offset"), entry.get("end_time"), origin_ts)
        if end_sec < start_sec:
            end_sec = start_sec
        seg = {
            "speaker": speaker,
            "start_sec": round(start_sec, 2),
            "end_sec": round(end_sec, 2),
            "text": text,
        }
        segments.append(seg)
        lines.append(f"[{format_timestamp(start_sec)}] {speaker}: {text}")
    return "\n".join(lines), segments


def _offset_seconds(offset_value, time_value, origin_ts: float | None) -> float:
    if isinstance(offset_value, (int, float)):
        return max(0.0, float(offset_value))
    if isinstance(offset_value, str) and offset_value.strip():
        try:
            return parse_timestamp(offset_value)
        except Invalid:
            pass
    if isinstance(time_value, (int, float)):
        if origin_ts is None:
            return 0.0
        return max(0.0, float(time_value) - origin_ts)
    return 0.0


def parse_transcript_text(raw: str) -> tuple[str, list[dict]]:
    """Parses Google Docs Meet transcripts, WebVTT/SRT, or timestamped text into canonical segments."""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return "", []
    text = text[:MAX_TRANSCRIPT_CHARS]
    lines = text.split("\n")
    segments: list[dict] = []

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line or line.upper() == "WEBVTT" or line.isdigit():
            i += 1
            continue

        vtt = _VTT_CUE.search(line)
        if vtt:
            start_str = f"{vtt.group(1) or ''}{vtt.group(2)}:{vtt.group(3)}"
            end_str = f"{vtt.group(4) or ''}{vtt.group(5)}:{vtt.group(6)}"
            start_sec = parse_timestamp(start_str)
            end_sec = parse_timestamp(end_str)
            body_lines = []
            i += 1
            while i < len(lines) and lines[i].strip():
                body_lines.append(lines[i].strip())
                i += 1
            body = " ".join(body_lines).strip()
            if body:
                speaker, utterance = _split_speaker(body)
                segments.append(
                    {"speaker": speaker, "start_sec": start_sec, "end_sec": end_sec, "text": utterance}
                )
            continue

        match = _TS_BRACKET.match(line)
        if match:
            g1, g2, g3, rest = match.groups()
            ts_str = f"{g1}:{g2}:{g3}" if g3 is not None else f"{g1}:{g2}"
            try:
                start_sec = parse_timestamp(ts_str)
            except Invalid:
                start_sec = 0.0
            body = rest.strip()
            if not body and i + 1 < len(lines) and lines[i + 1].strip():
                i += 1
                body = lines[i].strip()
            if body:
                speaker, utterance = _split_speaker(body)
                segments.append(
                    {"speaker": speaker, "start_sec": start_sec, "end_sec": start_sec, "text": utterance}
                )
            i += 1
            continue

        speaker, utterance = _split_speaker(line)
        prev_ts = segments[-1]["start_sec"] if segments else 0.0
        segments.append({"speaker": speaker, "start_sec": prev_ts, "end_sec": prev_ts, "text": utterance})
        i += 1

    formatted = "\n".join(
        f"[{format_timestamp(s['start_sec'])}] {s['speaker']}: {s['text']}" for s in segments
    )
    return formatted, segments


def _split_speaker(text: str) -> tuple[str, str]:
    if ":" in text:
        head, tail = text.split(":", 1)
        head_clean = head.strip()
        if 1 <= len(head_clean) <= 50 and tail.strip() and not head_clean.lower().startswith("http"):
            return head_clean, tail.strip()
    return "Speaker", text


def extract_transcript_excerpt(
    segments: list[dict],
    fallback_text: str,
    *,
    query: str | None = None,
    start_sec: float | None = None,
    end_sec: float | None = None,
    max_chars: int = 12_000,
) -> dict:
    """Returns a bounded slice of a meeting transcript by time range or keyword search."""
    if not segments:
        snippet = (fallback_text or "")[:max_chars]
        return {
            "excerpt": snippet,
            "matched_segments": 0,
            "total_segments": 0,
            "truncated": len(fallback_text or "") > len(snippet),
        }

    selected = list(segments)
    if start_sec is not None:
        selected = [s for s in selected if float(s.get("end_sec", s.get("start_sec", 0))) >= start_sec]
    if end_sec is not None:
        selected = [s for s in selected if float(s.get("start_sec", 0)) <= end_sec]

    needle = (query or "").strip().lower()
    if needle:
        terms = [t for t in re.split(r"\s+", needle) if len(t) >= 2]
        hits: list[int] = []
        for idx, seg in enumerate(selected):
            hay = f"{seg.get('speaker', '')} {seg.get('text', '')}".lower()
            if all(t in hay for t in terms) or needle in hay:
                hits.append(idx)
        if hits:
            # Include 1 segment of surrounding context around each match.
            keep = set()
            for idx in hits:
                for offset in (-1, 0, 1):
                    if 0 <= idx + offset < len(selected):
                        keep.add(idx + offset)
            selected = [selected[i] for i in sorted(keep)]
        else:
            selected = []

    out: list[str] = []
    size = 0
    truncated = False
    for seg in selected:
        ts_label = format_timestamp(seg.get("start_sec", 0))
        speaker = seg.get("speaker", "Speaker")
        line = f"[{ts_label}] {speaker}: {seg.get('text', '')}"
        if size + len(line) + 1 > max_chars:
            truncated = True
            break
        out.append(line)
        size += len(line) + 1

    return {
        "excerpt": "\n".join(out),
        "matched_segments": len(out),
        "total_segments": len(segments),
        "truncated": truncated,
    }


def build_meeting_markdown(meeting: dict, frames: list[dict]) -> str:
    """Builds the structured Markdown indexed in the Knowledge Library (FTS + pgvector)."""
    lines = [
        f"# Meeting: {meeting['title']}",
        "",
        "## Metadata",
        f"- **Meeting ID:** `{meeting['id']}`",
        f"- **Transcript source:** `{meeting.get('transcript_source') or 'none'}`",
    ]
    if meeting.get("duration_seconds"):
        lines.append(f"- **Duration:** `{format_timestamp(meeting['duration_seconds'])}`")
    participants = meeting.get("participants") or []
    if participants:
        lines.append(f"- **Participants:** {', '.join(participants)}")
    if meeting.get("drive_video_file_id"):
        lines.append(f"- **Google Drive video ID:** `{meeting['drive_video_file_id']}`")
    if meeting.get("drive_transcript_file_id"):
        lines.append(f"- **Google Drive transcript ID:** `{meeting['drive_transcript_file_id']}`")
    if meeting.get("warning"):
        lines.append(f"- **Note:** `{meeting['warning']}`")

    if frames:
        lines.extend(["", "## Extracted Video Keyframes (Visual Index)"])
        lines.append(
            "Use `inspect_meeting_frame(meeting_id, timestamp)` to inspect any screen share, Figma mockup, "
            "or diagram at a specific timestamp."
        )
        lines.append("")
        for frame in frames:
            ts = format_timestamp(frame["timestamp_sec"])
            caption = frame.get("caption") or f"Keyframe ({frame.get('width', 0)}x{frame.get('height', 0)})"
            lines.append(f"- `[{ts}]` Frame #{frame['id']} — {caption}")

    lines.extend(["", "## Transcript", ""])
    transcript_body = (meeting.get("transcript_text") or "").strip()
    if transcript_body:
        lines.append(transcript_body)
    else:
        lines.append(
            "_No transcript available yet. Enable Google Meet transcription or configure an optional "
            "BYO Transcription Model in Integrations → Google Meet & Recordings._"
        )
    return "\n".join(lines).strip() + "\n"


def to_data_url(content: bytes, media_type: str) -> str:
    """A frame or image inline for the model (`data:` URL)."""
    return f"data:{media_type};base64,{base64.b64encode(content).decode('ascii')}"
