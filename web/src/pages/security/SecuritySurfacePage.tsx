// Native Security Surface & Dual-Graph Engine page:
// Asset Graph + Passive Enrichment, Evidence-Backed Findings & HITL Retests,
// Exploration / Investigation Graph + Operator Side-Questions, and Target Scope Guardrails.
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Crosshair,
  FileCheck2,
  GitBranch,
  Globe,
  HelpCircle,
  Lock,
  Plus,
  Radar,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  type AssetType,
  type FindingSeverity,
  type InvestigationKind,
  type NodeKind,
  type ScopeCheckResult,
  type ScopeEffect,
  type ScopeKind,
  type SecurityFinding,
  type SecurityInvestigation,
  securityApi,
} from "../../api/security";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { Markdown } from "../../components/Markdown";
import { PageHeader } from "../../components/PageHeader";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge, type BadgeTone } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Textarea } from "../../components/ui/field";
import { Tabs, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";
import { useTitle } from "../../lib/useTitle";

const KEY = ["security"] as const;
const refresh = () => void queryClient.invalidateQueries({ queryKey: KEY });

const ASSET_TYPES: AssetType[] = ["root_domain", "subdomain", "host", "ip", "port", "url", "service", "repo"];
const NODE_KINDS: NodeKind[] = ["goal", "hypothesis", "check", "fact", "finding", "counterevidence", "side_question", "mitigation"];

function severityTone(sev: string): BadgeTone {
  if (sev === "critical") return "critical";
  if (sev === "high") return "yellow";
  if (sev === "medium") return "blue";
  if (sev === "low") return "gray";
  return "outline";
}

function statusTone(status: string): BadgeTone {
  if (status === "verified_fixed" || status === "done" || status === "confirmed") return "green";
  if (status === "waiting_operator" || status === "pending_approval" || status === "still_exposed") return "yellow";
  if (status === "rejected" || status === "refuted" || status === "blocked") return "critical";
  if (status === "in_progress" || status === "running") return "blue";
  return "gray";
}

function nodeTone(kind: NodeKind): BadgeTone {
  switch (kind) {
    case "goal":
      return "blue";
    case "hypothesis":
      return "violet";
    case "fact":
      return "green";
    case "finding":
      return "critical";
    case "counterevidence":
      return "outline";
    case "side_question":
      return "yellow";
    case "mitigation":
      return "green";
    default:
      return "gray";
  }
}

/* ---------- Dialogs ---------- */

function AddAssetDialog({ onClose }: { onClose: () => void }) {
  const { t, tr } = useI18n();
  const { myTeams, teams } = useSession();
  const toast = useToast();
  const teamOptions = myTeams.length ? myTeams : teams;
  const [teamId, setTeamId] = useState(String(teamOptions[0]?.id ?? ""));
  const [type, setType] = useState<AssetType>("subdomain");
  const [value, setValue] = useState("");
  const [edge, setEdge] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const save = async () => {
    if (!teamId || !value.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await securityApi.createAsset({
        team_id: Number(teamId),
        type,
        value: value.trim(),
        edge: edge.trim() || undefined,
      });
      refresh();
      toast.success(tr("Asset added to Asset Graph.", "Ativo adicionado ao Asset Graph."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={tr("Add Asset to Graph", "Adicionar ativo ao grafo")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!teamId || !value.trim()}>
            {tr("Add asset", "Adicionar ativo")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr("Team", "Time")}>
          {(c) => (
            <Select {...c} value={teamId} onChange={(e) => setTeamId(e.target.value)}>
              {teamOptions.map((tm) => (
                <option key={String(tm.id)} value={String(tm.id)}>
                  {tm.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tr("Asset type", "Tipo de ativo")}>
            {(c) => (
              <Select {...c} value={type} onChange={(e) => setType(e.target.value as AssetType)}>
                {ASSET_TYPES.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={tr("Zone / Edge", "Zona / Edge")} optional>
            {(c) => <Input {...c} mono value={edge} onChange={(e) => setEdge(e.target.value)} placeholder="zone-3" />}
          </Field>
        </div>
        <Field label={tr("Value (host, IP, URL, repo)", "Valor (host, IP, URL, repo)")}>
          {(c) => <Input {...c} mono value={value} onChange={(e) => setValue(e.target.value)} placeholder="api.kubbiai.example" />}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function AddInvestigationDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (id: number) => void }) {
  const { t, tr } = useI18n();
  const { myTeams, teams } = useSession();
  const toast = useToast();
  const teamOptions = myTeams.length ? myTeams : teams;
  const [teamId, setTeamId] = useState(String(teamOptions[0]?.id ?? ""));
  const [kind, setKind] = useState<InvestigationKind>("soc_incident");
  const [title, setTitle] = useState("");
  const [goal, setGoal] = useState("");
  const [workKey, setWorkKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const save = async () => {
    if (!teamId || !title.trim() || !goal.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await securityApi.createInvestigation({
        team_id: Number(teamId),
        kind,
        title: title.trim(),
        goal: goal.trim(),
        work_item_key: workKey.trim() || undefined,
      });
      refresh();
      toast.success(tr("Investigation Graph created.", "Grafo de investigação criado."));
      onCreated(created.id);
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={tr("New Investigation Graph", "Novo grafo de investigação")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!teamId || !title.trim() || !goal.trim()}>
            {tr("Start investigation", "Iniciar investigação")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tr("Team", "Time")}>
            {(c) => (
              <Select {...c} value={teamId} onChange={(e) => setTeamId(e.target.value)}>
                {teamOptions.map((tm) => (
                  <option key={String(tm.id)} value={String(tm.id)}>
                    {tm.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={tr("Type", "Tipo")}>
            {(c) => (
              <Select {...c} value={kind} onChange={(e) => setKind(e.target.value as InvestigationKind)}>
                <option value="soc_incident">{tr("SOC Incident", "Incidente SOC")}</option>
                <option value="host_triage">{tr("Host Vulnerability Triage", "Triagem de host")}</option>
                <option value="appsec_review">{tr("AppSec Review", "Revisão AppSec")}</option>
                <option value="redteam_assessment">{tr("Red Team Assessment", "Avaliação Red Team")}</option>
              </Select>
            )}
          </Field>
        </div>
        <Field label={tr("Title", "Título")}>
          {(c) => <Input {...c} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Zone 3 API edge anomaly" />}
        </Field>
        <Field label={tr("Linked Work Item key", "Chave do Work Item")} optional>
          {(c) => <Input {...c} mono value={workKey} onChange={(e) => setWorkKey(e.target.value)} placeholder="SECOPS-1" />}
        </Field>
        <Field label={tr("Investigation goal", "Objetivo da investigação")}>
          {(c) => <Textarea {...c} rows={3} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Verify exposed routes, correlate SIEM/EDR logs, and confirm containment." />}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Tab 1: Asset Graph ---------- */

function AssetGraphTab() {
  const { tr } = useI18n();
  const toast = useToast();
  const [typeFilter, setTypeFilter] = useState("");
  const [q, setQ] = useState("");
  const [enriching, setEnriching] = useState<number | null>(null);
  const [showAllEdges, setShowAllEdges] = useState(false);
  const [adding, setAdding] = useState(false);

  const graph = useQuery({ queryKey: [...KEY, "graph"], queryFn: ({ signal }) => securityApi.assetGraph(undefined, signal) });
  const assets = useQuery({
    queryKey: [...KEY, "assets", typeFilter, q],
    queryFn: ({ signal }) =>
      securityApi.assets({ ...(typeFilter ? { type: typeFilter } : {}), ...(q.trim() ? { q: q.trim() } : {}) }, signal),
  });

  const runEnrich = async (id: number) => {
    setEnriching(id);
    try {
      const res = await securityApi.enrichAsset(id);
      refresh();
      toast.success(
        tr(
          `Enriched ${res.asset.value} (+${res.edges_created} DNS edges, SHA-256 receipt stored).`,
          `Enriquecido ${res.asset.value} (+${res.edges_created} arestas DNS, recibo SHA-256 gravado).`,
        ),
      );
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setEnriching(null);
    }
  };

  if (assets.error) return <InlineError error={assets.error} />;
  const rows = assets.data?.data ?? [];
  const edges = graph.data?.edges ?? [];
  const nodeById = new Map((graph.data?.nodes ?? []).map((n) => [n.id, n]));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1">
          <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-subtle" aria-hidden="true" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Filter assets by host, IP, zone, or headers…", "Filtrar ativos por host, IP, zona ou headers…")} className="h-8 pl-8" />
        </div>
        <Select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} aria-label={tr("Filter by asset type", "Filtrar por tipo de ativo")} className="w-40">
          <option value="">{tr("All types", "Todos os tipos")}</option>
          {ASSET_TYPES.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </Select>
        <Button size="sm" variant="solid" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setAdding(true)}>
          {tr("Add asset", "Adicionar ativo")}
        </Button>
      </div>

      {/* Topology relationships preview */}
      {edges.length > 0 && (
        <section aria-label={tr("Asset Graph topology", "Topologia do Asset Graph")} className="rounded-xl border border-border-soft bg-surface-2/50 p-3.5">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-bold text-muted uppercase">
            <GitBranch className="size-3.5" aria-hidden="true" />
            <span>{tr("Asset Graph Relationships", "Relações do Asset Graph")}</span>
            <Badge tone="outline">{edges.length}</Badge>
            <InfoTip label={tr("How Asset Graph edges form", "Como surgem as arestas do Asset Graph")}>
              {tr(
                "Edges (contains, resolves, exposes) are generated automatically from SOC OCSF alerts (Elastic, CrowdStrike, ARTEX) and scope-authorized DNS/TLS/HTTP enrichment.",
                "Arestas (contains, resolves, exposes) são criadas automaticamente por alertas OCSF (Elastic, CrowdStrike, ARTEX) e enriquecimento DNS/TLS/HTTP dentro do escopo autorizado.",
              )}
            </InfoTip>
          </div>
          <ul className="flex flex-wrap gap-1.5">
            {(showAllEdges ? edges : edges.slice(0, 12)).map((e) => {
              const src = nodeById.get(e.src_asset_id);
              const dst = nodeById.get(e.dst_asset_id);
              if (!src || !dst) return null;
              return (
                <li key={e.id} className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-border-soft bg-surface px-2.5 py-1 text-xs">
                  <span className="truncate font-mono font-semibold text-fg">{src.value}</span>
                  <Badge tone="blue">{e.kind}</Badge>
                  <span className="truncate font-mono text-muted">{dst.value}</span>
                </li>
              );
            })}
            {edges.length > 12 && (
              <li>
                <button
                  type="button"
                  onClick={() => setShowAllEdges((v) => !v)}
                  className="inline-flex items-center rounded-lg border border-border-soft bg-surface px-2.5 py-1 text-xs font-semibold text-primary-fg hover:bg-hover/60"
                >
                  {showAllEdges
                    ? tr("Show fewer", "Mostrar menos")
                    : tr(`+${edges.length - 12} more`, `+${edges.length - 12} mais`)}
                </button>
              </li>
            )}
          </ul>
        </section>
      )}

      {/* Asset table */}
      {assets.isLoading ? (
        <LoadingRows rows={4} />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<Globe className="size-6" />}
          title={tr("No assets in the graph yet", "Nenhum ativo no grafo ainda")}
          message={tr("Connect SIEM/EDR/ARTEX alert sources or register an authorized domain/host to start building the Asset Graph.", "Conecte fontes SIEM/EDR/ARTEX ou cadastre um domínio/host autorizado para montar o Asset Graph.")}
        />
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border-soft bg-surface">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-border-soft bg-surface-2/60 text-xs font-bold text-muted">
                <th className="px-3 py-2">{tr("Asset", "Ativo")}</th>
                <th className="px-3 py-2">{tr("Type", "Tipo")}</th>
                <th className="px-3 py-2">{tr("Zone / Source", "Zona / Origem")}</th>
                <th className="px-3 py-2">{tr("Enrichment (DNS / TLS / HTTP)", "Enriquecimento (DNS / TLS / HTTP)")}</th>
                <th className="px-3 py-2">{tr("Risk / Findings", "Risco / Achados")}</th>
                <th className="px-3 py-2 text-right">{tr("Actions", "Ações")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-soft">
              {rows.map((asset) => {
                const httpMeta = asset.attrs.http as { status_code?: number; headers?: { server?: string } } | undefined;
                const tlsMeta = asset.attrs.tls as { protocol?: string } | undefined;
                const dnsMeta = asset.attrs.dns as { ips?: string[] } | undefined;
                const hasEnrichment = Boolean(dnsMeta?.ips?.[0] || httpMeta?.status_code || tlsMeta?.protocol);
                return (
                  <tr key={asset.id} className="hover:bg-hover/40">
                    <td className="max-w-[260px] truncate px-3 py-2.5 font-mono text-xs font-semibold text-fg" title={asset.value}>
                      {asset.value}
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge tone="outline">{asset.type}</Badge>
                    </td>
                    <td className="px-3 py-2.5 text-xs text-muted">
                      <span className="inline-flex flex-wrap items-center gap-1">
                        {asset.edge && <Badge tone="violet">{asset.edge}</Badge>}
                        <Badge tone="gray">{asset.source}</Badge>
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-xs text-muted">
                      {hasEnrichment ? (
                        <span className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                          {dnsMeta?.ips?.[0] && <span>DNS:{dnsMeta.ips[0]}</span>}
                          {httpMeta?.status_code && <Badge tone={httpMeta.status_code >= 400 ? "yellow" : "green"}>HTTP {httpMeta.status_code}</Badge>}
                          {tlsMeta?.protocol && <Badge tone="outline">{tlsMeta.protocol}</Badge>}
                        </span>
                      ) : (
                        <span className="text-subtle">{tr("Not enriched yet", "Ainda não enriquecido")}</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <span className="inline-flex items-center gap-1.5">
                        {asset.risk_score > 0 && (
                          <Badge tone={asset.risk_score >= 80 ? "critical" : asset.risk_score >= 60 ? "yellow" : "blue"}>
                            {asset.risk_score}
                          </Badge>
                        )}
                        {asset.findings_count > 0 && (
                          <Badge tone="yellow">
                            {asset.findings_count} {asset.findings_count === 1 ? tr("finding", "achado") : tr("findings", "achados")}
                          </Badge>
                        )}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <Button
                        size="sm"
                        variant="ghost"
                        busy={enriching === asset.id}
                        icon={<Sparkles className="size-3.5" aria-hidden="true" />}
                        onClick={() => void runEnrich(asset.id)}
                      >
                        {tr("Enrich", "Enriquecer")}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {adding && <AddAssetDialog onClose={() => setAdding(false)} />}
    </div>
  );
}

/* ---------- Tab 2: Findings & HITL Verification Retests ---------- */

function FindingDetailPanel({ findingId, onClose }: { findingId: number; onClose: () => void }) {
  const { tr } = useI18n();
  const detail = useQuery({
    queryKey: [...KEY, "finding", findingId],
    queryFn: ({ signal }) => securityApi.finding(findingId, signal),
  });
  if (!detail.data) return detail.error ? <InlineError error={detail.error} /> : <LoadingRows rows={2} />;
  const f = detail.data;
  return (
    <div className="mt-2 space-y-3 rounded-lg border border-border-soft bg-surface-2/60 p-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="font-bold text-fg">{tr("Anchored Evidence Receipts & Lineage", "Recibos de evidência ancorados e lineage")}</span>
        <button type="button" onClick={onClose} className="text-subtle hover:text-fg" aria-label={tr("Close details", "Fechar detalhes")}>
          <X className="size-3.5" />
        </button>
      </div>
      {f.summary && <Markdown source={f.summary} className="text-xs text-muted" />}
      {f.remediation_md && (
        <div className="rounded-md border border-border-soft bg-surface p-2">
          <p className="mb-1 font-bold text-fg">{tr("Remediation guidance", "Orientação de remediação")}</p>
          <Markdown source={f.remediation_md} className="text-xs text-muted" />
        </div>
      )}
      {f.counterevidence && (
        <div className="rounded-md border border-border-soft bg-surface p-2">
          <p className="font-bold text-fg">{tr("Counterevidence (ruled out)", "Contraevidência (descartado)")}</p>
          <p className="mt-0.5 text-muted">{f.counterevidence}</p>
        </div>
      )}
      <div className="space-y-1.5">
        <p className="font-bold text-fg">
          {tr("Immutable Evidence Receipts", "Recibos imutáveis de evidência")} ({f.evidence?.length ?? 0})
        </p>
        {(f.evidence ?? []).length === 0 ? (
          <p className="text-subtle">{tr("No receipts anchored yet.", "Nenhum recibo ancorado ainda.")}</p>
        ) : (
          <ul className="space-y-1.5">
            {(f.evidence ?? []).map((ev) => (
              <li key={ev.id} className="rounded-md border border-border-soft bg-surface p-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <FileCheck2 className="size-3.5 text-green-fg" aria-hidden="true" />
                  <span className="font-semibold text-fg">{ev.title}</span>
                  <Badge tone="outline">{ev.kind}</Badge>
                  <Badge tone="gray" mono title={ev.content_sha256}>
                    sha256:{ev.content_sha256.slice(0, 12)}
                  </Badge>
                </div>
                {ev.summary && <p className="mt-1 text-muted">{ev.summary}</p>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function FindingsTab() {
  const { tr } = useI18n();
  const toast = useToast();
  const [sev, setSev] = useState("");
  const [q, setQ] = useState("");
  const [expanded, setExpanded] = useState<number | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const list = useQuery({
    queryKey: [...KEY, "findings", sev, q],
    queryFn: ({ signal }) =>
      securityApi.findings({ ...(sev ? { severity: sev } : {}), ...(q.trim() ? { q: q.trim() } : {}) }, signal),
  });

  const requestRetest = async (finding: SecurityFinding) => {
    setBusyId(`req-${finding.id}`);
    try {
      await securityApi.requestVerification(finding.id, `Verify remediation on ${finding.asset?.value ?? finding.title}`);
      refresh();
      toast.success(tr("Verification retest queued for human approval.", "Reteste de verificação enviado para aprovação humana."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusyId(null);
    }
  };

  const decide = async (verificationId: number, approve: boolean) => {
    setBusyId(`dec-${verificationId}`);
    try {
      if (approve) {
        await securityApi.approveVerification(verificationId, "verified_fixed");
        toast.success(tr("Verification approved and Evidence Receipt recorded.", "Verificação aprovada e recibo de evidência gravado."));
      } else {
        await securityApi.rejectVerification(verificationId);
        toast.success(tr("Verification request rejected.", "Pedido de verificação recusado."));
      }
      refresh();
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusyId(null);
    }
  };

  if (list.error) return <InlineError error={list.error} />;
  const rows = list.data?.data ?? [];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1">
          <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-subtle" aria-hidden="true" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Search findings, vuln class, or Work Item key…", "Buscar achados, classe de falha ou Work Item…")} className="h-8 pl-8" />
        </div>
        <Select value={sev} onChange={(e) => setSev(e.target.value)} aria-label={tr("Filter by severity", "Filtrar por severidade")} className="w-40">
          <option value="">{tr("All severities", "Todas severidades")}</option>
          {(["critical", "high", "medium", "low", "info"] as FindingSeverity[]).map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
      </div>

      {list.isLoading ? (
        <LoadingRows rows={3} />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<ShieldAlert className="size-6" />}
          title={tr("No security findings recorded", "Nenhum achado de segurança registrado")}
          message={tr("Findings synced from ARTEX or created during SOC/AppSec investigations appear here with SHA-256 receipts and HITL retests.", "Achados sincronizados do ARTEX ou criados em investigações SOC/AppSec aparecem aqui com recibos SHA-256 e retestes HITL.")}
        />
      ) : (
        <ul className="space-y-2.5">
          {rows.map((f) => {
            const pendingVer = (f.verifications ?? []).filter((v) => v.status === "pending_approval");
            const isOpen = expanded === f.id;
            return (
              <li key={f.id} className="rounded-xl border border-border-soft bg-surface p-3.5 text-[13px]">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={severityTone(f.severity)}>{f.severity}</Badge>
                      <Badge tone={statusTone(f.status)}>{f.status}</Badge>
                      <Badge tone="outline" mono>
                        PoE {f.poe_level}/3
                      </Badge>
                      {f.external_source && <Badge tone="violet">{f.external_source}</Badge>}
                      {f.work_item_key && (
                        <Link to={`/itens/${encodeURIComponent(f.work_item_key)}`} className="font-mono text-xs font-bold text-primary-fg hover:underline">
                          {f.work_item_key}
                        </Link>
                      )}
                    </div>
                    <p className="font-bold text-fg">{f.title}</p>
                    <p className="flex flex-wrap items-center gap-2 text-xs text-muted">
                      {f.asset && <span className="font-mono">{f.asset.value}</span>}
                      {f.vuln_class && <span>· {f.vuln_class}</span>}
                      {f.updated_at && (
                        <span>
                          · <RelativeTime value={f.updated_at} />
                        </span>
                      )}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button size="sm" variant="ghost" onClick={() => setExpanded(isOpen ? null : f.id)}>
                      {isOpen ? tr("Hide receipts", "Ocultar recibos") : tr("Receipts & lineage", "Recibos e lineage")}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      busy={busyId === `req-${f.id}`}
                      icon={<RefreshCw className="size-3.5" aria-hidden="true" />}
                      onClick={() => void requestRetest(f)}
                    >
                      {tr("Request retest", "Pedir reteste")}
                    </Button>
                  </div>
                </div>

                {pendingVer.map((v) => (
                  <div key={v.id} className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-yellow/40 bg-yellow-soft/60 px-3 py-2 text-xs">
                    <div className="min-w-0 flex-1">
                      <p className="font-bold text-yellow-fg">
                        {tr("Verification retest awaiting human approval", "Reteste de verificação aguardando aprovação humana")}
                        {v.by_agent ? ` · ${tr("requested by agent", "pedido por agente")}` : ""}
                      </p>
                      {v.notes && <p className="mt-0.5 text-muted">{v.notes}</p>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="primary"
                        busy={busyId === `dec-${v.id}`}
                        icon={<Check className="size-3.5" aria-hidden="true" />}
                        onClick={() => void decide(v.id, true)}
                      >
                        {tr("Approve & verify", "Aprovar e verificar")}
                      </Button>
                      <Button
                        size="sm"
                        variant="danger-ghost"
                        disabled={busyId === `dec-${v.id}`}
                        icon={<X className="size-3.5" aria-hidden="true" />}
                        onClick={() => void decide(v.id, false)}
                      >
                        {tr("Reject", "Recusar")}
                      </Button>
                    </div>
                  </div>
                ))}

                {isOpen && <FindingDetailPanel findingId={f.id} onClose={() => setExpanded(null)} />}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/* ---------- Tab 3: Investigation / Exploration Graph ---------- */

function InvestigationsTab() {
  const { tr } = useI18n();
  const toast = useToast();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [newNodeKind, setNewNodeKind] = useState<NodeKind>("fact");
  const [newNodeTitle, setNewNodeTitle] = useState("");
  const [newNodeDetail, setNewNodeDetail] = useState("");
  const [busy, setBusy] = useState(false);

  const list = useQuery({
    queryKey: [...KEY, "investigations"],
    queryFn: ({ signal }) => securityApi.investigations(undefined, signal),
  });
  const activeId = selectedId ?? list.data?.data[0]?.id ?? null;
  const detail = useQuery({
    queryKey: [...KEY, "investigation", activeId],
    queryFn: ({ signal }) => securityApi.investigation(activeId as number, signal),
    enabled: activeId !== null,
  });

  const submitAnswer = async (invId: number, nodeId: number) => {
    const text = (answers[nodeId] ?? "").trim();
    if (!text) return;
    setBusy(true);
    try {
      await securityApi.answerSideQuestion(invId, nodeId, text);
      setAnswers((prev) => ({ ...prev, [nodeId]: "" }));
      refresh();
      toast.success(tr("Operator answer recorded in Exploration Graph.", "Resposta do operador gravada no grafo de investigação."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const addNode = async (inv: SecurityInvestigation) => {
    if (!newNodeTitle.trim()) return;
    setBusy(true);
    try {
      const parent = inv.nodes?.[0]?.id;
      await securityApi.addNode(inv.id, {
        kind: newNodeKind,
        title: newNodeTitle.trim(),
        detail: newNodeDetail.trim() || undefined,
        parent_node_id: parent,
        edge_kind: newNodeKind === "counterevidence" ? "refutes" : newNodeKind === "side_question" ? "asks" : "supports",
      });
      setNewNodeTitle("");
      setNewNodeDetail("");
      refresh();
      toast.success(tr("Node added to Exploration Graph.", "Nó adicionado ao grafo de investigação."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  if (list.error) return <InlineError error={list.error} />;
  const items = list.data?.data ?? [];

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-muted">
          {tr(
            "Every investigation stores a durable Dual-Graph of goals, hypotheses, facts, counterevidence, and operator side-questions.",
            "Cada investigação guarda um grafo durável de objetivos, hipóteses, fatos, contraevidências e perguntas ao operador.",
          )}
        </p>
        <Button size="sm" variant="solid" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setCreating(true)}>
          {tr("New investigation", "Nova investigação")}
        </Button>
      </div>

      {list.isLoading ? (
        <LoadingRows rows={3} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<GitBranch className="size-6" />}
          title={tr("No investigations yet", "Nenhuma investigação ainda")}
          message={tr("Start a SOC incident or AppSec investigation to track hypotheses, coverage, and verified receipts.", "Inicie uma investigação SOC ou AppSec para registrar hipóteses, cobertura e recibos verificados.")}
        />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[300px_1fr]">
          <ul className="space-y-2">
            {items.map((inv) => {
              const selected = inv.id === activeId;
              return (
                <li key={inv.id}>
                  <button
                    type="button"
                    onClick={() => setSelectedId(inv.id)}
                    className={cn(
                      "w-full rounded-xl border p-3 text-left transition-colors",
                      selected ? "border-primary bg-primary-soft/30" : "border-border-soft bg-surface hover:bg-hover/40",
                    )}
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={statusTone(inv.status)}>{inv.status}</Badge>
                      {inv.work_item_key && <Badge tone="outline" mono>{inv.work_item_key}</Badge>}
                      {inv.coverage.open_questions > 0 && (
                        <Badge tone="yellow">
                          {inv.coverage.open_questions}{" "}
                          {inv.coverage.open_questions === 1 ? tr("question", "pergunta") : tr("questions", "perguntas")}
                        </Badge>
                      )}
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-[13px] font-bold text-fg">{inv.title}</p>
                    <p className="mt-1 text-xs text-muted">
                      {tr("Coverage", "Cobertura")}: {inv.coverage.coverage_pct}% · {inv.coverage.facts_count}{" "}
                      {inv.coverage.facts_count === 1 ? tr("fact", "fato") : tr("facts", "fatos")} ·{" "}
                      {inv.coverage.counterevidence_count} {tr("counterevidence", "contraevidências")}
                    </p>
                  </button>
                </li>
              );
            })}
          </ul>

          {detail.data ? (
            <div className="space-y-4 rounded-xl border border-border-soft bg-surface p-4">
              <header className="space-y-1.5 border-b border-border-soft pb-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={statusTone(detail.data.status)}>{detail.data.status}</Badge>
                  <Badge tone="outline">{detail.data.kind}</Badge>
                  {detail.data.work_item_key && (
                    <Link to={`/itens/${encodeURIComponent(detail.data.work_item_key)}`} className="font-mono text-xs font-bold text-primary-fg hover:underline">
                      {detail.data.work_item_key}
                    </Link>
                  )}
                </div>
                <h2 className="text-base font-extrabold text-fg">{detail.data.title}</h2>
                <p className="text-xs text-muted">{detail.data.goal}</p>
                {/* Coverage Ledger bar */}
                <div className="flex flex-wrap items-center gap-3 pt-1 text-xs text-muted">
                  <span className="font-bold text-fg">
                    {tr("Coverage Ledger", "Cobertura")}: {detail.data.coverage.coverage_pct}%
                  </span>
                  <span>
                    {tr("Hypotheses", "Hipóteses")}: {detail.data.coverage.hypotheses_resolved}/{detail.data.coverage.hypotheses_total}
                  </span>
                  <span>
                    {tr("Facts", "Fatos")}: {detail.data.coverage.facts_count}
                  </span>
                  <span>
                    {tr("Counterevidence", "Contraevidências")}: {detail.data.coverage.counterevidence_count}
                  </span>
                  <span>
                    {tr("Receipts", "Recibos")}: {detail.data.evidence?.length ?? 0}
                  </span>
                </div>
              </header>

              {/* Exploration Graph nodes */}
              <ol className="space-y-2">
                {(detail.data.nodes ?? []).map((node) => (
                  <li
                    key={node.id}
                    className={cn(
                      "rounded-lg border p-3 text-xs",
                      node.kind === "side_question" && !node.answer
                        ? "border-yellow/50 bg-yellow-soft/40"
                        : "border-border-soft bg-surface-2/40",
                    )}
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={nodeTone(node.kind)}>{node.kind}</Badge>
                      <Badge tone={statusTone(node.status)}>{node.status}</Badge>
                      <span className="font-bold text-fg">{node.title}</span>
                    </div>
                    {node.detail && <p className="mt-1 text-muted">{node.detail}</p>}
                    {node.kind === "side_question" && !node.answer && (
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <Input
                          value={answers[node.id] ?? ""}
                          onChange={(e) => setAnswers((prev) => ({ ...prev, [node.id]: e.target.value }))}
                          placeholder={tr("Answer operator side-question to unblock investigation…", "Responder pergunta do operador para destravar a investigação…")}
                          className="h-8 flex-1"
                        />
                        <Button
                          size="sm"
                          variant="primary"
                          busy={busy}
                          disabled={!(answers[node.id] ?? "").trim()}
                          onClick={() => void submitAnswer(detail.data.id, node.id)}
                        >
                          {tr("Submit answer", "Responder")}
                        </Button>
                      </div>
                    )}
                    {node.answer && (
                      <p className="mt-1.5 rounded bg-green-soft/60 px-2 py-1 text-green-fg">
                        <strong>{tr("Operator decision", "Decisão do operador")}:</strong> {node.answer}
                      </p>
                    )}
                  </li>
                ))}
              </ol>

              {/* Quick add node */}
              <div className="space-y-2 border-t border-border-soft pt-3">
                <p className="text-xs font-bold text-muted">{tr("Record Exploration Graph Node", "Registrar nó no grafo")}</p>
                <div className="flex flex-wrap gap-2">
                  <Select value={newNodeKind} onChange={(e) => setNewNodeKind(e.target.value as NodeKind)} aria-label={tr("Node kind", "Tipo de nó")} className="w-40">
                    {NODE_KINDS.map((k) => (
                      <option key={k} value={k}>
                        {k}
                      </option>
                    ))}
                  </Select>
                  <Input
                    value={newNodeTitle}
                    onChange={(e) => setNewNodeTitle(e.target.value)}
                    placeholder={tr("Fact, hypothesis, counterevidence, or question…", "Fato, hipótese, contraevidência ou pergunta…")}
                    className="h-8 min-w-[220px] flex-1"
                  />
                  <Button size="sm" variant="solid" busy={busy} disabled={!newNodeTitle.trim()} onClick={() => void addNode(detail.data)}>
                    {tr("Add node", "Adicionar")}
                  </Button>
                </div>
              </div>
            </div>
          ) : (
            <LoadingRows rows={3} />
          )}
        </div>
      )}

      {creating && <AddInvestigationDialog onClose={() => setCreating(false)} onCreated={(id) => setSelectedId(id)} />}
    </div>
  );
}

/* ---------- Tab 4: Target Scopes & Runtime Guardrails ---------- */

function ScopesTab() {
  const { tr } = useI18n();
  const { myTeams, teams } = useSession();
  const toast = useToast();
  const teamOptions = myTeams.length ? myTeams : teams;

  const [teamId, setTeamId] = useState(String(teamOptions[0]?.id ?? ""));
  const [kind, setKind] = useState<ScopeKind>("domain");
  const [effect, setEffect] = useState<ScopeEffect>("allow");
  const [pattern, setPattern] = useState("");
  const [notes, setNotes] = useState("");
  const [probeTarget, setProbeTarget] = useState("");
  const [probeResult, setProbeResult] = useState<ScopeCheckResult | null>(null);
  const [busy, setBusy] = useState(false);

  const scopes = useQuery({ queryKey: [...KEY, "scopes"], queryFn: ({ signal }) => securityApi.scopes(undefined, signal) });

  const addScope = async () => {
    if (!teamId || !pattern.trim()) return;
    setBusy(true);
    try {
      await securityApi.createScope({
        team_id: Number(teamId),
        kind,
        effect,
        pattern: pattern.trim(),
        notes: notes.trim() || undefined,
      });
      setPattern("");
      setNotes("");
      refresh();
      toast.success(tr("Target scope rule saved.", "Regra de escopo salva."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const removeScope = async (id: number) => {
    try {
      await securityApi.deleteScope(id);
      refresh();
      toast.success(tr("Scope rule removed.", "Regra de escopo removida."));
    } catch (err) {
      toast.error(messageOf(err));
    }
  };

  const runCheck = async () => {
    if (!probeTarget.trim()) return;
    try {
      setProbeResult(await securityApi.checkScope({ target: probeTarget.trim() }));
    } catch (err) {
      toast.error(messageOf(err));
    }
  };

  return (
    <div className="space-y-4">
      {/* Live Scope Gate tester */}
      <section className="rounded-xl border border-border-soft bg-surface-2/50 p-4">
        <div className="mb-2 flex items-center gap-1.5 text-sm font-bold text-fg">
          <Lock className="size-4 text-primary-fg" aria-hidden="true" />
          <span>{tr("Live Target / Scope Gate Tester", "Testador ao vivo do Target / Scope Gate")}</span>
          <InfoTip label={tr("How Target Gate works", "Como o Target Gate funciona")}>
            {tr(
              "Fail-closed: explicit DENY rules and cloud metadata/loopback blocks always win. Passive enrichment and verification checks only run against explicitly ALLOW-listed targets.",
              "Fail-closed: regras DENY explícitas e bloqueios de metadata/loopback sempre vencem. Enriquecimento passivo e verificações só rodam em alvos explicitamente permitidos (ALLOW).",
            )}
          </InfoTip>
        </div>
        <div className="flex flex-wrap gap-2">
          <Input
            mono
            value={probeTarget}
            onChange={(e) => setProbeTarget(e.target.value)}
            placeholder="zone-3-app-api-09.kubbiai.example or 169.254.169.254"
            className="h-8 min-w-[260px] flex-1"
          />
          <Button size="sm" variant="primary" onClick={() => void runCheck()} disabled={!probeTarget.trim()}>
            {tr("Check target", "Testar alvo")}
          </Button>
        </div>
        {probeResult && (
          <div
            className={cn(
              "mt-2.5 flex items-center gap-2 rounded-lg border px-3 py-2 text-xs",
              probeResult.allowed ? "border-green/40 bg-green-soft text-green-fg" : "border-critical/40 bg-critical/10 text-critical-fg",
            )}
          >
            {probeResult.allowed ? <CheckCircle2 className="size-4 shrink-0" /> : <AlertTriangle className="size-4 shrink-0" />}
            <span>
              <strong>{probeResult.allowed ? tr("ALLOWED", "PERMITIDO") : tr("DENIED", "BLOQUEADO")}</strong> ·{" "}
              <code className="font-mono">{probeResult.target}</code> ({probeResult.reason}
              {probeResult.matched_pattern ? ` · rule: ${probeResult.matched_pattern}` : ""})
            </span>
          </div>
        )}
      </section>

      {/* Add scope rule */}
      <section className="rounded-xl border border-border-soft bg-surface p-4">
        <p className="mb-2.5 text-sm font-bold text-fg">{tr("Authorized Scope Rules", "Regras de escopo autorizado")}</p>
        <div className="mb-3 grid gap-2 sm:grid-cols-5">
          <Select value={teamId} onChange={(e) => setTeamId(e.target.value)} aria-label={tr("Team", "Time")}>
            {teamOptions.map((tm) => (
              <option key={String(tm.id)} value={String(tm.id)}>
                {tm.name}
              </option>
            ))}
          </Select>
          <Select value={effect} onChange={(e) => setEffect(e.target.value as ScopeEffect)} aria-label={tr("Effect", "Efeito")}>
            <option value="allow">ALLOW</option>
            <option value="deny">DENY</option>
          </Select>
          <Select value={kind} onChange={(e) => setKind(e.target.value as ScopeKind)} aria-label={tr("Rule kind", "Tipo")}>
            <option value="domain">domain</option>
            <option value="cidr">cidr</option>
            <option value="host">host</option>
            <option value="url_prefix">url_prefix</option>
          </Select>
          <Input mono value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder="*.kubbiai.example" className="h-8" />
          <Button size="sm" variant="solid" busy={busy} disabled={!pattern.trim()} onClick={() => void addScope()}>
            {tr("Add rule", "Adicionar regra")}
          </Button>
        </div>

        {scopes.isLoading ? (
          <LoadingRows rows={3} />
        ) : (
          <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
            {(scopes.data?.data ?? []).map((sc) => (
              <li key={sc.id} className="flex items-center justify-between gap-3 px-3 py-2 text-xs">
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                  <Badge tone={sc.effect === "allow" ? "green" : "critical"}>{sc.effect.toUpperCase()}</Badge>
                  <Badge tone="outline">{sc.kind}</Badge>
                  <code className="font-mono font-bold text-fg">{sc.pattern}</code>
                  {sc.edge && <Badge tone="violet">{sc.edge}</Badge>}
                  {sc.notes && <span className="text-muted">· {sc.notes}</span>}
                </div>
                <Button size="sm" variant="danger-ghost" className="shrink-0" icon={<Trash2 className="size-3.5" aria-hidden="true" />} onClick={() => void removeScope(sc.id)}>
                  {tr("Remove", "Remover")}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Active Runtime Guardrails Summary */}
      <section className="grid gap-3 sm:grid-cols-3">
        {[
          {
            title: tr("Prompt-Injection Data Envelope", "Data Envelope contra Prompt Injection"),
            body: tr(
              "All external connector & gateway tool outputs are framed in <untrusted_tool_data> with hidden Unicode Bidi controls stripped before reaching LLM turns.",
              "Toda saída de conectores e ferramentas externas é encapsulada em <untrusted_tool_data> com remoção de controles Unicode Bidi antes do turno do LLM.",
            ),
          },
          {
            title: tr("HITL Verification Contract", "Contrato HITL de Verificação"),
            body: tr(
              "Agents can request verification retests and record facts, but only humans can approve active retests or answer operator side-questions.",
              "Agentes podem pedir retestes e registrar fatos, mas apenas humanos aprovam verificações ativas ou respondem perguntas ao operador.",
            ),
          },
          {
            title: tr("SHA-256 Redacted Evidence Store", "Cofre de Evidências SHA-256"),
            body: tr(
              "Every HTTP/DNS/SIEM receipt strips Authorization, Cookie, and API-key headers automatically and stores an immutable SHA-256 digest.",
              "Cada recibo HTTP/DNS/SIEM remove Authorization, Cookie e API keys automaticamente e grava um hash SHA-256 imutável.",
            ),
          },
        ].map((card) => (
          <div key={card.title} className="rounded-xl border border-border-soft bg-surface p-3.5">
            <p className="flex items-center gap-1.5 text-xs font-bold text-fg">
              <ShieldCheck className="size-4 text-green-fg" aria-hidden="true" />
              {card.title}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-muted">{card.body}</p>
          </div>
        ))}
      </section>
    </div>
  );
}

/* ---------- Main Page ---------- */

export function SecuritySurfacePage() {
  const { tr } = useI18n();
  const { myTeams, teams } = useSession();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const tab = params.get("aba") || "ativos";
  const [syncing, setSyncing] = useState(false);

  useTitle(tr("Security Surface", "Superfície de Segurança"));
  const summary = useQuery({ queryKey: [...KEY, "summary"], queryFn: ({ signal }) => securityApi.summary(undefined, signal), refetchInterval: 30_000 });
  const defaultTeam = (myTeams.length ? myTeams : teams)[0];

  const syncArtex = async () => {
    if (!defaultTeam) return;
    setSyncing(true);
    try {
      const res = await securityApi.syncArtex(Number(defaultTeam.id));
      refresh();
      toast.success(
        tr(
          `Synced ${res.assets_synced} assets and ${res.findings_synced} findings from ARTEX.`,
          `Sincronizados ${res.assets_synced} ativos e ${res.findings_synced} achados do ARTEX.`,
        ),
      );
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setSyncing(false);
    }
  };

  const s = summary.data;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title={
          <span className="inline-flex items-center gap-1.5">
            {tr("Security Surface", "Superfície de Segurança")}
            <InfoTip label={tr("About Security Surface", "Sobre a Superfície de Segurança")}>
              {tr(
                "Combines a live Asset Graph (fed by SIEM/EDR/ARTEX alerts and passive DNS/TLS enrichment), an Exploration Graph with Coverage Ledger and Side-Questions, SHA-256 Evidence Receipts, and HITL verification retests.",
                "Combina um Asset Graph vivo (alimentado por alertas SIEM/EDR/ARTEX e enriquecimento passivo DNS/TLS), Grafo de Investigação com cobertura e Side-Questions, recibos SHA-256 e retestes com aprovação humana.",
              )}
            </InfoTip>
          </span>
        }
        actions={
          s?.artex_connected && defaultTeam ? (
            <Button size="sm" variant="ghost" busy={syncing} icon={<Crosshair className="size-3.5" aria-hidden="true" />} onClick={() => void syncArtex()}>
              {tr("Sync ARTEX", "Sincronizar ARTEX")}
            </Button>
          ) : null
        }
      />

      <div className="mx-auto w-full max-w-[1280px] space-y-5 px-6 py-5">

      {/* KPI Strip */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-border-soft bg-surface p-3.5">
          <p className="flex items-center gap-1.5 text-xs font-bold text-muted">
            <Radar className="size-3.5 text-primary-fg" aria-hidden="true" />
            {tr("Assets in Graph", "Ativos no grafo")}
          </p>
          <p className="mt-1 text-2xl font-black text-fg tabular-nums">{s?.assets_total ?? "—"}</p>
          <p className="text-[11px] text-subtle">{s?.scopes_total ?? 0} {tr("scope rules active", "regras de escopo ativas")}</p>
        </div>
        <div className="rounded-xl border border-border-soft bg-surface p-3.5">
          <p className="flex items-center gap-1.5 text-xs font-bold text-muted">
            <ShieldAlert className="size-3.5 text-critical-fg" aria-hidden="true" />
            {tr("Open Findings", "Achados abertos")}
          </p>
          <p className="mt-1 text-2xl font-black text-fg tabular-nums">{s?.findings_open ?? "—"}</p>
          <p className="text-[11px] text-subtle">
            {(s?.findings_by_severity.critical ?? 0)} {tr("critical", "críticos")} · {(s?.findings_by_severity.high ?? 0)} {tr("high", "altos")}
          </p>
        </div>
        <div className="rounded-xl border border-border-soft bg-surface p-3.5">
          <p className="flex items-center gap-1.5 text-xs font-bold text-muted">
            <GitBranch className="size-3.5 text-primary-fg" aria-hidden="true" />
            {tr("Active Investigations", "Investigações ativas")}
          </p>
          <p className="mt-1 text-2xl font-black text-fg tabular-nums">{s?.investigations_active ?? "—"}</p>
          <p className="text-[11px] text-subtle">{s?.investigations_total ?? 0} {tr("total Dual-Graphs", "grafos no total")}</p>
        </div>
        <div className="rounded-xl border border-border-soft bg-surface p-3.5">
          <p className="flex items-center gap-1.5 text-xs font-bold text-muted">
            <HelpCircle className="size-3.5 text-yellow-fg" aria-hidden="true" />
            {tr("HITL Retests & Questions", "Retestes HITL e perguntas")}
          </p>
          <p className="mt-1 text-2xl font-black text-fg tabular-nums">
            {s ? s.pending_verifications + s.open_questions : "—"}
          </p>
          <p className="text-[11px] text-subtle">
            {s?.pending_verifications ?? 0}{" "}
            {(s?.pending_verifications ?? 0) === 1 ? tr("retest", "reteste") : tr("retests", "retestes")} ·{" "}
            {s?.open_questions ?? 0}{" "}
            {(s?.open_questions ?? 0) === 1 ? tr("side-question", "pergunta") : tr("side-questions", "perguntas")}
          </p>
        </div>
      </div>

      <Tabs value={tab} onValueChange={(next) => setParams({ aba: next })}>
        <TabsList>
          <TabsTrigger value="ativos">{tr("Asset Graph", "Asset Graph")}</TabsTrigger>
          <TabsTrigger value="achados">
            {tr("Findings & Retests", "Achados e retestes")}
            {(s?.pending_verifications ?? 0) > 0 && <Badge tone="yellow" className="ml-1">{s?.pending_verifications}</Badge>}
          </TabsTrigger>
          <TabsTrigger value="investigacoes">
            {tr("Investigations", "Investigações")}
            {(s?.open_questions ?? 0) > 0 && <Badge tone="yellow" className="ml-1">{s?.open_questions}</Badge>}
          </TabsTrigger>
          <TabsTrigger value="escopos">{tr("Target Scopes & Guardrails", "Escopos e freios")}</TabsTrigger>
        </TabsList>
      </Tabs>

      {tab === "ativos" && <AssetGraphTab />}
      {tab === "achados" && <FindingsTab />}
      {tab === "investigacoes" && <InvestigationsTab />}
      {tab === "escopos" && <ScopesTab />}
      </div>
    </div>
  );
}
