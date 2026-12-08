import { Activity, History, Pencil, Play, Plus } from "lucide-react";
import { useState } from "react";
import type { ModelChoice } from "../api/models";
import { api } from "../api/platform";
import type { Agent, Heartbeat, HeartbeatFields, HeartbeatStatus } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { ModelPicker } from "../components/ModelPicker";
import { LogViewer } from "../components/LogViewer";
import { PageHeader } from "../components/PageHeader";
import { ErrorBox, InlineError, LoadingRows } from "../components/QueryState";
import { RunningDots } from "../components/RunningDots";
import { RelativeTime } from "../components/RelativeTime";
import { type DotTone, StatusDot } from "../components/StatusDot";
import { Button, IconButton } from "../components/ui/button";
import { Dialog } from "../components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "../components/ui/field";
import { sameId, useSession } from "../context/session";
import { useToast } from "../context/toast";
import { tr, useI18n } from "../i18n";
import { messageOf } from "../lib/errors";
import { formatDateTime, formatInterval } from "../lib/format";
import { HEARTBEAT_LABELS } from "../lib/labels";
import { isActiveRun, keys, queryClient, useAgents, useHeartbeats, useRuns } from "../lib/queries";
import { useTitle } from "../lib/useTitle";

/** "15 min", "1 h", "2 h 30", "1 day". */
function intervalShort(minutes: number): string {
  if (minutes % 1440 === 0) return minutes === 1440 ? tr("1 day", "1 dia") : tr(`${minutes / 1440} days`, `${minutes / 1440} dias`);
  if (minutes >= 60) return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60}` : ""}`;
  return `${minutes} min`;
}

