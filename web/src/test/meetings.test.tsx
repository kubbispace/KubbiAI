import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp } from "./app";

class QuietEventSource {
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {}
  addEventListener() {}
  close() {}
}

const GOOGLE_DISCONNECTED = {
  configured: false,
  demo: true,
  ffmpeg_available: true,
  scopes: ["https://www.googleapis.com/auth/drive.meet.readonly"],
  connected: false,
  email: null,
  display_name: null,
  connected_at: null,
};

const GOOGLE_CONNECTED = {
  ...GOOGLE_DISCONNECTED,
  connected: true,
  email: "ana@kubbiai.demo",
  display_name: "Ana",
  connected_at: "2026-12-07T14:00:00Z",
};

const DEFAULT_SETTINGS = {
  transcription_enabled: false,
  transcription_base_url: "",
  transcription_model: "",
  transcription_language: "",
  has_transcription_api_key: false,
  video_mode: "ffmpeg_keyframes",
  max_keyframes: 20,
  max_concurrency: 2,
  updated_by: null,
  updated_at: null,
  ffmpeg_available: true,
  can_edit: true,
};

const DRIVE_FILE = {
  id: "demo-meet-checkout-v2",
  title: "Checkout v2 Discovery & Figma Walkthrough",
  started_at: "2026-12-06T14:00:00Z",
  participants: ["Fernanda Lima (PO)", "Bob Silva (Dev)"],
  drive_transcript_file_id: "demo-doc-checkout-v2",
  drive_video_file_id: "demo-vid-checkout-v2",
  has_transcript: true,
  has_video: true,
};

const MEETING_DETAIL = {
  id: 7,
  owner: "ana",
  scope: "personal",
  team_id: null,
  title: "Checkout v2 Discovery & Figma Walkthrough",
  status: "ready",
  transcript_source: "google_native",
  has_video: true,
  has_transcript: true,
  drive_video_file_id: "demo-vid-checkout-v2",
  drive_transcript_file_id: "demo-doc-checkout-v2",
  duration_seconds: 6.0,
  duration: "00:06",
  participants: ["Fernanda Lima (PO)", "Bob Silva (Dev)"],
  knowledge_resource_id: 99,
  frame_count: 1,
  warning: null,
  error: null,
  started_at: "2026-12-06T14:00:00Z",
  created_at: "2026-12-07T14:05:00Z",
  updated_at: "2026-12-07T14:05:05Z",
  transcript_text: "[00:02] Bob Silva (Dev): Figma screen has three states.",
  segments: [{ speaker: "Bob Silva (Dev)", start_sec: 2, end_sec: 4, text: "Figma screen has three states." }],
  frames: [
    {
      id: 101,
      timestamp_sec: 2.0,
      timestamp: "00:02",
      media_type: "image/webp",
      width: 640,
      height: 360,
      size_bytes: 4096,
      source: "keyframe",
      caption: "Screen keyframe at 00:02",
      url: "/kubbi/platform/api/meetings/7/frames/101",
      created_at: "2026-12-07T14:05:05Z",
    },
  ],
};

function baseIntegrationMocks(overrides: Record<string, unknown> = {}) {
  return {
    "GET /integrations/github": { configured: false, installations: [] },
    "GET /connectors/catalog": { data: [] },
    "GET /connectors": { data: [] },
    "GET /org/contact": { slack_team_id: null, slack_workspace_url: null, google_chat_enabled: false },
    "GET /edges": { data: [] },
    "GET /alert-sources": { data: [] },
    "GET /alert-sources/manifests": { data: [] },
    "GET /models/providers": { data: [] },
    "GET /models/catalog": { data: [] },
    "GET /models/policy": { areas: { personal: ["personal"], engineering: ["organization"], soc: ["organization"] }, allowed_domains: [], version: 1 },
    "GET /models/usage": { data: [] },
    "GET /code/runners": { data: [], tokens: [] },
    "GET /integrations/google": GOOGLE_DISCONNECTED,
    "GET /integrations/meetings/settings": DEFAULT_SETTINGS,
    "GET /meetings": { data: [] },
    ...overrides,
  };
}

