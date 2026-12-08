import { useQuery } from "@tanstack/react-query";
import {
  BookOpen,
  Camera,
  CloudDownload,
  FileText,
  Film,
  Link2Off,
  RefreshCw,
  Settings2,
  Trash2,
  Upload,
  Video,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  GOOGLE_CONNECT_URL,
  type GoogleDriveMeetFile,
  type MeetingDetail,
  type MeetingSummary,
  meetingsApi,
} from "../../api/meetings";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { StatusDot } from "../../components/StatusDot";
import { Badge } from "../../components/ui/badge";
import { Button, buttonClass, IconButton } from "../../components/ui/button";
import { Field, Input, Select, Switch, Textarea } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { messageOf } from "../../lib/errors";
import { formatRelative } from "../../lib/format";
import { queryClient } from "../../lib/queries";

const MEETING_KEYS = {
  google: ["integrations", "google"] as const,
  drive: ["integrations", "google", "drive-files"] as const,
  settings: ["integrations", "meetings", "settings"] as const,
  list: ["meetings"] as const,
  detail: (id: number) => ["meetings", id] as const,
};

function statusTone(status: MeetingSummary["status"]): "green" | "yellow" | "critical" | "gray" {
  if (status === "ready") return "green";
  if (status === "partial" || status === "queued" || status === "processing") return "yellow";
  if (status === "failed") return "critical";
  return "gray";
}

function MeetingInspector({ meetingId }: { meetingId: number }) {
  const { tr } = useI18n();
  const toast = useToast();
  const [timestamp, setTimestamp] = useState("00:02");
  const [inspecting, setInspecting] = useState(false);

  const detail = useQuery({
    queryKey: MEETING_KEYS.detail(meetingId),
    queryFn: ({ signal }) => meetingsApi.detail(meetingId, signal),
    refetchInterval: (q) =>
      q.state.data && (q.state.data.status === "queued" || q.state.data.status === "processing") ? 1500 : false,
  });

  if (detail.isLoading) return <LoadingRows rows={2} />;
  if (detail.error || !detail.data) {
    return <ErrorBox error={detail.error} onRetry={() => void detail.refetch()} />;
  }
  const m: MeetingDetail = detail.data;

  const inspect = async () => {
    if (!timestamp.trim()) return;
    setInspecting(true);
    try {
      const res = await meetingsApi.inspectFrame(meetingId, timestamp.trim());
      toast.success(
        res.cached
          ? tr(`Loaded cached frame at ${res.frame.timestamp}.`, `Print em cache carregado em ${res.frame.timestamp}.`)
          : tr(`Extracted frame at ${res.frame.timestamp} with FFmpeg.`, `Print extraído em ${res.frame.timestamp} com FFmpeg.`),
      );
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.detail(meetingId) });
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.list });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setInspecting(false);
    }
  };

  return (
    <div className="space-y-4 border-t border-border-soft/70 bg-subtle-surface/40 px-4 py-3">
      {m.warning && (
        <div className="rounded-md border border-warning/40 bg-warning-bg/60 px-3 py-2 text-xs text-warning-fg">
          {m.warning === "missing_transcript_no_fallback_model"
            ? tr(
                "No native Google transcript was found and no BYO fallback transcription model is enabled. Enable Google Meet transcription or configure a BYO audio model above.",
                "Nenhuma transcrição nativa do Google foi encontrada e nenhum modelo BYO de transcrição está ativo. Ative a transcrição no Meet ou configure um modelo de áudio BYO acima.",
              )
            : m.warning}
        </div>
      )}
      {m.error && (
        <div className="rounded-md border border-critical/40 bg-critical-bg/60 px-3 py-2 font-mono text-xs text-critical-fg">
          {m.error}
        </div>
      )}

      {m.has_video && (
        <Field
          label={tr("Inspect exact video timestamp", "Inspecionar segundo exato do vídeo")}
          hint={tr(
            "Fast-seeks via FFmpeg (-ss) in <1s without decoding the whole recording.",
            "Faz busca rápida com FFmpeg (-ss) em <1s sem decodificar o vídeo inteiro.",
          )}
          className="max-w-md"
        >
          {(ctrl) => (
            <div className="flex items-center gap-2">
              <Input
                {...ctrl}
                mono
                value={timestamp}
                onChange={(e) => setTimestamp(e.target.value)}
                placeholder="00:14:22"
                className="w-40"
              />
              <Button
                size="sm"
                variant="solid"
                busy={inspecting}
                icon={<Camera className="size-3.5" aria-hidden="true" />}
                onClick={() => void inspect()}
              >
                {tr("Inspect frame", "Capturar print")}
              </Button>
            </div>
          )}
        </Field>
      )}

      {m.frames.length > 0 && (
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-xs font-bold text-muted">
            <Film className="size-3.5" aria-hidden="true" />
            {tr(`Extracted video frames (${m.frames.length})`, `Prints extraídos do vídeo (${m.frames.length})`)}
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
            {m.frames.map((frame) => (
              <figure key={frame.id} className="overflow-hidden rounded-md border border-border-soft bg-surface">
                <img
                  src={frame.url}
                  alt={frame.caption ?? frame.timestamp}
                  loading="lazy"
                  className="aspect-video w-full object-cover"
                />
                <figcaption className="flex items-center justify-between gap-2 px-2 py-1 text-[11px] text-muted">
                  <span className="font-mono font-semibold text-fg">[{frame.timestamp}]</span>
                  <Badge tone={frame.source === "on_demand" ? "blue" : "gray"}>
                    {frame.source === "on_demand" ? tr("inspected", "inspecionado") : tr("keyframe", "keyframe")}
                  </Badge>
                </figcaption>
              </figure>
            ))}
          </div>
        </div>
      )}

      {m.transcript_text && (
        <div className="space-y-1.5">
          <div className="flex items-center gap-2 text-xs font-bold text-muted">
            <FileText className="size-3.5" aria-hidden="true" />
            {tr("Timestamped transcript", "Transcrição com timestamps")}
          </div>
          <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded-md border border-border-soft bg-surface p-3 font-mono text-xs leading-relaxed text-fg">
            {m.transcript_text}
          </pre>
        </div>
      )}
    </div>
  );
}

