// Integrations → security & alert tools (ADR 0009). Each tool is a declarative connector: its
// manifest declares the form below (fields, regions, secrets), how it is read, and how an alert
// maps to an OCSF finding. Elastic Security and CrowdStrike Falcon open items with SLA that follow
// the alert; firewalls only execute actions, with writes requiring human approval.
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, Cloud, Crosshair, Database, FlaskConical, Gauge, Pencil, RefreshCw, ShieldHalf, Trash2 } from "lucide-react";
import { useState } from "react";
import { type AlertCatalog, type AlertKind, type AlertSource, type AlertTest, alertsApi, type ConfigField, type Severity, severityLabel, sourceError } from "../../api/alerts";
import { ElasticLogo } from "../../components/brand/logos";
import { InfoTip } from "../../components/InfoTip";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { tr, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";
import { EdgeBadge, edgeOf, useEdges } from "./Edges";
import { PendingWrites } from "./PendingWrites";
import { ToolLimitsDialog } from "./ToolLimits";

const KEY = ["integrations", "alert-sources"] as const;
const typeName = (type: string) => (type === "siem_alert" ? "SIEM" : type === "incident" ? tr("Incident", "Incidente") : type);
const SEVERITIES: Severity[] = ["informational", "low", "medium", "high", "critical"];
const CUSTOM = "__other__";

export function SourceMark({ kind, className }: { kind: string; className?: string }) {
  if (kind === "elk") return <ElasticLogo className={className} />;
  const Icon = kind === "crowdstrike" ? ShieldHalf : kind === "artex" ? Crosshair : kind === "cloudflare" ? Cloud : Database;
  return <Icon className={cn("text-muted", className)} strokeWidth={1.75} aria-hidden="true" />;
}

const refresh = () => {
  void queryClient.invalidateQueries({ queryKey: KEY });
  void queryClient.invalidateQueries({ queryKey: ["work", "sla"] });
};

/* ---------- One configured source ---------- */

function SourceRow({ source, kind, manage, compact }: { source: AlertSource; kind: AlertKind; manage: boolean; compact?: boolean }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState<"read" | "toggle" | "remove" | null>(null);
  const [editing, setEditing] = useState(false);
  const run = async (what: "read" | "toggle" | "remove", action: () => Promise<unknown>, done: string) => {
    setBusy(what);
    try {
      await action();
      refresh();
      toast.success(done);
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(null);
    }
  };
  const edges = useEdges();
  const edge = edgeOf(source.settings);
  const edgeInfo = edges.data?.data.find((e) => e.key === edge);
  // A connector without alerts (firewalls), or an ELK kept only for searches (ADR 0011).
  const searchOnly = kind.reads_alerts && source.settings.read_alerts === false;
  const actionOnly = !kind.reads_alerts || searchOnly;
  const state = !source.enabled ? "paused" : source.last_error && !actionOnly ? "error" : source.last_poll_at || actionOnly ? "ok" : "waiting";
  const head = (
    <>
      <span className={cn("size-2 shrink-0 rounded-full", state === "ok" ? "bg-green" : state === "error" ? "bg-critical" : state === "paused" ? "bg-gray" : "bg-yellow")} aria-hidden="true" />
      <span className="font-bold">{source.team_name ?? t("scope.team_single")}</span>
      <span className="text-muted">
        {searchOnly
          ? tr("→ search only", "→ só busca")
          : actionOnly
            ? compact
              ? tr("→ actions", "→ ações")
              : tr("→ actions via gateway", "→ ações pelo gateway")
            : tr(`→ ${typeName(source.item_type)} items`, `→ itens ${typeName(source.item_type)}`)}
      </span>
      {edge && <EdgeBadge edgeKey={edge} edges={edges.data?.data} />}
      {source.sla === false && <Badge tone="yellow">{tr("team has no SLA for type", "time sem SLA para o tipo")}</Badge>}
      {!source.enabled && <Badge tone="gray">{t("status.paused")}</Badge>}
    </>
  );
  const body = (
    <>
      <p className="text-xs text-muted">
        {actionOnly && state !== "error" ? (
          `${searchOnly ? tr("Search only, no alerts", "Só busca, sem alertas") : tr("Ready for actions", "Pronta para ações")}${edgeInfo && !edgeInfo.central ? ` · ${tr(`worker in ${edgeInfo.name}`, `worker de ${edgeInfo.name}`)}` : ` · ${tr("called by platform", "chamada pela plataforma")}`}`
        ) : state === "error" ? (
          <span className="text-critical-fg">{sourceError(source.last_error)}</span>
        ) : source.last_poll_at ? (
          <>
            {source.opened} {source.opened === 1 ? tr("item opened", "item aberto") : tr("items opened", "itens abertos")} · {tr("last poll", "última leitura")}{" "}
            <RelativeTime value={source.last_poll_at} /> ({source.last_count} {source.last_count === 1 ? tr("alert", "alerta") : tr("alerts", "alertas")})
          </>
        ) : (
          tr(`First poll within ${Math.round(kind.every_seconds / 60)} min.`, `Primeira leitura em até ${Math.round(kind.every_seconds / 60)} min.`)
        )}
        {!actionOnly && ` · ${tr("min severity", "severidade mínima")} ${severityLabel(source.settings.min_severity)}`}
      </p>
      <p className="flex items-center gap-1.5 truncate font-mono text-[11px] text-subtle" title={source.base_url}>
        <span className="truncate">{source.base_url}</span>
        {source.webhook_url && (
          <InfoTip label={tr("Real-time webhook push URL", "URL do webhook em tempo real")}>
            <span className="block space-y-1">
              <span className="block">
                {tr(
                  "Point ARTEX Notifications → Webhook to:",
                  "Configure Notificações → Webhook no ARTEX para:",
                )}
              </span>
              <code className="block break-all rounded bg-surface-2 px-1.5 py-1 font-mono text-[11px] text-fg">
                POST {window.location.origin}
                {source.webhook_url}
              </code>
              <span className="block">
                {tr(
                  "Send header X-Webhook-Secret matching the saved webhook secret.",
                  "Envie o cabeçalho X-Webhook-Secret igual ao segredo salvo.",
                )}
              </span>
            </span>
          </InfoTip>
        )}
      </p>
      {manage && (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          <Switch
            checked={source.enabled}
            disabled={busy !== null}
            label={
              actionOnly
                ? source.enabled
                  ? tr("Disable connection", "Desligar a conexão")
                  : tr("Enable connection", "Ligar a conexão")
                : source.enabled
                  ? tr("Pause polling", "Pausar a leitura")
                  : tr("Resume polling", "Retomar a leitura")
            }
            onChange={(on) =>
              void run(
                "toggle",
                () => alertsApi.patch(source.id, { enabled: on }),
                on
                  ? actionOnly
                    ? tr("Connection enabled.", "Conexão ligada.")
                    : tr("Polling resumed.", "Leitura retomada.")
                  : actionOnly
                    ? tr("Connection disabled.", "Conexão desligada.")
                    : tr("Polling paused.", "Leitura pausada."),
              )
            }
          />
          {!actionOnly && (
            <Button size="sm" variant="ghost" busy={busy === "read"} disabled={!source.enabled} icon={<RefreshCw className="size-3.5" aria-hidden="true" />} onClick={() => void run("read", () => alertsApi.read(source.id), tr("Poll complete.", "Leitura feita."))}>
              {tr("Poll now", "Ler agora")}
            </Button>
          )}
          <Button size="sm" variant="ghost" icon={<Pencil className="size-3.5" aria-hidden="true" />} onClick={() => setEditing(true)}>
            {t("common.edit")}
          </Button>
          <Button size="sm" variant="danger-ghost" busy={busy === "remove"} icon={<Trash2 className="size-3.5" aria-hidden="true" />} onClick={() => void run("remove", () => alertsApi.remove(source.id), tr("Source removed. Existing items remain.", "Fonte removida. Os itens já abertos continuam."))}>
            {tr("Remove", "Remover")}
          </Button>
        </div>
      )}
      {editing && <SourceDialog kind={kind} source={source} onClose={() => setEditing(false)} />}
    </>
  );
  if (compact) {
    // Many connections (one per edge, ADR 0011): one line each, the rest opened on demand.
    return (
      <li className="rounded-lg border border-border-soft bg-surface text-[13px]">
        <details className="group">
          <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2 px-3 py-2 hover:bg-hover [&::-webkit-details-marker]:hidden">
            {head}
            <ChevronDown className="ml-auto size-3.5 text-subtle transition-transform group-open:rotate-180" aria-hidden="true" />
          </summary>
          <div className="space-y-1.5 border-t border-border-soft px-3 pt-2 pb-2.5">{body}</div>
        </details>
      </li>
    );
  }
  return (
    <li className="space-y-1.5 rounded-lg border border-border-soft bg-surface px-3 py-2.5 text-[13px]">
      <p className="flex flex-wrap items-center gap-2">{head}</p>
      {body}
    </li>
  );
}

/* ---------- The manifest's form ---------- */

function ConfigInput({ field, value, onChange, stored }: { field: ConfigField; value: string; onChange: (v: string) => void; stored: boolean }) {
  const { tr } = useI18n();
  const known = field.options.some((o) => o.value === value);
  const [custom, setCustom] = useState(Boolean(value) && !known && field.type === "url");
  if (field.type === "enum" || (field.type === "url" && field.options.length > 0)) {
    return (
      <div className="space-y-1.5">
        <Field label={field.label} hint={field.hint ?? undefined} optional={!field.required}>
          {(c) => (
            <Select
              {...c}
              value={custom ? CUSTOM : value}
              onChange={(e) => {
                if (e.target.value === CUSTOM) {
                  setCustom(true);
                  onChange("");
                } else {
                  setCustom(false);
                  onChange(e.target.value);
                }
              }}
            >
              {field.options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label} — {o.value}
                </option>
              ))}
              {field.type === "url" && <option value={CUSTOM}>{tr("Other address…", "Outro endereço…")}</option>}
            </Select>
          )}
        </Field>
        {custom && <Input mono aria-label={tr(`${field.label}: other address`, `${field.label}: outro endereço`)} value={value} onChange={(e) => onChange(e.target.value)} placeholder="https://" spellCheck={false} />}
      </div>
    );
  }
  return (
    <Field label={field.label} hint={field.type === "secret" && stored ? tr("Stored. Enter only to replace.", "Guardado. Preencha só para trocar.") : (field.hint ?? undefined)} optional={!field.required}>
      {(c) => (
        <Input
          {...c}
          type={field.type === "secret" ? "password" : "text"}
          mono={field.type !== "secret"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={field.type === "secret" && stored ? "••••••••" : (field.placeholder ?? (field.type === "url" ? "https://" : ""))}
          autoComplete="off"
          spellCheck={false}
        />
      )}
    </Field>
  );
}