describe("Google Meet & Recordings Integration", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("connects Demo Google Drive, lists Meet recordings, and imports a meeting", async () => {
    const user = userEvent.setup();
    let connected = false;
    let imported = false;
    const { calls } = mockApi(
      baseIntegrationMocks({
        "GET /integrations/google": () => (connected ? GOOGLE_CONNECTED : GOOGLE_DISCONNECTED),
        "POST /integrations/google/demo-connect": () => {
          connected = true;
          return GOOGLE_CONNECTED;
        },
        "GET /integrations/google/drive-files": { data: [DRIVE_FILE] },
        "GET /meetings": () => ({ data: imported ? [MEETING_DETAIL] : [] }),
        "POST /meetings/import": () => {
          imported = true;
          return { status: 201, body: MEETING_DETAIL };
        },
        "GET /meetings/7": MEETING_DETAIL,
      }),
    );

    renderApp("/integracoes");
    await screen.findByText(/Google Meet & Recordings/i);

    // Explanation lives inside the project-standard InfoTip popover (closed by default).
    expect(screen.queryByText(/drive\.meet\.readonly/i)).toBeNull();
    await user.click(await screen.findByRole("button", { name: /About Google Meet & Recordings/i }));
    await screen.findByText(/drive\.meet\.readonly/i);
    expect(screen.getByText(/-skip_frame nokey/i)).toBeTruthy();

    await user.click(await screen.findByRole("button", { name: /Connect Demo Google Drive/i }));
    await screen.findByText(/ana@kubbiai\.demo/i);
    await screen.findByText(/Checkout v2 Discovery & Figma Walkthrough/i);

    await user.click(await screen.findByRole("button", { name: /^Import$/i }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/meetings/import")).toBe(true);
    });
    await screen.findByText(/Extracted video frames \(1\)/i);
  });

  it("lets an admin configure optional BYO audio transcription fallback", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi(
      baseIntegrationMocks({
        "PUT /integrations/meetings/settings": {
          ...DEFAULT_SETTINGS,
          transcription_enabled: true,
          transcription_base_url: "https://api.groq.com/openai/v1",
          transcription_model: "whisper-large-v3-turbo",
          has_transcription_api_key: true,
        },
      }),
    );

    renderApp("/integracoes");
    await screen.findByText(/Google Meet & Recordings/i);

    await user.click(await screen.findByRole("button", { name: /Video & Audio Model/i }));
    await user.click(await screen.findByRole("switch", { name: /Enable BYO audio transcription fallback/i }));

    await user.type(screen.getByLabelText(/Transcription endpoint/i), "https://api.groq.com/openai/v1");
    await user.type(screen.getByLabelText(/Transcription model/i), "whisper-large-v3-turbo");
    await user.type(screen.getByLabelText(/Provider API key/i), "gsk_test_key");

    await user.click(screen.getByRole("button", { name: /Save settings/i }));
    await waitFor(() => {
      const saveCall = calls.find((c) => c.method === "PUT" && c.path === "/integrations/meetings/settings");
      expect(saveCall).toBeTruthy();
      const saved = saveCall?.body as Record<string, unknown> | undefined;
      expect(saved?.transcription_enabled).toBe(true);
      expect(saved?.transcription_model).toBe("whisper-large-v3-turbo");
    });
  });

  it("inspects an exact video timestamp on demand via FFmpeg endpoint", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi(
      baseIntegrationMocks({
        "GET /integrations/google": GOOGLE_CONNECTED,
        "GET /integrations/google/drive-files": { data: [] },
        "GET /meetings": { data: [MEETING_DETAIL] },
        "GET /meetings/7": MEETING_DETAIL,
        "POST /meetings/7/inspect-frame": {
          frame: { ...MEETING_DETAIL.frames[0], id: 102, timestamp: "00:05", source: "on_demand" },
          cached: false,
        },
      }),
    );

    renderApp("/integracoes");
    await screen.findByText(/Checkout v2 Discovery & Figma Walkthrough/i);

    await user.click(screen.getByRole("button", { name: /^Inspect$/i }));
    const tsInput = await screen.findByLabelText(/Inspect exact video timestamp/i);
    await user.clear(tsInput);
    await user.type(tsInput, "00:05");
    await user.click(screen.getByRole("button", { name: /Inspect frame/i }));

    await waitFor(() => {
      const inspectCall = calls.find((c) => c.method === "POST" && c.path === "/meetings/7/inspect-frame");
      expect(inspectCall).toBeTruthy();
      expect((inspectCall?.body as Record<string, unknown> | undefined)?.timestamp).toBe("00:05");
    });
  });
});
