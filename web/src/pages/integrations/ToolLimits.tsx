// Integrations → a connector's "Limits & queue" (ADR 0010). The screen is generated from the
// connector's manifest: the same generic limits on every tool (ceiling, per person, per team, queue
// wait) plus the tool's own guards (Elasticsearch: time window, timeout, results), each with the
// range the manifest allows. Presets are half / the default / double. Values apply in seconds, with
// no restart; "Observe only first" shows who the new limits would hold before they refuse anyone.
import { useQuery } from "@tanstack/react-query";
import { Activity, Gauge, PlayCircle } from "lucide-react";
import { useEffect, useState } from "react";
import type { AlertSource } from "../../api/alerts";
import { knobValue, type LimitKnob, laneLabel, type Preset, type Simulation, type ToolHost, type ToolLimits, toolLimitsApi } from "../../api/toolLimits";
import { InfoTip } from "../../components/InfoTip";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Switch } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";

export const TOOL_LIMITS_KEY = ["integrations", "tool-limits"] as const;

const PRESET_IDS: Preset[] = ["conservador", "padrao", "alto", "custom"];

function Metric({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="rounded-lg bg-surface-2 px-3 py-2">
      <span className="block text-xs text-muted">{label}</span>
      <span className="text-lg font-bold">{value}</span>
      {detail && <span className="ml-1.5 text-xs text-subtle">{detail}</span>}
    </div>
  );
}

function HostState({ host, shadow }: { host: ToolHost; shadow: boolean }) {
  const { tr } = useI18n();
  const floor = Math.max(1, Math.ceil(host.ceiling / 4));
  const lanes = (Object.keys(host.waiting_by_lane) as (keyof typeof host.waiting_by_lane)[]).filter((lane) => host.waiting_by_lane[lane] > 0);
  return (
    <section aria-label={tr(`Status on ${host.host}`, `Estado em ${host.host}`)} className="space-y-2">
      <p className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <Activity className="size-3.5" aria-hidden="true" />
        <span className="font-mono">{host.host}</span>
        {host.paused_until && (
          <Badge tone="yellow">
            {tr("paused until", "pausado até")} <RelativeTime value={host.paused_until} />
          </Badge>
        )}
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Metric label={tr("Running", "Em execução")} value={`${host.running} / ${host.limit}`} />
        <Metric label={tr("Queued", "Na fila")} value={String(host.waiting)} detail={lanes.map((lane) => `${host.waiting_by_lane[lane]} ${laneLabel(lane).toLowerCase()}`).join(" · ") || undefined} />
        <Metric label={tr("Current limit", "Limite atual")} value={String(host.limit)} detail={tr(`scales ${floor}–${host.ceiling}`, `ajusta ${floor}–${host.ceiling}`)} />
        <Metric label={tr("Tool 429s (1 h)", "429 da ferramenta (1 h)")} value={String(host.hour.pushed_back)} detail={host.hour.wait_p50_ms != null ? tr(`p50 wait ${host.hour.wait_p50_ms} ms`, `espera p50 ${host.hour.wait_p50_ms} ms`) : undefined} />
      </div>
      <p className="text-xs text-subtle">
        {tr(
          `Last hour: ${host.hour.served} served · ${host.hour.refused} refused after queue timeout`,
          `Última hora: ${host.hour.served} atendidas · ${host.hour.refused} recusadas por esperar demais`,
        )}
        {shadow && tr(` · ${host.hour.would_wait} would have waited under new limits`, ` · ${host.hour.would_wait} teriam esperado com os novos limites`)}
      </p>
    </section>
  );
}

function KnobField({ knob, value, onChange, disabled }: { knob: LimitKnob; value: number; onChange: (value: number) => void; disabled: boolean }) {
  const { tr } = useI18n();
  const out = value < knob.min || value > knob.max || !Number.isInteger(value);
  return (
    <Field
      label={
        <>
          {knob.label} {knob.hint && <InfoTip label={tr(`About ${knob.label}`, `Sobre ${knob.label}`)}>{knob.hint}</InfoTip>}
        </>
      }
      hint={tr(`${knobValue(knob, knob.min)} to ${knobValue(knob, knob.max)} (default ${knobValue(knob, knob.default)})`, `${knobValue(knob, knob.min)} a ${knobValue(knob, knob.max)} (padrão ${knobValue(knob, knob.default)})`)}
      error={out ? tr(`Use a value between ${knob.min} and ${knob.max}.`, `Use um valor entre ${knob.min} e ${knob.max}.`) : undefined}
    >
      {(control) => (
        <span className="flex items-center gap-2">
          <Input {...control} type="number" inputMode="numeric" min={knob.min} max={knob.max} step={1} value={Number.isNaN(value) ? "" : value} disabled={disabled} onChange={(event) => onChange(event.target.valueAsNumber)} className="w-28" />
          <span className="text-xs text-muted">{knob.unit === "days" ? tr("days", "dias") : knob.unit === "seconds" ? tr("seconds", "segundos") : ""}</span>
        </span>
      )}
    </Field>
  );
}