function SourceDialog({ kind, source, onClose }: { kind: AlertKind; source?: AlertSource; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { me, teams } = useSession();
  const catalog = queryClient.getQueryData<AlertCatalog>(KEY);
  const demo = catalog?.demo?.[kind.kind];
  const leads = new Set(me.memberships.filter((m) => m.role === "tech_lead").map((m) => String(m.team_id)));
  const manageable = teams.filter((t) => me.admin || leads.has(String(t.id)));
  const legacy = source?.last_error === "reconfigure";
  const initial = Object.fromEntries(kind.fields.filter((f) => f.type !== "secret").map((f) => [f.key, source?.config[f.key] ?? f.default ?? ""]));
  const [readAlerts, setReadAlerts] = useState(source ? source.settings.read_alerts !== false : true);
  const actionOnly = !kind.reads_alerts || !readAlerts;
  const edges = useEdges();
  const [itemType, setItemType] = useState<"siem_alert" | "incident">(source?.item_type === "incident" || (!source && kind.item_type === "incident") ? "incident" : "siem_alert");
  // Only teams whose space handles this item type (DevSec is a developer space: no incidents).
  const eligible = new Set((actionOnly ? manageable.map((t) => t.id) : (catalog?.eligible?.[itemType] ?? manageable.map((t) => t.id))).map(String));
  const options = manageable.filter((t) => eligible.has(String(t.id)));
  const [teamId, setTeamId] = useState(String(source?.team_id ?? options[0]?.id ?? ""));
  const team = options.some((t) => String(t.id) === teamId) ? teamId : String(options[0]?.id ?? "");
  const [config, setConfig] = useState<Record<string, string>>(initial);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [severity, setSeverity] = useState<Severity>(source?.settings.min_severity ?? "low");
  const [createSla, setCreateSla] = useState(true);
  const [edge, setEdge] = useState(source && kind.edges ? (edgeOf(source.settings) ?? "") : "");
  const known = edges.data?.data.filter((e) => e.enabled) ?? [];
  // A connection saved before the edges may name a zone that is not an edge: it must be chosen again.
  const edgeInvalid = edge !== "" && edges.data != null && !known.some((e) => e.key === edge);
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tested, setTested] = useState<AlertTest | null>(null);
  const [demoKey, setDemoKey] = useState(0);

  const secretFields = kind.fields.filter((f) => f.type === "secret");
  const filledSecrets = Object.fromEntries(Object.entries(secrets).filter(([, v]) => v.trim()));
  const needsSecrets = !source || legacy;
  const missing =
    kind.fields.some((f) => f.type !== "secret" && f.required && !(config[f.key] ?? "").trim()) || (needsSecrets && secretFields.some((f) => f.required && !(secrets[f.key] ?? "").trim())) || (!source && !team) || edgeInvalid;

  const fillDemo = () => {
    if (!demo) return;
    setConfig((c) => ({ ...c, ...Object.fromEntries(kind.fields.filter((f) => f.type !== "secret" && demo[f.key]).map((f) => [f.key, demo[f.key] ?? ""])) }));
    setSecrets(Object.fromEntries(secretFields.filter((f) => demo[f.key]).map((f) => [f.key, demo[f.key] ?? ""])));
    setDemoKey((k) => k + 1);
  };

  const test = async () => {
    setBusy("test");
    setError(null);
    setTested(null);
    try {
      setTested(await alertsApi.test({ ...(source ? { source_id: source.id } : { kind: kind.kind, team_id: Number(team) }), config, secrets: filledSecrets }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    if (missing) return;
    setBusy("save");
    setError(null);
    try {
      const reads = kind.reads_alerts ? { read_alerts: readAlerts } : {};
      const common = actionOnly
        ? { config, secrets: filledSecrets, edge, ...reads }
        : { item_type: itemType, min_severity: severity, config, secrets: filledSecrets, create_sla: createSla, edge, ...reads };
      if (source) await alertsApi.patch(source.id, { ...common, version: source.version });
      else await alertsApi.create({ ...common, kind: kind.kind, team_id: Number(team) });
      refresh();
      toast.success(
        source
          ? tr("Connection updated.", "Conexão atualizada.")
          : actionOnly
            ? tr(`${kind.name} connected.`, `${kind.name} conectado.`)
            : tr(`${kind.name} connected. First poll starts within a minute.`, `${kind.name} conectada. A primeira leitura sai em até um minuto.`),
      );
      onClose();
    } catch (err) {
      setError(err);
      setBusy(null);
    }
  };

  return (
    <Dialog
      open
      size="lg"
      title={source ? tr(`Edit ${kind.name}`, `Editar ${kind.name}`) : tr(`Connect ${kind.name}`, `Conectar ${kind.name}`)}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button variant="ghost" busy={busy === "test"} disabled={missing} onClick={() => void test()} icon={<FlaskConical className="size-3.5" aria-hidden="true" />}>
            {tr("Test connection", "Testar conexão")}
          </Button>
          <span className="flex-1" />
          <Button onClick={onClose} disabled={busy === "save"}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="primary" size="md" busy={busy === "save"} disabled={missing}>
            {source ? t("common.save") : tr("Connect", "Conectar")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <p className="flex items-center gap-1 text-muted">
          {kind.reads_alerts && !readAlerts
            ? tr("Search only, via the tool gateway.", "Só busca, pelo gateway de ferramentas.")
            : actionOnly
              ? tr("Queries and approval-gated actions via the gateway.", "Consultas e ações com aprovação, pelo gateway.")
              : tr(`Polls every ${Math.round(kind.every_seconds / 60)} min.`, `Leitura a cada ${Math.round(kind.every_seconds / 60)} min.`)}
          <InfoTip label={tr("About this connection", "Sobre a conexão")}>
            {kind.summary} {tr("Credentials are encrypted in the gateway and never returned to the browser.", "A credencial fica cifrada no gateway e não volta para o navegador.")}
          </InfoTip>
        </p>
        {kind.permissions && (
          <p className="rounded-lg bg-surface-2 px-3 py-2 text-xs text-muted">
            {tr("Required permission", "Permissão necessária")}: {kind.permissions}
          </p>
        )}
        {legacy && (
          <p className="rounded-lg bg-yellow-soft px-3 py-2 text-xs text-yellow-fg">
            {tr("Legacy source: review the fields and re-enter credentials.", "Fonte antiga: confira os campos e informe a credencial de novo.")}
          </p>
        )}
        {demo && !source && (
          <button type="button" onClick={fillDemo} className="rounded-lg border border-dashed border-primary/50 bg-primary-soft/40 px-3 py-2 text-left text-xs text-primary-fg hover:border-primary">
            <span className="font-bold">{tr("Use demo environment", "Usar o ambiente de demonstração")}</span> — {tr("test address and credentials.", "endereço e credencial de teste.")}
          </button>
        )}
        <div className="grid gap-3 sm:grid-cols-2" key={demoKey}>
          {!source && (
            <Field
              label={actionOnly ? tr("Team using this connection", "Time que usa a conexão") : tr("Team receiving items", "Time que recebe os itens")}
              hint={
                actionOnly
                  ? undefined
                  : options.length
                    ? tr(`Only teams with ${typeName(itemType)} items.`, `Só times com itens ${typeName(itemType)}.`)
                    : manageable.length
                      ? tr(`None of your teams use ${typeName(itemType)} items: enable in Settings → Item types.`, `Nenhum time seu usa itens ${typeName(itemType)}: ative em Configurações → Tipos de item.`)
                      : tr("Only the team tech lead or an admin can connect a source.", "Só o tech lead do time ou um admin conecta uma fonte.")
              }
            >
              {(c) => (
                <Select {...c} value={team} onChange={(e) => setTeamId(e.target.value)}>
                  {options.map((tItem) => (
                    <option key={String(tItem.id)} value={String(tItem.id)}>
                      {tItem.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          {!actionOnly && (
            <Field label={tr("Opens item type", "Abre itens do tipo")}>
              {(c) => (
                <Select {...c} value={itemType} onChange={(e) => setItemType(e.target.value as "siem_alert" | "incident")}>
                  <option value="siem_alert">SIEM</option>
                  <option value="incident">{tr("Incident", "Incidente")}</option>
                </Select>
              )}
            </Field>
          )}
          {kind.fields.map((field) => (
            <div key={field.key} className={cn(field.type === "url" && "sm:col-span-2")}>
              <ConfigInput
                field={field}
                stored={Boolean(source?.has_credential) && !legacy}
                value={field.type === "secret" ? (secrets[field.key] ?? "") : (config[field.key] ?? "")}
                onChange={(v) => (field.type === "secret" ? setSecrets((s) => ({ ...s, [field.key]: v })) : setConfig((c) => ({ ...c, [field.key]: v })))}
              />
            </div>
          ))}
          {!actionOnly && (
            <Field label={tr("Minimum severity", "Severidade mínima")} hint={tr("Alerts below this do not open items.", "Abaixo disso o alerta não abre item.")}>
              {(c) => (
                <Select {...c} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)}>
                  {SEVERITIES.map((s) => (
                    <option key={s} value={s}>
                      {severityLabel(s)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          {kind.edges && (
            <Field
              label={tr("Zone", "Zona")}
              optional
              hint={(() => {
                const chosen = known.find((e) => e.key === edge);
                if (!edge) return tr("Platform calls the tool directly.", "A plataforma chama a ferramenta direto.");
                return chosen?.central
                  ? tr(`${chosen.name} is central: platform calls directly.`, `${chosen.name} é central: a plataforma chama direto.`)
                  : tr(`The worker in ${chosen?.name ?? edge} executes calls.`, `O worker de ${chosen?.name ?? edge} faz a chamada.`);
              })()}
              error={edgeInvalid ? tr(`"${edge}" is not a registered zone: pick one from the list.`, `“${edge}” não é uma zona cadastrada: escolha uma da lista.`) : undefined}
            >
              {(c) => (
                <Select {...c} value={edge} onChange={(e) => setEdge(e.target.value)}>
                  <option value="">{tr("No zone (platform calls directly)", "Sem zona (a plataforma chama)")}</option>
                  {edgeInvalid && (
                    <option value={edge}>
                      {edge} ({tr("unregistered", "não cadastrada")})
                    </option>
                  )}
                  {known.map((e) => (
                    <option key={e.key} value={e.key}>
                      {e.name}
                      {e.central ? ` · ${tr("central", "central")}` : e.online ? ` · ${tr("worker online", "worker online")}` : ` · ${tr("worker offline", "worker sem contato")}`}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
        </div>
        {kind.reads_alerts && (
          <label className="flex items-start gap-2 rounded-lg bg-surface-2 px-3 py-2">
            <input type="checkbox" className="mt-0.5" checked={readAlerts} onChange={(e) => setReadAlerts(e.target.checked)} />
            <span>
              <span className="font-bold">{tr("Poll alerts from this connection", "Ler alertas desta conexão")}</span>
              <span className="block text-xs text-muted">{tr("When off, used for searches only and opens no items.", "Desligado, serve só para buscas e não abre itens.")}</span>
            </span>
          </label>
        )}
        {!actionOnly && source?.sla !== true && (
          <label className="flex items-start gap-2 rounded-lg bg-surface-2 px-3 py-2">
            <input type="checkbox" className="mt-0.5" checked={createSla} onChange={(e) => setCreateSla(e.target.checked)} />
            <span>
              <span className="font-bold">{tr('Create "SOC SLA (default)" policy if team has none', 'Criar a política “SLA SOC (padrão)” se o time não tiver SLA para o tipo')}</span>
              <span className="block text-xs text-muted">{tr("24×7 · 1st response 15 min to 24 h · resolution 4 h to 7 days.", "24×7 · 1ª resposta de 15 min a 24 h · resolução de 4 h a 7 dias.")}</span>
            </span>
          </label>
        )}
        {tested && (
          <div className={cn("rounded-lg border px-3 py-2 text-xs", tested.ok ? "border-green/40 bg-green-soft/40" : "border-critical/40 bg-critical-soft/40")} aria-live="polite">
            {tested.ok && tested.action ? (
              <>
                <p className="flex items-center gap-1.5 font-bold text-green-fg">
                  <CheckCircle2 className="size-3.5" aria-hidden="true" /> {tr("Connection OK", "Conexão ok")} · {tested.action}
                </p>
                {tested.preview && <p className="mt-1 break-all font-mono text-[11px] text-muted">{tested.preview}</p>}
              </>
            ) : tested.ok ? (
              <>
                <p className="flex items-center gap-1.5 font-bold text-green-fg">
                  <CheckCircle2 className="size-3.5" aria-hidden="true" /> {tr("Connection OK", "Conexão ok")} · {tested.count}
                  {tested.more ? "+" : ""} {tested.count === 1 ? tr("alert", "alerta") : tr("alerts", "alertas")} {tr("in the last day (nothing saved)", "no último dia (nada foi salvo)")}
                </p>
                {tested.sample.length > 0 && (
                  <ul className="mt-1 space-y-0.5 text-muted">
                    {tested.sample.map((a) => (
                      <li key={`${a.title}-${a.detected_at}`} className="truncate">
                        {a.severity} · {a.status ? `${a.status} · ` : ""}
                        {a.title}
                      </li>
                    ))}
                  </ul>
                )}
              </>
            ) : (
              <p className="font-bold text-critical-fg">{sourceError(tested.error)}</p>
            )}
          </div>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Cards ---------- */

const ROWS = 8;
const ACTION_CHIPS = 6;

function KindCard({ kind, sources, canConnect, manageable, demo }: { kind: AlertKind; sources: AlertSource[]; canConnect: boolean; manageable: (s: AlertSource) => boolean; demo: boolean }) {
  const { t, tr } = useI18n();
  const [connecting, setConnecting] = useState(false);
  const [limits, setLimits] = useState(false);
  const [showAllActions, setShowAllActions] = useState(false);
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(ROWS);
  const term = q.trim().toLowerCase();
  const visibleActions = showAllActions || kind.actions.length <= ACTION_CHIPS ? kind.actions : kind.actions.slice(0, ACTION_CHIPS);
  const hiddenActions = kind.actions.length - visibleActions.length;
  // By team, then by zone: the connections of one team stay together.
  const ordered = [...sources]
    .filter((s) => !term || `${s.team_name ?? ""} ${edgeOf(s.settings) ?? ""} ${s.name ?? ""}`.toLowerCase().includes(term))
    .sort((a, b) => (a.team_name ?? "").localeCompare(b.team_name ?? "") || (edgeOf(a.settings) ?? "").localeCompare(edgeOf(b.settings) ?? ""));
  const visible = ordered.slice(0, shown);
  return (
    <article aria-label={kind.name} className="flex flex-col gap-2.5 rounded-xl border border-border-soft bg-surface-2/50 p-3.5">
      <header className="flex items-center gap-2.5">
        <span className="grid size-9 shrink-0 place-items-center rounded-lg border border-border-soft bg-surface">
          <SourceMark kind={kind.kind} className="size-5" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-1.5">
            <span className="font-bold">{kind.name}</span>
            <Badge tone="outline">{kind.category}</Badge>
            <InfoTip label={tr(`About ${kind.name}`, `Sobre ${kind.name}`)}>{kind.summary}</InfoTip>
          </span>
        </span>
      </header>
      {kind.available && kind.actions.length > 0 && (
        <ul aria-label={tr("Connector actions", "Ações do conector")} className="flex flex-wrap items-center gap-1">
          {visibleActions.map((a) => (
            <li key={a.id} title={a.description ?? undefined} className={cn("rounded-md border px-1.5 py-0.5 text-[11px]", a.write ? "border-yellow/50 bg-yellow-soft text-yellow-fg" : "border-border-soft text-muted")}>
              {a.label}
              {a.write && ` · ${tr("requires approval", "com aprovação")}`}
            </li>
          ))}
          {kind.actions.length > ACTION_CHIPS && (
            <li>
              <button
                type="button"
                onClick={() => setShowAllActions((v) => !v)}
                className="rounded-md border border-border-soft bg-surface px-1.5 py-0.5 text-[11px] font-medium text-primary-fg hover:bg-hover"
              >
                {showAllActions ? tr("Show fewer", "Mostrar menos") : tr(`+${hiddenActions} more`, `+${hiddenActions} ações`)}
              </button>
            </li>
          )}
        </ul>
      )}
      {!kind.available ? (
        <p className="rounded-lg bg-surface px-3 py-2 text-xs text-muted">
          <Badge tone="gray">{tr("not configured", "sem configuração")}</Badge> <span className="ml-1">{tr("Planned integration, API not available yet.", "Integração prevista, ainda sem API.")}</span>
        </p>
      ) : (
        <>
          {sources.length > ROWS && (
            <Input aria-label={tr(`Search ${kind.name} connections`, `Buscar conexões de ${kind.name}`)} value={q} onChange={(e) => { setQ(e.target.value); setShown(ROWS); }} placeholder={tr(`Search ${sources.length} connections…`, `Buscar entre ${sources.length} conexões…`)} className="h-8" />
          )}
          {sources.length > 0 ? (
            <ul className="space-y-2">
              {visible.map((s) => (
                <SourceRow key={s.id} source={s} kind={kind} manage={manageable(s)} compact={sources.length > 3} />
              ))}
              {ordered.length > visible.length && (
                <li>
                  <Button size="sm" variant="ghost" onClick={() => setShown(shown + ROWS)}>
                    {t("common.show_more", { count: ordered.length - visible.length })}
                  </Button>
                </li>
              )}
              {!ordered.length && <li className="text-xs text-subtle">{tr("No connection with that name.", "Nenhuma conexão com esse nome.")}</li>}
            </ul>
          ) : (
            <p className="text-xs text-subtle">{tr("No team connected.", "Nenhum time conectado.")}</p>
          )}
          <div className="flex flex-wrap gap-1.5">
            {canConnect && (
              <Button size="sm" variant={sources.length ? "ghost" : "solid"} onClick={() => setConnecting(true)}>
                {sources.length ? tr("Connect another team", "Conectar outro time") : tr("Connect", "Conectar")}
              </Button>
            )}
            {kind.has_limits && (
              <Button size="sm" variant="ghost" icon={<Gauge className="size-4" aria-hidden="true" />} onClick={() => setLimits(true)}>
                {tr("Limits & queue", "Limites e fila")}
              </Button>
            )}
          </div>
          {connecting && <SourceDialog kind={kind} onClose={() => setConnecting(false)} />}
          {limits && <ToolLimitsDialog kind={kind.kind} sources={sources} demo={demo} onClose={() => setLimits(false)} />}
        </>
      )}
    </article>
  );
}

export function AlertSourcesSection() {
  const { tr } = useI18n();
  const { me } = useSession();
  const catalog = useQuery({ queryKey: KEY, queryFn: ({ signal }) => alertsApi.catalog(signal), refetchInterval: 30_000 });
  const leads = new Set(me.memberships.filter((m) => m.role === "tech_lead").map((m) => String(m.team_id)));
  const canConnect = me.admin || leads.size > 0;
  if (!catalog.data) return catalog.error ? <InlineError error={catalog.error} /> : <LoadingRows rows={3} />;
  return (
    <div className="space-y-3 text-[13px]">
      <p className="flex items-center gap-1 text-muted">
        {tr("Each alert opens a team item with SLA.", "Cada alerta vira um item do time, com SLA.")}
        <InfoTip label={tr("How alerts become items", "Como os alertas viram itens")}>
          {tr(
            "Closing the alert in the source tool closes the item. Firewalls do not poll alerts: queries and approval-gated blocks run through the gateway.",
            "Fechar o alerta na ferramenta fecha o item. Firewalls não leem alertas: consultas e bloqueios (com aprovação) passam pelo gateway.",
          )}
        </InfoTip>
      </p>
      <PendingWrites />
      <div className="grid gap-3 lg:grid-cols-3">
        {catalog.data.kinds.map((kind) => (
          <KindCard key={kind.kind} kind={kind} sources={catalog.data.sources.filter((s) => s.kind === kind.kind)} canConnect={canConnect} manageable={(s) => me.admin || leads.has(String(s.team_id))} demo={catalog.data.demo != null} />
        ))}
      </div>
    </div>
  );
}