export function MeetingsSection() {
  const { tr } = useI18n();
  const { myTeams } = useSession();
  const toast = useToast();

  const google = useQuery({
    queryKey: MEETING_KEYS.google,
    queryFn: ({ signal }) => meetingsApi.googleStatus(signal),
  });
  const settings = useQuery({
    queryKey: MEETING_KEYS.settings,
    queryFn: ({ signal }) => meetingsApi.settings(signal),
  });
  const meetings = useQuery({
    queryKey: MEETING_KEYS.list,
    queryFn: ({ signal }) => meetingsApi.list({}, signal),
    refetchInterval: (q) =>
      q.state.data?.some((m) => m.status === "queued" || m.status === "processing") ? 1500 : false,
  });
  const driveFiles = useQuery({
    queryKey: MEETING_KEYS.drive,
    queryFn: ({ signal }) => meetingsApi.driveFiles("", signal),
    enabled: Boolean(google.data?.connected),
  });

  // Settings form state
  const [showSettings, setShowSettings] = useState(false);
  const [videoMode, setVideoMode] = useState<"ffmpeg_keyframes" | "native_video" | "disabled">("ffmpeg_keyframes");
  const [maxKeyframes, setMaxKeyframes] = useState("20");
  const [maxConcurrency, setMaxConcurrency] = useState("2");
  const [transcriptionEnabled, setTranscriptionEnabled] = useState(false);
  const [transcriptionUrl, setTranscriptionUrl] = useState("");
  const [transcriptionModel, setTranscriptionModel] = useState("");
  const [transcriptionLanguage, setTranscriptionLanguage] = useState("");
  const [transcriptionApiKey, setTranscriptionApiKey] = useState("");
  const [savingSettings, setSavingSettings] = useState(false);

  // Import & Upload state
  const [importScope, setImportScope] = useState<"personal" | "team">("personal");
  const [importTeamId, setImportTeamId] = useState<string>("");
  const [importingId, setImportingId] = useState<string | null>(null);
  const [showUpload, setShowUpload] = useState(false);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadTranscript, setUploadTranscript] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [connectingDemo, setConnectingDemo] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  useEffect(() => {
    if (!settings.data) return;
    setVideoMode(settings.data.video_mode);
    setMaxKeyframes(String(settings.data.max_keyframes));
    setMaxConcurrency(String(settings.data.max_concurrency));
    setTranscriptionEnabled(settings.data.transcription_enabled);
    setTranscriptionUrl(settings.data.transcription_base_url);
    setTranscriptionModel(settings.data.transcription_model);
    setTranscriptionLanguage(settings.data.transcription_language);
  }, [settings.data]);

  const userTeams = myTeams;

  const connectDemo = async () => {
    setConnectingDemo(true);
    try {
      await meetingsApi.demoConnect();
      toast.success(tr("Demo Google Drive (Meet) connected.", "Google Drive (Meet) demo conectado."));
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.google });
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.drive });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setConnectingDemo(false);
    }
  };

  const disconnect = async () => {
    setDisconnecting(true);
    try {
      await meetingsApi.disconnectGoogle();
      toast.success(tr("Google Drive disconnected.", "Google Drive desconectado."));
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.google });
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.drive });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setDisconnecting(false);
    }
  };

  const saveSettings = async () => {
    setSavingSettings(true);
    try {
      await meetingsApi.saveSettings({
        video_mode: videoMode,
        max_keyframes: Number(maxKeyframes) || 20,
        max_concurrency: Number(maxConcurrency) || 2,
        transcription_enabled: transcriptionEnabled,
        transcription_base_url: transcriptionUrl.trim(),
        transcription_model: transcriptionModel.trim(),
        transcription_language: transcriptionLanguage.trim(),
        transcription_api_key: transcriptionApiKey.trim() || undefined,
      });
      setTranscriptionApiKey("");
      toast.success(tr("Meeting processing settings saved.", "Configurações de vídeo e transcrição salvas."));
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.settings });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setSavingSettings(false);
    }
  };

  const importDriveFile = async (item: GoogleDriveMeetFile) => {
    setImportingId(item.id);
    try {
      const teamId = importScope === "team" && importTeamId ? Number(importTeamId) : null;
      const created = await meetingsApi.importMeeting({
        title: item.title,
        scope: importScope,
        team_id: teamId,
        drive_video_file_id: item.drive_video_file_id,
        drive_transcript_file_id: item.drive_transcript_file_id,
        participants: item.participants ?? [],
      });
      toast.success(tr(`Imported "${created.title}". Processing queued.`, `"${created.title}" importada. Processamento enfileirado.`));
      setExpandedId(created.id);
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.list });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setImportingId(null);
    }
  };

  const submitUpload = async () => {
    if (!uploadTitle.trim()) return;
    setUploading(true);
    try {
      const form = new FormData();
      form.append("title", uploadTitle.trim());
      form.append("scope", importScope);
      if (importScope === "team" && importTeamId) form.append("team_id", importTeamId);
      if (uploadTranscript.trim()) form.append("transcript_text", uploadTranscript.trim());
      if (uploadFile) form.append("video", uploadFile);
      const created = await meetingsApi.uploadMeeting(form);
      setUploadTitle("");
      setUploadTranscript("");
      setUploadFile(null);
      setShowUpload(false);
      setExpandedId(created.id);
      toast.success(tr(`Queued "${created.title}" for ingestion.`, `"${created.title}" enviada para ingestão.`));
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.list });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setUploading(false);
    }
  };

  const removeMeeting = async (item: MeetingSummary) => {
    if (!window.confirm(tr(`Delete meeting "${item.title}" and its extracted frames?`, `Excluir reunião "${item.title}" e seus prints extraídos?`))) {
      return;
    }
    try {
      await meetingsApi.deleteMeeting(item.id);
      if (expandedId === item.id) setExpandedId(null);
      toast.success(tr("Meeting deleted.", "Reunião excluída."));
      void queryClient.invalidateQueries({ queryKey: MEETING_KEYS.list });
    } catch (err) {
      toast.error(messageOf(err));
    }
  };

  if (google.isLoading || settings.isLoading) return <LoadingRows rows={3} />;
  if (google.error) return <ErrorBox error={google.error} onRetry={() => void google.refetch()} />;

  if (google.data === undefined) return <LoadingRows rows={3} />;
  const g = google.data;
  const s = settings.data;

  return (
    <div className="space-y-5">
      {/* 1. Connection & Capabilities Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border-soft bg-subtle-surface/40 p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <StatusDot tone={g.connected ? "green" : "gray"} />
          <span className="text-[13px] font-bold">
            {g.connected
              ? tr(`Google Drive connected (${g.email})`, `Google Drive conectado (${g.email})`)
              : tr("Google Drive (Meet Recordings) not connected", "Google Drive (Gravações do Meet) não conectado")}
          </span>
          <Badge tone={g.ffmpeg_available ? "green" : "yellow"}>
            {g.ffmpeg_available ? tr("FFmpeg ready", "FFmpeg pronto") : tr("FFmpeg unavailable", "FFmpeg ausente")}
          </Badge>
          {s?.transcription_enabled && (
            <Badge tone="blue">
              {tr(`BYO audio fallback: ${s.transcription_model}`, `Fallback áudio BYO: ${s.transcription_model}`)}
            </Badge>
          )}
          <InfoTip label={tr("About Google Meet & Recordings", "Sobre o Google Meet e Gravações")}>
            {tr("Uses least-privilege ", "Usa escopo mínimo ")}
            <code className="rounded bg-surface-2 px-1 py-0.5 font-mono text-[11px]">drive.meet.readonly</code>
            {tr(
              " scope. Native Google transcripts run with zero cluster CPU; FFmpeg extracts lightweight keyframes (",
              ". Transcrições nativas do Google consomem zero CPU no cluster; o FFmpeg extrai keyframes leves (",
            )}
            <code className="rounded bg-surface-2 px-1 py-0.5 font-mono text-[11px]">-skip_frame nokey</code>
            {tr(") and inspects exact timestamps on demand.", ") e captura timestamps exatos sob demanda.")}
          </InfoTip>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {g.connected ? (
            <Button
              size="sm"
              variant="danger-ghost"
              busy={disconnecting}
              icon={<Link2Off className="size-3.5" aria-hidden="true" />}
              onClick={() => void disconnect()}
            >
              {tr("Disconnect", "Desconectar")}
            </Button>
          ) : g.configured ? (
            <a href={GOOGLE_CONNECT_URL} className={buttonClass("primary")}>
              <Video className="size-3.5" aria-hidden="true" />
              {tr("Connect Google Drive", "Conectar Google Drive")}
            </a>
          ) : g.demo ? (
            <Button
              size="sm"
              variant="primary"
              busy={connectingDemo}
              icon={<Video className="size-3.5" aria-hidden="true" />}
              onClick={() => void connectDemo()}
            >
              {tr("Connect Demo Google Drive", "Conectar Google Drive Demo")}
            </Button>
          ) : (
            <Badge tone="gray">{tr("Set KUBBI_GATEWAY_PLATFORM_GOOGLE_CLIENT_ID", "Configure KUBBI_GATEWAY_PLATFORM_GOOGLE_CLIENT_ID")}</Badge>
          )}

          <Button
            size="sm"
            variant="ghost"
            icon={<Upload className="size-3.5" aria-hidden="true" />}
            onClick={() => setShowUpload((v) => !v)}
          >
            {tr("Upload / Paste", "Enviar / Colar")}
          </Button>

          {s?.can_edit && (
            <Button
              size="sm"
              variant="ghost"
              icon={<Settings2 className="size-3.5" aria-hidden="true" />}
              onClick={() => setShowSettings((v) => !v)}
            >
              {tr("Video & Audio Model", "Vídeo e Modelo de Áudio")}
            </Button>
          )}
        </div>
      </div>

      {/* 2. Admin Video & BYO Transcription Fallback Configuration */}
      {showSettings && s?.can_edit && (
        <div className="space-y-4 rounded-lg border border-border-soft bg-surface p-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold">
              {tr("Video Processing & Optional BYO Audio Transcription", "Processamento de Vídeo e Modelo BYO de Transcrição (Opcional)")}
            </h3>
            {s.has_transcription_api_key && (
              <Badge tone="green">{tr("API key configured", "API key configurada")}</Badge>
            )}
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <Field label={tr("Video visual mode", "Modo visual de vídeo")}>
              {(ctrl) => (
                <Select
                  {...ctrl}
                  value={videoMode}
                  onChange={(e) => setVideoMode(e.target.value as "ffmpeg_keyframes" | "native_video" | "disabled")}
                >
                  <option value="ffmpeg_keyframes">{tr("FFmpeg keyframes (lightweight, default)", "FFmpeg keyframes (leve, padrão)")}</option>
                  <option value="native_video">{tr("Native multimodal video (e.g. Gemini)", "Vídeo multimodal nativo (ex.: Gemini)")}</option>
                  <option value="disabled">{tr("Disabled (transcript only)", "Desabilitado (somente transcrição)")}</option>
                </Select>
              )}
            </Field>
            <Field label={tr("Max keyframes per meeting (1–30)", "Máx. keyframes por reunião (1–30)")}>
              {(ctrl) => <Input {...ctrl} type="number" min={1} max={30} value={maxKeyframes} onChange={(e) => setMaxKeyframes(e.target.value)} />}
            </Field>
            <Field label={tr("Worker concurrency limit (1–8)", "Limite de concorrência (1–8)")}>
              {(ctrl) => <Input {...ctrl} type="number" min={1} max={8} value={maxConcurrency} onChange={(e) => setMaxConcurrency(e.target.value)} />}
            </Field>
          </div>

          <div className="border-t border-border-soft/70 pt-3 space-y-3">
            <Switch
              checked={transcriptionEnabled}
              onChange={setTranscriptionEnabled}
              showLabel
              label={tr(
                "Enable BYO audio transcription fallback (used only when Google native transcript is missing)",
                "Ativar modelo BYO de transcrição de áudio (usado somente quando faltar transcrição nativa do Google)",
              )}
            />
            {transcriptionEnabled && (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <Field
                  label={tr("Transcription endpoint (OpenAI-compatible)", "Endpoint de transcrição (OpenAI-compatible)")}
                  hint={tr("e.g. https://api.groq.com/openai/v1 or https://api.openai.com/v1", "ex.: https://api.groq.com/openai/v1 ou https://api.openai.com/v1")}
                >
                  {(ctrl) => (
                    <Input
                      {...ctrl}
                      mono
                      value={transcriptionUrl}
                      onChange={(e) => setTranscriptionUrl(e.target.value)}
                      placeholder={g.demo ? "demo://transcription" : "https://api.groq.com/openai/v1"}
                    />
                  )}
                </Field>
                <Field label={tr("Transcription model", "Modelo de transcrição")}>
                  {(ctrl) => (
                    <Input
                      {...ctrl}
                      mono
                      value={transcriptionModel}
                      onChange={(e) => setTranscriptionModel(e.target.value)}
                      placeholder="whisper-large-v3-turbo"
                    />
                  )}
                </Field>
                <Field label={tr("Language", "Idioma")} optional>
                  {(ctrl) => (
                    <Input
                      {...ctrl}
                      mono
                      value={transcriptionLanguage}
                      onChange={(e) => setTranscriptionLanguage(e.target.value)}
                      placeholder="pt / en / auto"
                    />
                  )}
                </Field>
                <Field
                  label={tr("Provider API key", "API key do provedor")}
                  optional
                  hint={tr("Stored Fernet-encrypted; leave blank to keep existing key.", "Salva criptografada com Fernet; deixe vazio para manter a chave atual.")}
                >
                  {(ctrl) => (
                    <Input
                      {...ctrl}
                      type="password"
                      mono
                      value={transcriptionApiKey}
                      onChange={(e) => setTranscriptionApiKey(e.target.value)}
                      placeholder={s.has_transcription_api_key ? "••••••••" : "sk-..."}
                    />
                  )}
                </Field>
              </div>
            )}
          </div>

          <div className="flex justify-end">
            <Button size="sm" variant="primary" busy={savingSettings} onClick={() => void saveSettings()}>
              {tr("Save settings", "Salvar configurações")}
            </Button>
          </div>
        </div>
      )}

      {/* 3. Manual Upload / Transcript Form */}
      {showUpload && (
        <div className="space-y-3 rounded-lg border border-border-soft bg-surface p-4">
          <h3 className="text-sm font-bold">{tr("Import local recording or transcript", "Importar gravação local ou transcrição")}</h3>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <Field label={tr("Meeting title", "Título da reunião")} className="md:col-span-2">
              {(ctrl) => (
                <Input
                  {...ctrl}
                  value={uploadTitle}
                  onChange={(e) => setUploadTitle(e.target.value)}
                  placeholder={tr("Checkout v2 Discovery", "Discovery Checkout v2")}
                />
              )}
            </Field>
            <Field label={tr("Visibility scope", "Escopo de visibilidade")}>
              {(ctrl) => (
                <Select
                  {...ctrl}
                  value={importScope === "team" ? `team:${importTeamId}` : "personal"}
                  onChange={(e) => {
                    if (e.target.value === "personal") {
                      setImportScope("personal");
                      setImportTeamId("");
                    } else {
                      setImportScope("team");
                      setImportTeamId(e.target.value.replace("team:", ""));
                    }
                  }}
                >
                  <option value="personal">{tr("Personal (only me)", "Pessoal (só eu)")}</option>
                  {userTeams.map((team) => (
                    <option key={String(team.id)} value={`team:${team.id}`}>
                      {tr(`Team: ${team.name}`, `Time: ${team.name}`)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          <Field label={tr("Video file (MP4 / WebM)", "Arquivo de vídeo (MP4 / WebM)")} optional>
            {(ctrl) => (
              <input
                {...ctrl}
                type="file"
                accept="video/mp4,video/webm,video/quicktime"
                onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                className="text-xs text-muted"
              />
            )}
          </Field>
          <Field label={tr("Transcript text", "Texto da transcrição")} optional>
            {(ctrl) => (
              <Textarea
                {...ctrl}
                mono
                value={uploadTranscript}
                onChange={(e) => setUploadTranscript(e.target.value)}
                placeholder="[00:00] Fernanda (PO): Objective of Checkout v2..."
              />
            )}
          </Field>
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setShowUpload(false)}>
              {tr("Cancel", "Cancelar")}
            </Button>
            <Button size="sm" variant="primary" busy={uploading} disabled={!uploadTitle.trim()} onClick={() => void submitUpload()}>
              {tr("Import & Process", "Importar e Processar")}
            </Button>
          </div>
        </div>
      )}

      {/* 4. Available Google Drive Meet Recordings */}
      {g.connected && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-bold uppercase tracking-wide text-muted">
              {tr("Available in Google Drive (Meet Recordings)", "Disponíveis no Google Drive (Meet Recordings)")}
            </span>
            <div className="flex items-center gap-2">
              <Select
                aria-label={tr("Target scope", "Escopo de destino")}
                className="h-7 w-44 text-xs"
                value={importScope === "team" ? `team:${importTeamId}` : "personal"}
                onChange={(e) => {
                  if (e.target.value === "personal") {
                    setImportScope("personal");
                    setImportTeamId("");
                  } else {
                    setImportScope("team");
                    setImportTeamId(e.target.value.replace("team:", ""));
                  }
                }}
              >
                <option value="personal">{tr("Import as Personal", "Importar como Pessoal")}</option>
                {userTeams.map((team) => (
                  <option key={String(team.id)} value={`team:${team.id}`}>
                    {tr(`Share with ${team.name}`, `Compartilhar com ${team.name}`)}
                  </option>
                ))}
              </Select>
              <IconButton label={tr("Refresh Drive list", "Atualizar lista do Drive")} onClick={() => void driveFiles.refetch()}>
                <RefreshCw className={driveFiles.isFetching ? "size-3.5 animate-spin" : "size-3.5"} aria-hidden="true" />
              </IconButton>
            </div>
          </div>

          {driveFiles.isLoading ? (
            <LoadingRows rows={2} />
          ) : driveFiles.data && driveFiles.data.length > 0 ? (
            <div className="divide-y divide-border-soft/70 rounded-lg border border-border-soft">
              {driveFiles.data.map((file) => (
                <div key={file.id} className="flex flex-wrap items-center gap-3 px-3.5 py-2.5">
                  <Video className="size-4 shrink-0 text-muted" aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] font-semibold">{file.title}</div>
                    <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-xs text-subtle">
                      {file.has_transcript ? (
                        <Badge tone="green">{tr("Native transcript", "Transcrição nativa")}</Badge>
                      ) : (
                        <Badge tone="yellow">{tr("No transcript (video only)", "Sem transcrição (só vídeo)")}</Badge>
                      )}
                      {file.has_video && <Badge tone="blue">{tr("Video MP4", "Vídeo MP4")}</Badge>}
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="solid"
                    busy={importingId === file.id}
                    icon={<CloudDownload className="size-3.5" aria-hidden="true" />}
                    onClick={() => void importDriveFile(file)}
                  >
                    {tr("Import", "Importar")}
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-muted">
              {tr("No Meet recordings or transcripts found in your Drive yet.", "Nenhuma gravação ou transcrição do Meet encontrada no seu Drive ainda.")}
            </p>
          )}
        </div>
      )}

      {/* 5. Ingested Meetings List */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-bold uppercase tracking-wide text-muted">
            {tr("Ingested meetings available to AI agents", "Reuniões ingeridas disponíveis aos agentes de IA")}
          </span>
          <IconButton label={tr("Refresh meetings", "Atualizar reuniões")} onClick={() => void meetings.refetch()}>
            <RefreshCw className={meetings.isFetching ? "size-3.5 animate-spin" : "size-3.5"} aria-hidden="true" />
          </IconButton>
        </div>

        {meetings.isLoading ? (
          <LoadingRows rows={2} />
        ) : meetings.data && meetings.data.length > 0 ? (
          <div className="divide-y divide-border-soft/70 rounded-lg border border-border-soft">
            {meetings.data.map((m) => {
              const expanded = expandedId === m.id;
              return (
                <div key={m.id}>
                  <div className="flex flex-wrap items-center gap-3 px-3.5 py-2.5">
                    <StatusDot tone={statusTone(m.status)} label={m.status} />
                    <button
                      type="button"
                      className="min-w-0 flex-1 text-left hover:underline"
                      onClick={() => setExpandedId(expanded ? null : m.id)}
                    >
                      <span className="block truncate text-[13px] font-bold">{m.title}</span>
                      <span className="flex flex-wrap items-center gap-2 pt-0.5 text-xs text-subtle">
                        <span>{m.scope === "team" ? tr("team", "time") : tr("personal", "pessoal")}</span>
                        <span>·</span>
                        <span>{m.transcript_source}</span>
                        {m.duration && (
                          <>
                            <span>·</span>
                            <span className="font-mono">{m.duration}</span>
                          </>
                        )}
                        <span>·</span>
                        <span>
                          {m.frame_count} {tr("frames", "prints")}
                        </span>
                        {m.created_at && (
                          <>
                            <span>·</span>
                            <span>{formatRelative(m.created_at)}</span>
                          </>
                        )}
                      </span>
                    </button>
                    <div className="flex items-center gap-1.5">
                      {m.knowledge_resource_id && (
                        <Link
                          to={`/biblioteca/${m.knowledge_resource_id}`}
                          className={buttonClass("ghost", "sm")}
                          title={tr("Open indexed meeting in Library", "Abrir reunião indexada na Biblioteca")}
                        >
                          <BookOpen className="size-3.5" aria-hidden="true" />
                          {tr("Library", "Biblioteca")}
                        </Link>
                      )}
                      <Button size="sm" variant="ghost" onClick={() => setExpandedId(expanded ? null : m.id)}>
                        {expanded ? tr("Hide", "Ocultar") : tr("Inspect", "Inspecionar")}
                      </Button>
                      <IconButton label={tr("Delete meeting", "Excluir reunião")} onClick={() => void removeMeeting(m)}>
                        <Trash2 className="size-3.5" aria-hidden="true" />
                      </IconButton>
                    </div>
                  </div>
                  {expanded && <MeetingInspector meetingId={m.id} />}
                </div>
              );
            })}
          </div>
        ) : (
          <EmptyState
            placement="upper"
            icon={<Video className="size-5" />}
            title={tr("No meetings ingested yet", "Nenhuma reunião ingerida ainda")}
            message={tr(
              "Connect Google Drive or upload a recording so AI agents can read transcripts, inspect Figma/screen frames, and draft engineering specs.",
              "Conecte o Google Drive ou envie uma gravação para os agentes lerem transcrições, inspecionarem telas/Figma e montarem specs técnicas.",
            )}
          />
        )}
      </div>
    </div>
  );
}
