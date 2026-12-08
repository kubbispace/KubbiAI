// Integrations → cluster zones & workers (ADR 0011). Every connection belongs to one zone; the
// platform calls a central zone's tools directly and every other zone's through the worker running
// inside it, which only opens outbound connections. Admins register zones here; each card shows
// whether its worker checked in recently and what is connected there.
// "Search across zones" runs one Elasticsearch search across several zones at once — each on its
// own ELK, queue, and worker — and reports how each zone answered.
import { useQuery } from "@tanstack/react-query";
import { Copy, KeyRound, Pencil, Plus, Search, Server } from "lucide-react";
import { useState } from "react";
import { sourceError } from "../../api/alerts";
import { type Edge, type EdgeSearch, type EdgeSearchDetail, edgesApi } from "../../api/edges";
import { InfoTip } from "../../components/InfoTip";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { getLocale, tr, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";

export const EDGES_KEY = ["integrations", "edges"] as const;
const KIND_LABEL: Record<string, string> = { elk: "ELK", crowdstrike: "Falcon", panos: "PAN-OS", fortigate: "FortiGate" };
const KEY_PATTERN = /^[a-z0-9][a-z0-9_-]{0,39}$/;

export function useEdges() {
  return useQuery({ queryKey: EDGES_KEY, queryFn: ({ signal }) => edgesApi.list(signal), refetchInterval: 15_000 });
}

/** The zone of a connection: `edge`, or `zone` from earlier configurations. */
export function edgeOf(settings: { edge?: string; zone?: string }): string | null {
  return settings.edge || settings.zone || null;
}

/** A connection's zone as a badge: its name, and whether the platform or a worker calls it. */
export function EdgeBadge({ edgeKey, edges }: { edgeKey: string; edges: Edge[] | undefined }) {
  const { tr } = useI18n();
  const edge = edges?.find((e) => e.key === edgeKey);
  if (!edge)
    return (
      <Badge tone="yellow" title={tr("This zone is not registered: edit the connection and pick a zone.", "Esta zona não está cadastrada: edite a conexão e escolha uma zona.")}>
        {edgeKey} · {tr("unregistered", "sem cadastro")}
      </Badge>
    );
  return (
    <Badge
      tone={edge.central ? "blue" : "violet"}
      title={edge.central ? tr("Central zone: the platform calls the tool directly.", "Zona central: a plataforma chama a ferramenta direto.") : tr("This zone's worker executes calls.", "O worker desta zona executa as chamadas.")}
    >
      {edge.name}
      {!edge.central && ` · ${tr("worker", "worker")}`}
    </Badge>
  );
}

const refresh = () => {
  void queryClient.invalidateQueries({ queryKey: EDGES_KEY });
  void queryClient.invalidateQueries({ queryKey: ["integrations", "alert-sources"] });
};

/* ---------- One zone ---------- */

function EdgeCard({ edge, manage, onEdit, onToken }: { edge: Edge; manage: boolean; onEdit: () => void; onToken: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const kinds = Object.entries(edge.connections).filter(([, n]) => n > 0);
  const last = edge.executors[0];
  const onlineWorkers = edge.executors.filter((x) => x.online).length;
  const toggle = async (on: boolean) => {
    setBusy(true);
    try {
      await edgesApi.patch(edge.key, { enabled: on });
      refresh();
      toast.success(on ? tr(`${edge.name} enabled.`, `${edge.name} habilitada.`) : tr(`${edge.name} disabled.`, `${edge.name} desabilitada.`));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  const state = !edge.enabled ? "off" : edge.online ? "on" : "down";
  return (
    <li className={cn("flex flex-col gap-1.5 rounded-lg border border-border-soft bg-surface px-3 py-2.5 text-[13px]", !edge.enabled && "opacity-70")}>
      <p className="flex flex-wrap items-center gap-2">
        <span className={cn("size-2 shrink-0 rounded-full", state === "on" ? "bg-green" : state === "down" ? "bg-critical" : "bg-gray")} aria-hidden="true" />
        <span className="font-bold">{edge.name}</span>
        <span className="font-mono text-[11px] text-subtle">{edge.key}</span>
        <span className="flex-1" />
        {edge.central ? <Badge tone="blue">{tr("central", "central")}</Badge> : <Badge tone="violet">worker</Badge>}
        {!edge.enabled && <Badge tone="gray">{tr("disabled", "desabilitada")}</Badge>}
      </p>
      <p className="text-xs text-muted">
        {edge.central ? (
          (edge.description ?? tr("The platform calls tools in this zone directly.", "A plataforma chama as ferramentas desta zona direto."))
        ) : last ? (
          <>
            {last.online ? tr("Worker online", "Worker online") : tr("Worker offline", "Worker sem contato")} · {last.name} · <RelativeTime value={last.last_seen ?? ""} />
            {onlineWorkers > 1 && ` · ${onlineWorkers} workers`}
          </>
        ) : (
          tr("No worker connected: generate a token and start the worker.", "Sem worker: gere o token e inicie o worker.")
        )}
      </p>
      {!edge.central && (
        <p className={cn("flex items-center gap-1.5 text-xs", edge.token ? "text-muted" : "text-yellow-fg")}>
          <KeyRound className="size-3.5 shrink-0" aria-hidden="true" />
          {edge.token ? (
            <span>
              {tr("Worker token created", "Token do worker criado")} <RelativeTime value={edge.token.created_at} />
            </span>
          ) : (
            <span>{tr("No token: no worker can join this zone.", "Sem token: nenhum worker entra nesta zona.")}</span>
          )}
        </p>
      )}
      <p className="text-xs">
        {kinds.length ? (
          <span className="flex flex-wrap gap-1">
            {kinds.map(([kind, n]) => (
              <span key={kind} className="rounded-md border border-border-soft px-1.5 py-0.5 text-[11px] text-muted">
                {KIND_LABEL[kind] ?? kind} {n}
              </span>
            ))}
          </span>
        ) : (
          <span className="text-subtle">{tr("No connections in this zone.", "Nenhuma conexão nesta zona.")}</span>
        )}
      </p>
      {manage && (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          <Switch checked={edge.enabled} disabled={busy} label={edge.enabled ? tr(`Disable ${edge.name}`, `Desabilitar ${edge.name}`) : tr(`Enable ${edge.name}`, `Habilitar ${edge.name}`)} onChange={(on) => void toggle(on)} />
          <Button size="sm" variant="ghost" icon={<Pencil className="size-3.5" aria-hidden="true" />} onClick={onEdit}>
            {t("common.edit")}
          </Button>
          {!edge.central && (
            <Button size="sm" variant="ghost" icon={<KeyRound className="size-3.5" aria-hidden="true" />} onClick={onToken}>
              {edge.token ? tr("Rotate token", "Trocar token") : tr("Generate token", "Gerar token")}
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

/* ---------- Add or edit (admin) ---------- */

function EdgeDialog({ edge, onClose }: { edge?: Edge; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [key, setKey] = useState(edge?.key ?? "");
  const [name, setName] = useState(edge?.name ?? "");
  const [description, setDescription] = useState(edge?.description ?? "");
  const [central, setCentral] = useState(edge?.central ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const keyInvalid = !edge && key.trim() !== "" && !KEY_PATTERN.test(key.trim());
  const missing = !name.trim() || (!edge && (!key.trim() || keyInvalid));
  const save = async () => {
    if (missing) return;
    setBusy(true);
    setError(null);
    try {
      if (edge) await edgesApi.patch(edge.key, { name: name.trim(), central, description: description.trim() });
      else await edgesApi.create({ key: key.trim(), name: name.trim(), central, description: description.trim() || undefined });
      refresh();
      toast.success(edge ? tr("Zone updated.", "Zona atualizada.") : tr(`${name.trim()} added.`, `${name.trim()} cadastrada.`));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={edge ? tr(`Edit ${edge.name}`, `Editar ${edge.name}`) : tr("Add zone", "Adicionar zona")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <span className="flex-1" />
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="primary" size="md" busy={busy} disabled={missing}>
            {edge ? t("common.save") : t("common.add")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field
            label={tr("Zone key", "Chave")}
            hint={edge ? tr("The key cannot be changed after creation.", "A chave não muda depois de criada.") : tr("Used by the worker (--zone) and connections.", "Usada pelo worker (--zone) e nas conexões.")}
            error={keyInvalid ? tr("Use lowercase letters, numbers, - or _.", "Use letras minúsculas, números, - ou _.") : undefined}
          >
            {(c) => <Input {...c} value={key} disabled={Boolean(edge)} onChange={(e) => setKey(e.target.value.toLowerCase())} placeholder="zone-1" mono />}
          </Field>
          <Field label={tr("Name", "Nome")}>{(c) => <Input {...c} value={name} onChange={(e) => setName(e.target.value)} placeholder="Zone 1" />}</Field>
          <div className="sm:col-span-2">
            <Field label={tr("Description", "Descrição")} optional>
              {(c) => <Input {...c} value={description} onChange={(e) => setDescription(e.target.value)} placeholder={tr("Cluster, region, notes", "Cluster, região, observações")} />}
            </Field>
          </div>
        </div>
        <label className="flex items-start gap-2 rounded-lg bg-surface-2 px-3 py-2">
          <input type="checkbox" className="mt-0.5" checked={central} onChange={(e) => setCentral(e.target.checked)} />
          <span>
            <span className="font-bold">{tr("Platform runs in this zone", "A plataforma roda nesta zona")}</span>
            <span className="block text-xs text-muted">{tr("Central zone: no remote worker required.", "Zona central: sem worker remoto.")}</span>
          </span>
        </label>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- The worker token (admin) ---------- */

function TokenDialog({ edge, onClose }: { edge: Edge; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [token, setToken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await edgesApi.newToken(edge.key);
      setToken(made.token);
      refresh();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const copy = (text: string) =>
    void navigator.clipboard?.writeText(text).then(
      () => toast.success(tr("Copied.", "Copiado.")),
      () => toast.error(tr("Could not copy: select and copy manually.", "Não foi possível copiar: selecione e copie.")),
    );
  const command = `kubbiai tool-executor --zone ${edge.key} --platform ${window.location.origin} --token-file /run/executor/token`;
  return (
    <Dialog
      open
      title={tr(`Worker token · ${edge.name}`, `Token do worker · ${edge.name}`)}
      onClose={onClose}
      onSubmit={token ? onClose : () => void make()}
      footer={
        <>
          <span className="flex-1" />
          {token ? (
            <Button type="submit" variant="primary" size="md">
              {tr("Done", "Pronto")}
            </Button>
          ) : (
            <>
              <Button onClick={onClose} disabled={busy}>
                {t("common.cancel")}
              </Button>
              <Button type="submit" variant="primary" size="md" busy={busy}>
                {edge.token ? tr("Rotate token", "Trocar token") : tr("Generate token", "Gerar token")}
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        {token ? (
          <>
            <p className="rounded-lg bg-yellow-soft px-3 py-2 text-xs text-yellow-fg">{tr("Copy now: this token is shown only once.", "Copie agora: o token não aparece de novo.")}</p>
            <div className="flex items-center gap-2 rounded-lg border border-border-soft bg-surface-2 px-3 py-2">
              <code className="min-w-0 flex-1 break-all font-mono text-xs">{token}</code>
              <Button size="sm" variant="ghost" icon={<Copy className="size-3.5" aria-hidden="true" />} onClick={() => copy(token)}>
                {t("common.copy")}
              </Button>
            </div>
            <p className="flex items-center gap-1 text-muted">
              {tr("Store the token in the worker secret and run:", "Guarde o token no segredo do worker e rode:")}
              <InfoTip label={tr("About the worker secret", "Sobre o segredo do worker")}>
                {tr(
                  "For example, a Kubernetes Secret mounted as a file. The worker reloads the file automatically when updated.",
                  "Por exemplo, um Secret do Kubernetes montado como arquivo. O worker relê o arquivo quando ele muda, sem reiniciar.",
                )}
              </InfoTip>
            </p>
            <div className="flex items-start gap-2 rounded-lg border border-border-soft bg-surface-2 px-3 py-2">
              <code className="min-w-0 flex-1 break-all font-mono text-[11px]">{command}</code>
              <Button size="sm" variant="ghost" icon={<Copy className="size-3.5" aria-hidden="true" />} onClick={() => copy(command)}>
                {t("common.copy")}
              </Button>
            </div>
          </>
        ) : (
          <>
            <p className="text-muted">
              {tr(`Worker token for ${edge.name}.`, `Token do worker de ${edge.name}.`)}{" "}
              <InfoTip label={tr("About tokens", "Sobre o token")}>
                {tr("Each zone has its own token: workers only pull calls and credentials scoped to this zone.", "Cada zona tem o próprio token: o worker só pega as chamadas e credenciais desta zona.")}
              </InfoTip>
            </p>
            {edge.token && (
              <p className="rounded-lg bg-yellow-soft px-3 py-2 text-xs text-yellow-fg">
                {tr("The current token stops working immediately until the worker receives the new one.", "O token atual para de valer na hora, até o worker receber o novo.")}
              </p>
            )}
          </>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- One search across several zones ---------- */

function edgeError(detail: EdgeSearchDetail): string {
  const code = detail.error ?? "";
  if (code === "no_connection") return tr("no ELK connection in this zone", "sem ELK seu nesta zona");
  if (code === "executor_offline" || code === "tool_error:executor_offline") return tr("worker offline", "worker sem contato");
  if (code.startsWith("tool_busy"))
    return detail.retry_after
      ? tr(`queue full, retry in ${detail.retry_after} s`, `fila cheia, tente em ${detail.retry_after} s`)
      : tr("queue full", "fila cheia");
  return sourceError(code.replace(/^tool_error:/, "")).replace(/\.$/, "");
}

function when(value: unknown): string {
  const at = typeof value === "string" ? new Date(value) : null;
  return at && !Number.isNaN(at.getTime()) ? at.toLocaleString(getLocale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
}

function text(source: Record<string, unknown>, key: string): string {
  const value = source[key];
  return value == null ? "" : String(value);
}

export function EdgeSearchDialog({ edges, onClose }: { edges: Edge[]; onClose: () => void }) {
  const { locale, t, tr } = useI18n();
  const windows = [
    { value: 15, label: tr("Last 15 min", "Últimos 15 min") },
    { value: 60, label: tr("Last hour", "Última hora") },
    { value: 1440, label: tr("Last 24 h", "Últimas 24 h") },
  ];
  const withElk = edges.filter((e) => e.enabled && (e.connections.elk ?? 0) > 0);
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(withElk.map((e) => e.key)));
  const [index, setIndex] = useState("logs-*");
  const [minutes, setMinutes] = useState(15);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [answer, setAnswer] = useState<EdgeSearch | null>(null);
  const name = (key: string) => edges.find((e) => e.key === key)?.name ?? key;
  const flip = (key: string) =>
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const search = async () => {
    if (!chosen.size || !index.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const start = new Date(Date.now() - minutes * 60_000).toISOString();
      setAnswer(await edgesApi.search([...chosen], { index: index.trim(), start, size: 50 }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const hits = answer?.result["hits.hits"] ?? [];
  const total = answer?.result["hits.total"];
  return (
    <Dialog
      open
      size="lg"
      title={tr("Search across zones", "Buscar nas zonas")}
      onClose={onClose}
      onSubmit={() => void search()}
      footer={
        <>
          <span className="flex-1" />
          <Button onClick={onClose}>{t("common.close")}</Button>
          <Button type="submit" variant="primary" size="md" busy={busy} disabled={!chosen.size || !index.trim()} icon={<Search className="size-3.5" aria-hidden="true" />}>
            {tr("Search", "Buscar")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <p className="flex items-center gap-1 text-muted">
          {tr("Run the same ELK query in parallel across zones.", "A mesma busca no ELK de cada zona, ao mesmo tempo.")}
          <InfoTip label={tr("How search works", "Como a busca funciona")}>
            {tr("Each zone uses its own queue and worker. Busy or offline zones are skipped without blocking others.", "Cada zona usa a própria fila e worker. Uma zona ocupada ou sem worker é pulada sem segurar as outras.")}
          </InfoTip>
        </p>
        <fieldset className="flex flex-wrap gap-1.5 border-0 p-0">
          <legend className="mb-1 text-xs font-bold text-muted">{tr("Zones", "Zonas")}</legend>
          {withElk.length === 0 && <span className="text-xs text-subtle">{tr("No zone has an ELK connection for your team.", "Nenhuma zona tem uma conexão ELK sua.")}</span>}
          {withElk.map((e) => (
            <button key={e.key} type="button" aria-pressed={chosen.has(e.key)} onClick={() => flip(e.key)} className={cn("inline-flex items-center gap-1.5 rounded-pill border px-2.5 py-1 text-xs font-semibold", chosen.has(e.key) ? "border-primary bg-primary-soft text-primary-fg" : "border-border-soft text-muted hover:bg-hover")}>
              <span className={cn("size-1.5 rounded-full", e.online ? "bg-green" : "bg-critical")} aria-hidden="true" />
              {e.name}
            </button>
          ))}
        </fieldset>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tr("Index", "Índice")} hint={tr("Index pattern, e.g. logs-* or winlogbeat-*.", "Padrão de índice, por exemplo logs-* ou winlogbeat-*.")}>
            {(c) => <Input {...c} value={index} onChange={(e) => setIndex(e.target.value)} mono />}
          </Field>
          <Field label={tr("Window", "Janela")}>
            {(c) => (
              <Select {...c} value={String(minutes)} onChange={(e) => setMinutes(Number(e.target.value))}>
                {windows.map((w) => (
                  <option key={w.value} value={String(w.value)}>
                    {w.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <InlineError error={error} />
        {answer && (
          <div className="space-y-2" aria-live="polite">
            <ul aria-label={tr("Response per zone", "Resposta de cada zona")} className="flex flex-wrap gap-1.5">
              {Object.entries(answer._clusters.details).map(([key, d]) => {
                const ok = d.status === "successful" || d.status === "partial";
                return (
                  <li key={key} className={cn("rounded-md border px-2 py-1 text-xs", ok ? "border-green/40 bg-green-soft/40" : d.status === "skipped" ? "border-yellow/50 bg-yellow-soft" : "border-critical/40 bg-critical-soft/40")}>
                    <span className="font-bold">{name(key)}</span>{" "}
                    {ok ? (
                      <span className="text-muted">
                        {d.hits} {d.hits === 1 ? tr("event", "evento") : tr("events", "eventos")} · {d.cached ? tr("cached", "do cache") : `${d.took ?? 0} ms`}
                        {d.status === "partial" && ` · ${tr("partial", "parcial")}`}
                      </span>
                    ) : (
                      <span className={d.status === "skipped" ? "text-yellow-fg" : "text-critical-fg"}>
                        {d.status === "skipped" ? tr("skipped", "pulado") : tr("failed", "falhou")}: {edgeError(d)}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
            <p className="text-xs text-muted">
              {tr(
                `${answer._clusters.successful + answer._clusters.partial} of ${answer._clusters.total} zones responded`,
                `${answer._clusters.successful + answer._clusters.partial} de ${answer._clusters.total} zonas responderam`,
              )}
              {total ? ` · ${total.value.toLocaleString(locale)}${total.relation === "gte" ? "+" : ""} ${tr("events in window", "eventos na janela")}` : ""} ·{" "}
              {tr(`showing ${hits.length} most recent`, `mostrando os ${hits.length} mais recentes`)}
            </p>
            {hits.length > 0 && (
              <div className="max-h-[340px] overflow-auto rounded-lg border border-border-soft">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-surface-2 text-muted">
                    <tr>
                      <th className="px-2 py-1.5 font-semibold">{tr("When", "Quando")}</th>
                      <th className="px-2 py-1.5 font-semibold">{tr("Zone", "Zona")}</th>
                      <th className="px-2 py-1.5 font-semibold">Host</th>
                      <th className="px-2 py-1.5 font-semibold">{tr("Action", "Ação")}</th>
                      <th className="px-2 py-1.5 font-semibold">{tr("Source IP", "IP de origem")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {hits.map((h) => (
                      <tr key={`${h._edge}-${h._id}`} className="border-t border-border-soft/70">
                        <td className="whitespace-nowrap px-2 py-1 font-mono text-[11px]">{when(h._source["@timestamp"])}</td>
                        <td className="px-2 py-1">
                          <Badge tone="violet">{name(h._edge)}</Badge>
                        </td>
                        <td className="px-2 py-1 font-mono text-[11px]">{text(h._source, "host.name")}</td>
                        <td className="px-2 py-1">{text(h._source, "event.action")}</td>
                        <td className="px-2 py-1 font-mono text-[11px]">{text(h._source, "source.ip")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </Dialog>
  );
}

/* ---------- The section ---------- */

export function EdgesSection() {
  const { tr } = useI18n();
  const edges = useEdges();
  const [editing, setEditing] = useState<Edge | "new" | null>(null);
  const [tokenFor, setTokenFor] = useState<Edge | null>(null);
  const [searching, setSearching] = useState(false);
  if (!edges.data) return edges.error ? <InlineError error={edges.error} /> : <LoadingRows rows={2} />;
  const list = edges.data.data;
  const canSearch = list.some((e) => e.enabled && (e.connections.elk ?? 0) > 0);
  return (
    <div className="space-y-3 text-[13px]">
      <p className="flex items-center gap-1 text-muted">
        {tr("Cluster zones & workers route each tool connection.", "Zonas e workers do cluster roteiam cada conexão de ferramenta.")}
        <InfoTip label={tr("How cluster zones work", "Como funcionam as zonas e workers")}>
          {tr(
            "In a central zone the platform calls tools directly; in remote zones an outbound-only worker (kubbiai tool-executor) executes tool calls.",
            "Na zona central a plataforma chama direto; nas demais, o worker interno (kubbiai tool-executor) abre apenas conexões de saída.",
          )}
        </InfoTip>
      </p>
      <ul aria-label={tr("Cluster zones & workers", "Zonas e workers do cluster")} className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {list.map((edge) => (
          <EdgeCard key={edge.key} edge={edge} manage={edges.data.can_manage} onEdit={() => setEditing(edge)} onToken={() => setTokenFor(edge)} />
        ))}
      </ul>
      <div className="flex flex-wrap gap-1.5">
        {canSearch && (
          <Button size="sm" variant="solid" icon={<Search className="size-4" aria-hidden="true" />} onClick={() => setSearching(true)}>
            {tr("Search across zones", "Buscar nas zonas")}
          </Button>
        )}
        {edges.data.can_manage && (
          <Button size="sm" variant="ghost" icon={<Plus className="size-4" aria-hidden="true" />} onClick={() => setEditing("new")}>
            {tr("Add zone", "Adicionar zona")}
          </Button>
        )}
        {!edges.data.can_manage && (
          <span className="inline-flex items-center gap-1.5 text-xs text-subtle">
            <Server className="size-3.5" aria-hidden="true" /> {tr("Only admins can register zones.", "Só um admin cadastra zonas.")}
          </span>
        )}
      </div>
      {editing && <EdgeDialog edge={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
      {searching && <EdgeSearchDialog edges={list} onClose={() => setSearching(false)} />}
      {tokenFor && <TokenDialog edge={tokenFor} onClose={() => setTokenFor(null)} />}
    </div>
  );
}