/** Time until a future moment, short: "47s", "12m", "3h". */
function shortAhead(value: string): string {
  const ms = new Date(value).getTime() - Date.now();
  if (Number.isNaN(ms) || ms <= 0) return tr("moments", "instantes");
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m}m` : `${Math.round(m / 60)}h`;
}

const TONES: Record<HeartbeatStatus, DotTone> = { ok: "green", warn: "yellow", crit: "critical", error: "gray" };

/** ADR 0017: how long the same open notice waits before it is sent again. */
const REPEATS = [60, 240, 720, 1440, 10080];

function HeartbeatForm({ heartbeat, agents, onClose }: { heartbeat: Heartbeat | null; agents: Agent[]; onClose: () => void }) {
  const { t, tr: t2 } = useI18n();
  const { roleIn, teamById } = useSession();
  const toast = useToast();
  // A heartbeat runs with its creator's credentials: only agents of the creator's own teams.
  const choices = heartbeat ? agents : agents.filter((agent) => roleIn(agent.team_id) !== null);
  const [agentId, setAgentId] = useState(heartbeat ? String(heartbeat.agent_id) : String(choices[0]?.id ?? ""));
  const [name, setName] = useState(heartbeat?.name ?? "");
  const [minutesText, setMinutesText] = useState(String(heartbeat?.interval_minutes ?? 60));
  const [prompt, setPrompt] = useState(heartbeat?.prompt ?? "");
  const [enabled, setEnabled] = useState(heartbeat?.enabled ?? true);
  const [repeat, setRepeat] = useState(String(heartbeat?.repeat_minutes ?? 240));
  const [modelChoice, setModelChoice] = useState<ModelChoice | null>(heartbeat?.model && heartbeat.provider_id != null ? { provider_id: heartbeat.provider_id, model: heartbeat.model } : null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const minutes = Number(minutesText);
  const valid = Number.isInteger(minutes) && minutes >= 5 && minutes <= 1440;

  const submit = async () => {
    setTouched(true);
    const agent = choices.find((a) => String(a.id) === agentId);
    if ((!heartbeat && !agent) || !name.trim() || !prompt.trim() || !valid) return;
    const fields: HeartbeatFields = {
      name: name.trim(),
      interval_minutes: minutes,
      prompt: prompt.trim(),
      enabled,
      repeat_minutes: Number(repeat),
      ...(modelChoice ? { model: modelChoice.model, provider_id: modelChoice.provider_id } : heartbeat?.provider_id != null ? { model: null, provider_id: null } : {}),
    };
    setBusy(true);
    setError(null);
    try {
      // PATCH never carries agent_id: a heartbeat stays bound to its agent.
      if (heartbeat) await api.updateHeartbeat(heartbeat.id, fields);
      else if (agent) await api.createHeartbeat({ ...fields, agent_id: agent.id, name: name.trim(), interval_minutes: minutes, prompt: prompt.trim() });
      void queryClient.invalidateQueries({ queryKey: keys.heartbeats });
      toast.success(heartbeat ? t2("Heartbeat updated.", "Heartbeat atualizado.") : t2("Heartbeat created.", "Heartbeat criado."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={heartbeat ? t2(`Edit ${heartbeat.name}`, `Editar ${heartbeat.name}`) : t2("New heartbeat", "Novo heartbeat")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {heartbeat ? t("common.save") : t2("Create heartbeat", "Criar heartbeat")}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field
          className="sm:col-span-2"
          label={t2("Agent", "Agente")}
          error={touched && !agentId ? t2("Pick an agent.", "Escolha um agente.") : null}
          hint={heartbeat ? t2("A heartbeat's agent cannot be changed.", "O agente de um heartbeat não muda.") : t2("Agents from the teams you belong to.", "Agentes dos times de que você participa.")}
        >
          {(control) => (
            <Select {...control} value={agentId} disabled={Boolean(heartbeat)} onChange={(e) => setAgentId(e.target.value)}>
              {choices.length === 0 && <option value="">{t2("No agent available", "Nenhum agente disponível")}</option>}
              {choices.map((agent) => (
                <option key={String(agent.id)} value={String(agent.id)}>
                  {agent.name} — {teamById(agent.team_id)?.name ?? t2("team", "time")}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field className="sm:col-span-2" label={t2("Name", "Nome")} error={touched && !name.trim() ? t2("Give the heartbeat a name.", "Dê um nome ao heartbeat.") : null}>
          {(control) => <Input {...control} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label={t2("Interval (minutes)", "Intervalo (minutos)")} error={!valid ? t2("Between 5 and 1440 minutes.", "Entre 5 e 1440 minutos.") : null} hint={valid ? formatInterval(minutes) : undefined}>
          {(control) => <Input {...control} mono type="number" min={5} max={1440} value={minutesText} onChange={(e) => setMinutesText(e.target.value)} />}
        </Field>
        <Field label={t2("Repeat same alert", "Repetir o mesmo aviso")} hint={t2("Changes notify immediately.", "Mudanças avisam na hora.")}>
          {(control) => (
            <Select {...control} value={repeat} onChange={(e) => setRepeat(e.target.value)}>
              {REPEATS.map((minutes) => (
                <option key={minutes} value={String(minutes)}>
                  {t2(`every ${intervalShort(minutes)}`, `a cada ${intervalShort(minutes)}`)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className="text-[13px] font-bold">{t2("Model", "Modelo")}</span>
          <ModelPicker
            area="soc"
            protocol="openai"
            teamId={choices.find((a) => String(a.id) === agentId)?.team_id ?? heartbeat?.team_id}
            value={modelChoice}
            onChange={setModelChoice}
            label={t2("Heartbeat model", "Modelo da rotina")}
            defaultLabel={t2("Agent model", "Modelo do agente")}
            className="w-fit"
          />
        </div>
        <Field
          className="sm:col-span-2"
          label={t2("Instruction", "Instrução")}
          hint={t2("The agent responds with STATUS: ok, warn, or crit on the 1st line.", "O agente responde STATUS: ok, warn ou crit na 1ª linha.")}
          error={touched && !prompt.trim() ? t2("Write what the agent should check.", "Escreva o que o agente deve verificar.") : null}
        >
          {(control) => <Textarea {...control} rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} />}
        </Field>
        <Switch checked={enabled} onChange={setEnabled} label={t2("Heartbeat enabled", "Heartbeat ligado")} showLabel />
      </div>
      <div className="pt-3">
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function RunsDrawer({ heartbeat, onClose }: { heartbeat: Heartbeat; onClose: () => void }) {
  const { tr: t2 } = useI18n();
  const runs = useRuns({ heartbeat_id: heartbeat.id });
  const list = [...(runs.data ?? [])].sort((a, b) => String(b.started_at ?? "").localeCompare(String(a.started_at ?? "")));
  return (
    <Dialog open variant="drawer" title={heartbeat.name} onClose={onClose}>
      <p className="font-mono text-xs text-muted">{heartbeat.prompt}</p>
      {(heartbeat.notified_status === "warn" || heartbeat.notified_status === "crit") && heartbeat.notified_at && (
        <p className="mt-3 flex items-center gap-2 text-xs text-muted">
          <StatusDot tone={TONES[heartbeat.notified_status]} label={HEARTBEAT_LABELS[heartbeat.notified_status]} showLabel />
          <span>
            {t2("notified", "avisado")} <RelativeTime long value={heartbeat.notified_at} /> · {t2("repeats every", "repete a cada")} {intervalShort(heartbeat.repeat_minutes ?? 240)}
          </span>
        </p>
      )}
      <div className="mt-4 space-y-3">
        {runs.data === undefined ? (
          runs.error ? <ErrorBox error={runs.error} /> : <LoadingRows rows={4} />
        ) : list.length === 0 ? (
          <p className="text-[13px] text-subtle">{t2('Has not run yet. Use "Run now".', "Ainda não rodou. Use “Executar agora”.")}</p>
        ) : (
          list.slice(0, 20).map((run) => (
            <div key={String(run.id)} className="space-y-1.5">
              <p className="flex items-center gap-2 text-xs text-muted">
                {isActiveRun(run) ? <RunningDots /> : <StatusDot tone={run.status === "failed" ? "critical" : "gray"} />}
                <span className="font-mono">{formatDateTime(run.started_at)}</span>
                {run.error && <span className="text-critical-fg">{run.error}</span>}
              </p>
              <LogViewer text={run.output} emptyText={isActiveRun(run) ? t2("Waiting for output…", "Aguardando saída…") : t2("No output.", "Sem saída.")} />
            </div>
          ))
        )}
      </div>
    </Dialog>
  );
}

type Dialogs = { kind: "form"; heartbeat: Heartbeat | null } | { kind: "runs"; heartbeat: Heartbeat } | null;

export function HeartbeatsPage() {
  const { t, tr: t2 } = useI18n();
  const { me, canManageTeam } = useSession();
  const toast = useToast();
  const [dialog, setDialog] = useState<Dialogs>(null);
  const [running, setRunning] = useState<string | null>(null);
  useTitle(t("nav.heartbeats"));
  const heartbeats = useHeartbeats();
  const agents = useAgents();
  const agentName = (id: Heartbeat["agent_id"]) => agents.data?.find((a) => sameId(a.id, id))?.name ?? "—";
  const canManage = (h: Heartbeat) => h.created_by === me.subject || canManageTeam(h.team_id);
  const list = heartbeats.data ?? [];
  const counts = (["ok", "warn", "crit", "error"] as const).map((status) => [status, list.filter((h) => h.last_status === status).length] as const);

  const toggle = async (heartbeat: Heartbeat, enabled: boolean) => {
    queryClient.setQueryData(keys.heartbeats, (rows: Heartbeat[] | undefined) => rows?.map((h) => (h.id === heartbeat.id ? { ...h, enabled } : h)));
    try {
      await api.updateHeartbeat(heartbeat.id, { enabled });
    } catch (err) {
      toast.error(messageOf(err));
    }
    void queryClient.invalidateQueries({ queryKey: keys.heartbeats });
  };

  const runNow = async (heartbeat: Heartbeat) => {
    setRunning(String(heartbeat.id));
    try {
      await api.runHeartbeat(heartbeat.id);
      toast.success(t2(`${heartbeat.name}: run started.`, `${heartbeat.name}: execução iniciada.`));
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      setDialog({ kind: "runs", heartbeat });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setRunning(null);
    }
  };

  return (
    <>
      <PageHeader
        title={t("nav.heartbeats")}
        actions={
          me.memberships.length > 0 ? (
            <Button variant="primary" onClick={() => setDialog({ kind: "form", heartbeat: null })} icon={<Plus className="size-4" aria-hidden="true" />}>
              {t2("New heartbeat", "Novo heartbeat")}
            </Button>
          ) : null
        }
      />
      <div className="flex flex-wrap items-center gap-4 border-b border-border-soft px-4 py-2 text-[13px] md:px-6">
        {counts.map(([status, count]) => (
          <span key={status} className="flex items-center gap-1.5">
            <StatusDot tone={TONES[status]} />
            <span className="text-muted">{HEARTBEAT_LABELS[status]}</span>
            <span className="font-bold tabular-nums">{count}</span>
          </span>
        ))}
      </div>
      <div className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
        {heartbeats.data === undefined ? (
          <div className="px-6 py-4">{heartbeats.error ? <ErrorBox error={heartbeats.error} onRetry={() => void heartbeats.refetch()} /> : <LoadingRows />}</div>
        ) : list.length === 0 ? (
          <EmptyState
            icon={<Activity className="size-5" />}
            title={t2("No heartbeats", "Nenhum heartbeat")}
            message={t2("Create a heartbeat for an agent to check something on a schedule.", "Crie um heartbeat para um agente verificar algo em intervalos.")}
          />
        ) : (
          <>
          <div className="hidden h-8 items-center gap-3 border-b border-border-soft px-4 text-xs font-bold text-muted sm:flex md:px-6" aria-hidden="true">
            <span className="w-24 shrink-0">{t2("Status", "Status")}</span>
            <span className="min-w-0 flex-1">{t2("Heartbeat · agent", "Heartbeat · agente")}</span>
            <span className="w-24">{t2("Interval", "Intervalo")}</span>
            <span className="hidden w-24 md:inline">{t2("Last", "Última")}</span>
            <span className="hidden w-28 lg:inline">{t2("Next", "Próxima")}</span>
            <span className="w-[136px] text-right">{t2("Actions", "Ações")}</span>
          </div>
          {list.map((heartbeat) => {
            const status = heartbeat.last_status;
            const manage = canManage(heartbeat);
            return (
              <div key={String(heartbeat.id)} className="group flex h-10 items-center gap-3 border-b border-border-soft/70 px-4 hover:bg-hover md:px-6">
                <StatusDot tone={status ? TONES[status] : "gray"} label={!heartbeat.enabled ? t2("Paused", "Pausado") : status ? HEARTBEAT_LABELS[status] : t2("No runs", "Sem execução")} showLabel className="w-24" />
                <button type="button" onClick={() => setDialog({ kind: "runs", heartbeat })} className="min-w-0 flex-1 truncate text-left text-[13px] font-bold">
                  {heartbeat.name}
                  <span className="ml-2 font-normal text-muted">{agentName(heartbeat.agent_id)}</span>
                </button>
                <span className="hidden w-24 text-xs text-muted sm:inline">{intervalShort(heartbeat.interval_minutes)}</span>
                <span className="hidden w-24 md:inline">{heartbeat.last_run_at ? <RelativeTime value={heartbeat.last_run_at} /> : <span className="text-xs text-muted">{t2("never", "nunca")}</span>}</span>
                <span className="hidden w-28 lg:inline">
                  {heartbeat.enabled && heartbeat.next_run_at ? (
                    <span className="text-xs text-muted" title={formatDateTime(heartbeat.next_run_at)}>
                      {t2("in", "em")} {shortAhead(heartbeat.next_run_at)}
                    </span>
                  ) : (
                    <span className="text-xs text-muted">{t2("paused", "pausado")}</span>
                  )}
                </span>
                <span className="flex shrink-0 items-center gap-0.5">
                  <Switch checked={heartbeat.enabled} disabled={!manage} onChange={(on) => void toggle(heartbeat, on)} label={t2(`Enable or pause ${heartbeat.name}`, `Ligar ou pausar ${heartbeat.name}`)} />
                  {manage && (
                    <IconButton label={t2("Run now", "Executar agora")} disabled={running === String(heartbeat.id)} onClick={() => void runNow(heartbeat)}>
                      <Play className="size-4" aria-hidden="true" />
                    </IconButton>
                  )}
                  <IconButton label={t2("Runs", "Execuções")} onClick={() => setDialog({ kind: "runs", heartbeat })}>
                    <History className="size-4" aria-hidden="true" />
                  </IconButton>
                  {manage && (
                    <IconButton label={t("common.edit")} onClick={() => setDialog({ kind: "form", heartbeat })}>
                      <Pencil className="size-4" aria-hidden="true" />
                    </IconButton>
                  )}
                </span>
              </div>
            );
          })}
          </>
        )}
      </div>
      {dialog?.kind === "form" && <HeartbeatForm heartbeat={dialog.heartbeat} agents={agents.data ?? []} onClose={() => setDialog(null)} />}
      {dialog?.kind === "runs" && <RunsDrawer heartbeat={dialog.heartbeat} onClose={() => setDialog(null)} />}
    </>
  );
}
