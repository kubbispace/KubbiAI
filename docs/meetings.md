# Google Meet Recordings, Transcripts & Lightweight Video Vision

KubbiAI lets AI agents and Product/Engineering teams turn **Google Meet recordings and native Google transcripts** saved in Google Drive into structured engineering specifications, decisions, and Work Items — **without running heavy WhisperX models inside your Kubernetes cluster**.

---

## Architecture Principles

1. **Least-privilege Google OAuth (`drive.meet.readonly`):**
   - Each user links their own Google account via OAuth 2.0 Authorization Code + PKCE (`GET /kubbi/platform/api/google/connect`).
   - Requests only `drive.meet.readonly`, `meetings.space.readonly`, and `calendar.readonly` — never full Google Drive access.
   - Tokens (`access_token`, `refresh_token`) are stored **Fernet-encrypted** in PostgreSQL (`platform_google_accounts`).
2. **Native Google transcripts first (zero audio CPU):**
   - Reads Google Meet's native Google Docs transcripts (*Take notes for me* / Meet Recordings) or `transcriptEntries` via Google Meet REST API v2.
3. **Optional BYO Audio Transcription fallback:**
   - Only invoked if a recording has **no native transcript** and an admin explicitly enables a BYO provider in **Integrations → Google Meet & Recordings → Video & Audio Model**.
   - Supports any OpenAI-compatible `/audio/transcriptions` endpoint (e.g., Groq Whisper Turbo, OpenAI Whisper / GPT-4o Transcribe, or an external self-hosted Whisper endpoint).
   - FFmpeg extracts compact **16 kHz mono Opus audio** (~15 MB/hour) instead of uploading full MP4 videos.
   - If disabled, video-only meetings settle cleanly as `status: "partial"` with a clear warning (`missing_transcript_no_fallback_model`) instead of failing.
4. **Lightweight FFmpeg visual indexing (`-skip_frame nokey`) + on-demand timestamp inspection:**
   - **Ingestion:** runs under an Outbox concurrency semaphore (`max_concurrency`, default `2`) using `ffmpeg -skip_frame nokey` + `mpdecimate` to extract only distinct keyframes (Figma screens, slides, diagrams) as compact WebP images (`max_keyframes`, default `20`), then deletes the temporary MP4 immediately.
   - **On-demand inspection (`inspect_meeting_frame`):** uses `ffmpeg -ss <timestamp> -i ... -frames:v 1` for sub-second fast seeking so AI agents in Chat can visually inspect the exact second of a video where a UI mockup or error was shown, attaching the frame as a multimodal `image_url` to the Vision LLM.
5. **ACL isolation & Knowledge Library indexing:**
   - Every ingested meeting is indexed automatically in the **Knowledge Library** (FTS + `pgvector`) with strict `personal` or `team` Space ACLs.

---

## Configuration (Production)

Configure Google OAuth client credentials on the gateway:

```bash
export KUBBI_GATEWAY_PLATFORM_GOOGLE_CLIENT_ID="<google-oauth-client-id>"
export KUBBI_GATEWAY_PLATFORM_GOOGLE_CLIENT_SECRET_FILE="/run/secrets/kubbiai/google-client-secret"
# Optional: cap concurrent FFmpeg ingestion workers (default: 2, max: 8)
export KUBBI_GATEWAY_PLATFORM_MEETING_CONCURRENCY=2
```

Add `<PUBLIC_URL>/kubbi/platform/google/callback` as an authorized redirect URI in your Google Cloud OAuth 2.0 client.

In **demo mode** (`make demo-stack`), click **Connect Demo Google Drive** in **Integrations → Google Meet & Recordings** to test both a native-transcript + video meeting and a video-only meeting (with optional `demo://transcription` BYO fallback).

---

## Read-Only AI Agent Tools & Curated Skill

Whenever a user has visible meetings, Chat and Agents automatically receive three read-only tools:

| Tool | Purpose |
| --- | --- |
| `list_meetings(query?)` | Lists visible personal and team meetings with status, duration, participants, and keyframe count. |
| `read_meeting_transcript(meeting_id, query?, start_time?, end_time?)` | Returns bounded transcript excerpts (`[mm:ss] Speaker: ...`) and matching keyframes in that window. |
| `inspect_meeting_frame(meeting_id, timestamp)` | Fast-seeks (`ffmpeg -ss`) to extract the exact frame at `timestamp` and attaches it as a multimodal image to the Vision LLM. |

Pair with the curated **`meeting-to-spec`** skill (`My Skills → Curated Catalog`) to generate structured specifications with `[mm:ss]` citations, confirmed decisions, visual references, acceptance criteria, and open questions.
