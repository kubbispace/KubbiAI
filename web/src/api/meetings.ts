import { API_BASE, http, listOf } from "./client";
import type { Id } from "./types";

export const GOOGLE_CONNECT_URL = `${API_BASE}/google/connect`;

export interface GoogleStatus {
  configured: boolean;
  demo: boolean;
  ffmpeg_available: boolean;
  scopes: string[];
  connected: boolean;
  email: string | null;
  display_name: string | null;
  connected_at: string | null;
}

export interface GoogleDriveMeetFile {
  id: string;
  title: string;
  started_at?: string | null;
  participants?: string[];
  drive_transcript_file_id: string | null;
  drive_video_file_id: string | null;
  has_transcript: boolean;
  has_video: boolean;
}

export interface MeetingSettings {
  transcription_enabled: boolean;
  transcription_base_url: string;
  transcription_model: string;
  transcription_language: string;
  has_transcription_api_key: boolean;
  video_mode: "ffmpeg_keyframes" | "native_video" | "disabled";
  max_keyframes: number;
  max_concurrency: number;
  updated_by: string | null;
  updated_at: string | null;
  ffmpeg_available: boolean;
  can_edit: boolean;
}

export interface MeetingSettingsInput {
  transcription_enabled: boolean;
  transcription_base_url: string;
  transcription_model: string;
  transcription_language: string;
  transcription_api_key?: string | null;
  clear_transcription_api_key?: boolean;
  video_mode: "ffmpeg_keyframes" | "native_video" | "disabled";
  max_keyframes: number;
  max_concurrency: number;
}

export interface MeetingFrame {
  id: number;
  timestamp_sec: number;
  timestamp: string;
  media_type: string;
  width: number;
  height: number;
  size_bytes: number;
  source: "keyframe" | "on_demand";
  caption: string | null;
  url: string;
  created_at: string | null;
}

export interface MeetingSegment {
  speaker: string;
  start_sec: number;
  end_sec: number;
  text: string;
}

export interface MeetingSummary {
  id: number;
  owner: string;
  scope: "personal" | "team";
  team_id: number | null;
  title: string;
  status: "queued" | "processing" | "ready" | "partial" | "failed";
  transcript_source: "google_native" | "byo_transcription" | "manual" | "none";
  has_video: boolean;
  has_transcript: boolean;
  drive_video_file_id: string | null;
  drive_transcript_file_id: string | null;
  duration_seconds: number | null;
  duration: string | null;
  participants: string[];
  knowledge_resource_id: number | null;
  frame_count: number;
  warning: string | null;
  error: string | null;
  started_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface MeetingDetail extends MeetingSummary {
  transcript_text: string;
  segments: MeetingSegment[];
  frames: MeetingFrame[];
}

export interface MeetingImportInput {
  title: string;
  scope: "personal" | "team";
  team_id?: number | null;
  drive_video_file_id?: string | null;
  drive_transcript_file_id?: string | null;
  meet_conference_record?: string | null;
  transcript_text?: string;
  participants?: string[];
}

export const meetingsApi = {
  googleStatus: (signal?: AbortSignal) => http.get<GoogleStatus>("/integrations/google", undefined, signal),
  demoConnect: () => http.post<GoogleStatus>("/integrations/google/demo-connect"),
  disconnectGoogle: () => http.del<{ connected: boolean }>("/me/google"),
  driveFiles: async (q = "", signal?: AbortSignal) =>
    listOf<GoogleDriveMeetFile>(await http.get("/integrations/google/drive-files", { q: q || undefined }, signal)),

  settings: (signal?: AbortSignal) => http.get<MeetingSettings>("/integrations/meetings/settings", undefined, signal),
  saveSettings: (input: MeetingSettingsInput) => http.put<MeetingSettings>("/integrations/meetings/settings", input),

  list: async (filters: { team_id?: Id; q?: string } = {}, signal?: AbortSignal) =>
    listOf<MeetingSummary>(await http.get("/meetings", filters, signal)),
  detail: (id: number, signal?: AbortSignal) => http.get<MeetingDetail>(`/meetings/${id}`, undefined, signal),
  importMeeting: (input: MeetingImportInput) => http.post<MeetingDetail>("/meetings/import", input),
  uploadMeeting: (form: FormData) => http.post<MeetingDetail>("/meetings/upload", form),
  deleteMeeting: (id: number) => http.del<{ deleted: boolean }>(`/meetings/${id}`),
  inspectFrame: (id: number, timestamp: string) =>
    http.post<{ frame: MeetingFrame; cached: boolean }>(`/meetings/${id}/inspect-frame`, { timestamp }),
};