function SimulationResult({ result }: { result: Simulation }) {
  const { locale, tr } = useI18n();
  const path = result.limit.map((point) => Math.floor(point.limit)).filter((value, i, all) => i === 0 || value !== all[i - 1]);
  return (
    <div className="space-y-2 rounded-lg border border-border-soft p-3 text-xs">
      <p className="font-bold">
        {tr(`Simulated burst in ${result.seconds.toLocaleString(locale)} s`, `Rajada simulada em ${result.seconds.toLocaleString(locale)} s`)}
        {path.length > 1 && ` · ${tr("limit", "limite")}: ${path.join(" → ")}`}
      </p>
      <table className="w-full text-left">
        <thead className="text-muted">
          <tr>
            <th className="py-1 font-semibold">{tr("Person", "Pessoa")}</th>
            <th className="font-semibold">{tr("Lane", "Faixa")}</th>
            <th className="font-semibold">{tr("Served", "Atendidas")}</th>
            <th className="font-semibold">{tr("Refused", "Recusadas")}</th>
            <th className="font-semibold">{tr("Wait p50 / max", "Espera p50 / máx.")}</th>
          </tr>
        </thead>
        <tbody>
          {result.people.map((p) => (
            <tr key={`${p.who}-${p.lane}`} className="border-t border-border-soft">
              <td className="py-1">{p.who}</td>
              <td>{laneLabel(p.lane)}</td>
              <td>
                {p.ok} {tr("of", "de")} {p.calls}
                {p.retried > 0 && <span className="text-subtle"> ({tr(`${p.retried} retried`, `${p.retried} na 2ª tentativa`)})</span>}
              </td>
              <td>{p.refused}</td>
              <td>{p.wait_p50_ms != null ? `${p.wait_p50_ms} / ${p.wait_max_ms} ms` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ToolLimitsDialog({ kind, sources, demo, onClose }: { kind: string; sources: AlertSource[]; demo: boolean; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const catalog = useQuery({ queryKey: TOOL_LIMITS_KEY, queryFn: ({ signal }) => toolLimitsApi.catalog(signal), refetchInterval: 2_000 });
  const current = catalog.data?.connectors.find((c) => c.kind === kind);
  const canManage = Boolean(catalog.data?.can_manage);
  const [form, setForm] = useState<{ version: number; preset: Preset; values: Record<string, number>; shadow: boolean } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [simulating, setSimulating] = useState(false);
  const [simulation, setSimulation] = useState<Simulation | null>(null);
  const presetLabel = (id: Preset) => {
    switch (id) {
      case "conservador":
        return tr("Conservative", "Conservador");
      case "padrao":
        return tr("Default", "Padrão");
      case "alto":
        return tr("High", "Alto");
      case "custom":
        return tr("Custom", "Personalizado");
    }
  };

  // The form starts from what is saved, and follows it when someone else saves (new version).
  useEffect(() => {
    if (current && (!form || form.version !== current.version)) {
      setForm({ version: current.version, preset: current.preset, values: { ...current.values }, shadow: current.shadow });
    }
  }, [current, form]);

  if (!current || !form) {
    return (
      <Dialog open onClose={onClose} title={tr("Limits & queue", "Limites e fila")} size="lg">
        {catalog.error ? <InlineError error={catalog.error} /> : <LoadingRows rows={4} />}
      </Dialog>
    );
  }
  const knobs = [...current.spec.limits, ...current.spec.guards];
  const invalid = knobs.some((k) => {
    const value = form.values[k.key];
    return !Number.isInteger(value) || value < k.min || value > k.max;
  });

  const choose = (preset: Preset) => {
    setError(null);
    setForm({ ...form, preset, values: preset === "custom" ? form.values : { ...current.spec.presets[preset] } });
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const saved: ToolLimits = await toolLimitsApi.put(kind, {
        preset: form.preset,
        values: form.preset === "custom" ? form.values : undefined,
        shadow: form.shadow,
        version: form.version,
      });
      queryClient.setQueryData(TOOL_LIMITS_KEY, (old: typeof catalog.data) => (old ? { ...old, connectors: old.connectors.map((c) => (c.kind === kind ? saved : c)) } : old));
      setForm({ version: saved.version, preset: saved.preset, values: { ...saved.values }, shadow: saved.shadow });
      toast.success(form.shadow ? tr("Limits saved in observe-only mode.", "Limites salvos em modo observação.") : tr("Limits saved.", "Limites salvos."));
    } catch (failure) {
      setError(failure);
    } finally {
      setSaving(false);
    }
  };

  const simulate = async () => {
    const source = sources.find((s) => s.enabled) ?? sources[0];
    if (!source) return;
    setSimulating(true);
    setSimulation(null);
    try {
      setSimulation(await toolLimitsApi.simulate(kind, source.id));
    } catch (failure) {
      toast.error(messageOf(failure));
    } finally {
      setSimulating(false);
    }
  };

  return (
    <Dialog
      open
      onClose={onClose}
      size="lg"
      title={
        <span className="flex items-center gap-2">
          <Gauge className="size-4" aria-hidden="true" /> {current.name} · {tr("Limits & queue", "Limites e fila")}
        </span>
      }
      footer={
        <>
          <span className="mr-auto self-center text-xs text-subtle">
            {current.updated_at ? (
              <>
                {tr("Updated by", "Alterado por")} {current.updated_by_person?.display_name ?? current.updated_by} <RelativeTime value={current.updated_at} />
              </>
            ) : (
              tr("Using connector defaults.", "Usando o padrão do conector.")
            )}
          </span>
          <Button variant="ghost" onClick={onClose}>
            {t("common.close")}
          </Button>
          {canManage && (
            <Button variant="primary" busy={saving} disabled={invalid} onClick={save}>
              {tr("Save limits", "Salvar limites")}
            </Button>
          )}
        </>
      }
    >
      <div className="space-y-4 text-[13px]">
        <p className="flex items-center gap-1 text-muted">
          {tr("Every call to this tool goes through this queue.", "Toda chamada a esta ferramenta passa por esta fila.")}
          <InfoTip label={tr("How the queue prioritizes calls", "Como a fila divide a vez")}>
            {tr(
              "Turns are shared fairly across teams and people. Detection goes first, and people go ahead of agents.",
              "A vez é dividida entre os times e, no time, entre as pessoas. A detecção vem primeiro e pessoas vão antes dos agentes.",
            )}
          </InfoTip>
        </p>

        <fieldset className="flex flex-wrap gap-1.5 border-0 p-0">
          <legend className="sr-only">{tr("Preset", "Predefinição")}</legend>
          {PRESET_IDS.map((id) => (
            <button
              key={id}
              type="button"
              aria-pressed={form.preset === id}
              disabled={!canManage}
              onClick={() => choose(id)}
              className={cn("rounded-pill border px-3 py-1 text-[13px] font-semibold", form.preset === id ? "border-primary bg-primary-soft text-primary-fg" : "border-border-soft hover:bg-hover", !canManage && "cursor-default opacity-70")}
            >
              {presetLabel(id)}
            </button>
          ))}
        </fieldset>

        <div className="space-y-3 pt-1">
          {current.hosts.length ? (
            current.hosts.map((host) => <HostState key={host.host} host={host} shadow={current.shadow} />)
          ) : (
            <p className="text-xs text-subtle">{tr("No calls to this tool yet.", "Nenhuma chamada a esta ferramenta ainda.")}</p>
          )}
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          {knobs.map((knob) => (
            <KnobField key={knob.key} knob={knob} value={form.values[knob.key]} disabled={!canManage} onChange={(value) => setForm({ ...form, preset: "custom", values: { ...form.values, [knob.key]: value } })} />
          ))}
        </div>

        <div className="flex flex-col gap-1 rounded-lg bg-surface-2 px-3 py-2">
          <Switch checked={form.shadow} disabled={!canManage} onChange={(shadow) => setForm({ ...form, shadow })} label={tr("Observe only first", "Só observar primeiro")} showLabel />
          <span className="text-xs text-muted">{tr("No calls are refused; the platform tracks who would be held.", "Ninguém é recusado; a plataforma marca quem seria segurado.")}</span>
        </div>

        {!canManage && <p className="text-xs text-muted">{tr("Only an organization administrator can change these limits.", "Só o admin da organização altera estes limites.")}</p>}
        <InlineError error={error} />

        {demo && canManage && sources.length > 0 && current.kind === "elk" && (
          <div className="space-y-2 border-t border-border-soft pt-3">
            <Button size="sm" icon={<PlayCircle className="size-4" aria-hidden="true" />} busy={simulating} onClick={simulate}>
              {tr("Simulate agent burst", "Simular rajada de agentes")}
            </Button>
            <p className="flex items-center gap-1 text-xs text-subtle">
              {tr("Demo against the synthetic Elasticsearch.", "Demonstração contra o Elasticsearch sintético.")}
              <InfoTip label={tr("About the simulation", "Sobre a simulação")}>
                {tr(
                  "24 agent searches from two people plus 3 analyst searches right after. The synthetic Elasticsearch handles 4 concurrent queries and returns 429 above that.",
                  "24 buscas de agentes de duas pessoas e 3 de um analista logo depois. O Elasticsearch sintético aguenta 4 buscas e devolve 429 acima disso.",
                )}
              </InfoTip>
            </p>
            {simulation && <SimulationResult result={simulation} />}
          </div>
        )}
      </div>
    </Dialog>
  );
}
