"""Lightweight FFmpeg video keyframe / timestamp extractor and optional BYO audio transcription
adapter.

Design goals for Kubernetes safety:
- Never decodes full 30fps video during ingestion: uses `-skip_frame nokey` + `mpdecimate` so 1h of
  1080p meeting video takes seconds and <250 MiB RAM.
- On-demand `extract_frame_at` puts `-ss` before `-i` for sub-second fast seeking.
- Audio extraction produces compact 16 kHz mono Opus (~15 MB/h) only when Google native transcript
  is missing and the operator explicitly configured a BYO transcription model.
- Subprocesses always use `create_subprocess_exec` (never a shell) with strict timeouts.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

import httpx

from kubbiai.platform.integrations.application.ports import MediaError
from kubbiai.platform.integrations.domain.meetings import MAX_AUDIO_BYTES, format_timestamp
from kubbiai.platform.shared.domain.errors import Invalid

_PTS_TIME = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
_SIZE = re.compile(r"s:(\d+)x(\d+)")
FFMPEG_TIMEOUT_SECONDS = 120
FRAME_TIMEOUT_SECONDS = 20


class MediaProcessor:
    def __init__(self, *, transport=None, verify=True, demo: bool = False):
        self.ffmpeg = shutil.which("ffmpeg")
        self.ffprobe = shutil.which("ffprobe")
        self.demo = demo
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=verify,
            timeout=httpx.Timeout(120, connect=15),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )

    @property
    def available(self) -> bool:
        return bool(self.ffmpeg)

    async def aclose(self):
        await self.http.aclose()

    async def _run(self, args: list[str], *, limit_seconds: int) -> tuple[int, bytes, bytes]:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=limit_seconds)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise MediaError("ffmpeg_timeout") from None
        return proc.returncode or 0, stdout, stderr

    async def probe_duration(self, video_path: Path) -> float | None:
        if not self.ffprobe or not await asyncio.to_thread(video_path.exists):
            return None
        code, stdout, _ = await self._run(
            [
                self.ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            limit_seconds=15,
        )
        if code != 0:
            return None
        try:
            val = float(stdout.decode("utf-8", errors="ignore").strip())
            return round(val, 2) if val > 0 else None
        except ValueError:
            return None

    async def extract_keyframes_light(
        self,
        video_path: Path,
        out_dir: Path,
        *,
        max_frames: int = 20,
        max_width: int = 1280,
    ) -> list[dict]:
        """Extracts visually distinct keyframes without decoding P/B-frames (`-skip_frame nokey`)."""
        if not self.ffmpeg:
            raise MediaError("ffmpeg_not_installed")
        await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
        vf = f"mpdecimate=hi=768:lo=320:frac=0.33,scale='min({max_width},iw)':-2,showinfo"
        # Prefer compact WebP; fall back cleanly to JPEG if libwebp is absent in host ffmpeg build.
        for ext, codec_args, media_type in (
            ("webp", ["-c:v", "libwebp", "-quality", "75"], "image/webp"),
            ("jpg", ["-c:v", "mjpeg", "-q:v", "4"], "image/jpeg"),
        ):
            await asyncio.to_thread(_clear_glob, out_dir, "frame_*")
            pattern = str(out_dir / f"frame_%03d.{ext}")
            code, _, stderr = await self._run(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-nostdin",
                    "-loglevel",
                    "info",
                    "-skip_frame",
                    "nokey",
                    "-i",
                    str(video_path),
                    "-vf",
                    vf,
                    "-vsync",
                    "vfr",
                    "-frames:v",
                    str(max_frames),
                    *codec_args,
                    pattern,
                ],
                limit_seconds=FFMPEG_TIMEOUT_SECONDS,
            )
            files = await asyncio.to_thread(_list_glob, out_dir, f"frame_*.{ext}")
            if code == 0 and files:
                stderr_text = stderr.decode("utf-8", errors="ignore")
                pts_matches = [float(m) for m in _PTS_TIME.findall(stderr_text)]
                size_matches = [(int(w), int(h)) for w, h in _SIZE.findall(stderr_text)]
                results = []
                for idx, file_path in enumerate(files):
                    ts = round(pts_matches[idx], 2) if idx < len(pts_matches) else float(idx)
                    width, height = size_matches[idx] if idx < len(size_matches) else (0, 0)
                    raw = await asyncio.to_thread(file_path.read_bytes)
                    results.append(
                        {
                            "timestamp_sec": ts,
                            "content": raw,
                            "media_type": media_type,
                            "ext": ext,
                            "width": width,
                            "height": height,
                            "size_bytes": len(raw),
                            "caption": f"Screen keyframe at {format_timestamp(ts)}",
                        }
                    )
                return results
        # Fallback: single frame at t=0 for ultra-short or single-keyframe recordings.
        first = await self.extract_frame_at(video_path, 0.0, out_dir / "frame_000", max_width=max_width)
        return [first]

    async def extract_frame_at(
        self,
        video_path: Path,
        timestamp_sec: float,
        out_stem: Path,
        *,
        max_width: int = 1280,
    ) -> dict:
        """Fast-seeks (`-ss` before `-i`) to extract a single frame at `timestamp_sec` in <1s."""
        if not self.ffmpeg:
            raise MediaError("ffmpeg_not_installed")
        await asyncio.to_thread(out_stem.parent.mkdir, parents=True, exist_ok=True)
        for ext, codec_args, media_type in (
            ("webp", ["-c:v", "libwebp", "-quality", "80"], "image/webp"),
            ("jpg", ["-c:v", "mjpeg", "-q:v", "3"], "image/jpeg"),
        ):
            out_path = out_stem.with_suffix(f".{ext}")
            await asyncio.to_thread(out_path.unlink, missing_ok=True)
            code, _, stderr = await self._run(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-nostdin",
                    "-loglevel",
                    "info",
                    "-ss",
                    f"{max(0.0, timestamp_sec):.2f}",
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale='min({max_width},iw)':-2,showinfo",
                    *codec_args,
                    str(out_path),
                ],
                limit_seconds=FRAME_TIMEOUT_SECONDS,
            )
            raw = await asyncio.to_thread(_read_nonempty, out_path)
            if code == 0 and raw:
                stderr_text = stderr.decode("utf-8", errors="ignore")
                size_matches = [(int(w), int(h)) for w, h in _SIZE.findall(stderr_text)]
                width, height = size_matches[0] if size_matches else (0, 0)
                return {
                    "timestamp_sec": round(max(0.0, timestamp_sec), 2),
                    "content": raw,
                    "media_type": media_type,
                    "ext": ext,
                    "width": width,
                    "height": height,
                    "size_bytes": len(raw),
                    "caption": f"Inspected frame at {format_timestamp(timestamp_sec)}",
                }
        raise MediaError("ffmpeg_frame_extract_failed")

    async def extract_audio_compact(self, video_path: Path, out_stem: Path) -> tuple[Path, str]:
        """Extracts lightweight 16 kHz mono audio (~15 MB/h) for optional BYO transcription."""
        if not self.ffmpeg:
            raise MediaError("ffmpeg_not_installed")
        await asyncio.to_thread(out_stem.parent.mkdir, parents=True, exist_ok=True)
        for ext, codec_args, mime in (
            ("ogg", ["-c:a", "libopus", "-b:a", "24k"], "audio/ogg"),
            ("mp3", ["-c:a", "libmp3lame", "-b:a", "32k"], "audio/mpeg"),
            ("wav", ["-c:a", "pcm_s16le"], "audio/wav"),
        ):
            out_path = out_stem.with_suffix(f".{ext}")
            await asyncio.to_thread(out_path.unlink, missing_ok=True)
            code, _, _ = await self._run(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-i",
                    str(video_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    *codec_args,
                    str(out_path),
                ],
                limit_seconds=FFMPEG_TIMEOUT_SECONDS,
            )
            size = await asyncio.to_thread(_file_size, out_path)
            if code == 0 and size > 0:
                if size > MAX_AUDIO_BYTES:
                    await asyncio.to_thread(out_path.unlink, missing_ok=True)
                    raise MediaError("audio_too_large")
                return out_path, mime
        raise MediaError("ffmpeg_audio_extract_failed")

    async def generate_demo_video(self, out_path: Path, *, variant: str = "checkout") -> Path:
        """Generates a real, tiny 6-second multi-scene MP4 with silent audio using FFmpeg so
        local demos and tests exercise real keyframe extraction and `-ss` timestamp seeking."""
        if not self.ffmpeg:
            raise MediaError("ffmpeg_not_installed")
        await asyncio.to_thread(out_path.parent.mkdir, parents=True, exist_ok=True)
        colors = (
            ("0x1e3a8a", "0x0f766e", "0x7c3aed")
            if variant == "checkout"
            else ("0x991b1b", "0xb45309", "0x1e293b")
        )
        filter_complex = (
            f"color=c={colors[0]}:s=640x360:d=2[v0];"
            f"color=c={colors[1]}:s=640x360:d=2[v1];"
            f"color=c={colors[2]}:s=640x360:d=2[v2];"
            f"[v0][v1][v2]concat=n=3:v=1:a=0[v]"
        )
        code, _, _ = await self._run(
            [
                self.ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-filter_complex",
                filter_complex,
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=16000:cl=mono:d=6",
                "-map",
                "[v]",
                "-map",
                "0:a",
                "-g",
                "25",
                "-r",
                "25",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(out_path),
            ],
            limit_seconds=30,
        )
        if code != 0 or not await asyncio.to_thread(out_path.exists):
            raise MediaError("demo_video_generation_failed")
        return out_path

    async def transcribe_audio(
        self,
        audio_path: Path,
        mime: str,
        *,
        base_url: str,
        model: str,
        api_key: str | None,
        language: str = "",
    ) -> tuple[str, list[dict]]:
        """Calls an OpenAI-compatible `/audio/transcriptions` endpoint (Groq, OpenAI, or BYO)."""
        if base_url == "demo://transcription":
            if not self.demo:
                raise Invalid("https_base_url_required")
            segments = [
                {
                    "speaker": "Speaker 1",
                    "start_sec": 0.0,
                    "end_sec": 2.0,
                    "text": "Postmortem kickoff: webhook retries timed out after 15s on payments-worker.",
                },
                {
                    "speaker": "Speaker 2",
                    "start_sec": 2.0,
                    "end_sec": 4.0,
                    "text": (
                        "Action item: add exponential backoff with idempotency key and alert at p95 > 4s."
                    ),
                },
                {
                    "speaker": "Speaker 1",
                    "start_sec": 4.0,
                    "end_sec": 6.0,
                    "text": "Agreed — create a Work Item for the Payments team and attach the dashboard.",
                },
            ]
            text = "\n".join(
                f"[{format_timestamp(s['start_sec'])}] {s['speaker']}: {s['text']}" for s in segments
            )
            return text, segments

        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/audio/transcriptions"):
            endpoint = endpoint + "/audio/transcriptions"
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data: dict[str, str] = {"model": model, "response_format": "verbose_json"}
        if language:
            data["language"] = language
        audio_bytes = await asyncio.to_thread(audio_path.read_bytes)
        files = {"file": (audio_path.name, audio_bytes, mime)}
        try:
            response = await self.http.post(endpoint, headers=headers, data=data, files=files)
        except httpx.HTTPError as error:
            raise MediaError("transcription_unreachable:" + type(error).__name__) from None
        if response.status_code >= 400:
            raise MediaError(f"transcription_http_{response.status_code}")
        try:
            payload = response.json()
        except json.JSONDecodeError:
            raw_text = response.text.strip()
            return raw_text, [{"speaker": "Speaker", "start_sec": 0.0, "end_sec": 0.0, "text": raw_text}]

        segments = []
        for seg in payload.get("segments") or []:
            utterance = str(seg.get("text") or "").strip()
            if not utterance:
                continue
            segments.append(
                {
                    "speaker": str(seg.get("speaker") or "Speaker")[:80],
                    "start_sec": round(float(seg.get("start") or 0.0), 2),
                    "end_sec": round(float(seg.get("end") or seg.get("start") or 0.0), 2),
                    "text": utterance,
                }
            )
        if not segments and payload.get("text"):
            utterance = str(payload["text"]).strip()
            segments.append({"speaker": "Speaker", "start_sec": 0.0, "end_sec": 0.0, "text": utterance})
        formatted = "\n".join(
            f"[{format_timestamp(s['start_sec'])}] {s['speaker']}: {s['text']}" for s in segments
        )
        return formatted, segments


def _clear_glob(folder: Path, pattern: str) -> None:
    for item in folder.glob(pattern):
        item.unlink(missing_ok=True)


def _list_glob(folder: Path, pattern: str) -> list[Path]:
    return sorted(folder.glob(pattern))


def _read_nonempty(path: Path) -> bytes:
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    return b""


def _file_size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0
