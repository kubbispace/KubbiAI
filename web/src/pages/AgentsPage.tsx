import { Bot, Eye, History, Pencil, Play, Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import type { ModelChoice } from "../api/models";
import { api } from "../api/platform";
import type { Agent, AgentFields, Connector, Run } from "../api/types";
import { CostAmount } from "../components/CostAmount";
import { EmptyState } from "../components/EmptyState";
import { ModelPicker, ModelUsed } from "../components/ModelPicker";
import { GroupHeader } from "../components/GroupHeader";
import { LogViewer } from "../components/LogViewer";
import { Markdown } from "../components/Markdown";
import { PageHeader } from "../components/PageHeader";
import { QuotaBar } from "../components/QuotaBar";
import { ErrorBox, InlineError, LoadingRows } from "../components/QueryState";
import { RunningDots } from "../components/RunningDots";
import { StatusDot } from "../components/StatusDot";
import { Badge } from "../components/ui/badge";
import { Button, IconButton } from "../components/ui/button";
import { Dialog } from "../components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "../components/ui/field";
import { sameId, useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { messageOf } from "../lib/errors";
import { formatCents, formatNumber, formatRelative } from "../lib/format";
import { runKind, runStatus } from "../lib/labels";
import { isActiveRun, keys, queryClient, useAgents, useConnectors, useRuns } from "../lib/queries";
import { useTitle } from "../lib/useTitle";

function stageLabel(stage: string, tr: (en: string, ptBr: string) => string): string {
  if (stage === "refinamento") return tr("Refinement", "Refinamento");
  if (stage === "execucao") return tr("Execution", "Execução");
  return tr("Operations", "Operações");
}

function monthSpent(runs: Run[], agent: Agent): number {
  const now = new Date();
  return runs
    .filter((run) => sameId(run.agent_id, agent.id) && run.started_at)
    .filter((run) => {
      const date = new Date(run.started_at ?? "");
      return date.getUTCFullYear() === now.getUTCFullYear() && date.getUTCMonth() === now.getUTCMonth();
    })
    .reduce((sum, run) => sum + (run.cost_cents ?? 0), 0);
}

function inputToCents(value: string): number | null {
  // Supports pt-BR ("1.234,56"), en ("1,234.56"), and plain decimals with optional $ or R$.
  const compact = value.replace(/\s|R\$|\$/g, "");
  let normalized = compact;
  if (compact.includes(",") && compact.includes(".")) {
    normalized = compact.lastIndexOf(",") > compact.lastIndexOf(".") ? compact.replace(/\./g, "").replace(",", ".") : compact.replace(/,/g, "");
  } else if (compact.includes(",")) {
    normalized = /^\d+(,\d{3})+$/.test(compact) ? compact.replace(/,/g, "") : compact.replace(",", ".");
  }
  return /^\d+(\.\d{1,2})?$/.test(normalized) ? Math.round(Number(normalized) * 100) : null;
}

/* ---------- Create / edit ---------- */

function AgentForm({ agent, connectors, onClose }: { agent: Agent | null; connectors: Connector[]; onClose: () => void }) {
  const { locale, t, tr } = useI18n();
  const { me, managedTeams, teamById } = useSession();
  const toast = useToast();
  const [teamValue, setTeamValue] = useState(agent ? String(agent.team_id) : String(managedTeams[0]?.id ?? ""));
  const [name, setName] = useState(agent?.name ?? "");
  const [purpose, setPurpose] = useState(agent?.purpose ?? "");
  const [stage, setStage] = useState<string>(agent?.stage ?? "");
  const [instructions, setInstructions] = useState(agent?.instructions ?? "");
  const [preview, setPreview] = useState(false);
  const [connectorIds, setConnectorIds] = useState<string[]>((agent?.connector_ids ?? []).map(String));
  const [budget, setBudget] = useState((agent ? agent.monthly_budget_cents / 100 : 50).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const [enabled, setEnabled] = useState(agent?.enabled ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const [modelChoice, setModelChoice] = useState<ModelChoice | null>(agent?.model && agent.provider_id != null ? { provider_id: agent.provider_id, model: agent.model } : null);
  const cents = inputToCents(budget);
  // The server accepts only connectors of the agent's team or owned by whoever saves it.
  const usable = connectors.filter((c) => String(c.team_id ?? "") === teamValue || c.owner === me.subject || connectorIds.includes(String(c.id)));

  const submit = async () => {
    setTouched(true);
    const team = teamById(teamValue);
    if (!team || !name.trim() || cents === null) return;
    const fields: AgentFields = {
      name: name.trim(),
      purpose: purpose.trim(),
      stage: stage === "refinamento" || stage === "execucao" ? stage : null,
      instructions,
      connector_ids: usable.filter((c) => connectorIds.includes(String(c.id))).map((c) => c.id),
      monthly_budget_cents: cents,
      enabled,
      // Only sent when chosen: older gateways keep their single server model.
      ...(modelChoice ? { model: modelChoice.model, provider_id: modelChoice.provider_id } : agent?.provider_id != null ? { provider_id: null } : {}),
    };
    setBusy(true);
    setError(null);
    try {
      // PATCH never carries team_id: an agent stays in its team.
      if (agent) await api.updateAgent(agent.id, fields);
      else await api.createAgent({ ...fields, team_id: team.id, name: fields.name ?? "" });
      void queryClient.invalidateQueries({ queryKey: keys.agents });
      toast.success(agent ? tr("Agent updated.", "Agente atualizado.") : tr("Agent created.", "Agente criado."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      size="lg"
      title={agent ? tr(`Edit ${agent.name}`, `Editar ${agent.name}`) : tr("New agent", "Novo agente")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {agent ? t("common.save") : tr("Create agent", "Criar agente")}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field label={tr("Team", "Time")} hint={agent ? tr("An agent's team cannot be changed.", "O time de um agente não muda.") : undefined}>
          {(control) => (
            <Select {...control} value={teamValue} disabled={Boolean(agent)} onChange={(e) => setTeamValue(e.target.value)}>
              {(agent ? [teamById(agent.team_id)].filter(Boolean) : managedTeams).map((team) => (
                <option key={String(team?.id)} value={String(team?.id)}>
                  {team?.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={tr("Stage", "Etapa")}>
          {(control) => (
            <Select {...control} value={stage} onChange={(e) => setStage(e.target.value)}>
              <option value="">{tr("Operations (heartbeats and manual runs)", "Operações (heartbeats e execução manual)")}</option>
              <option value="refinamento">{tr("Refinement", "Refinamento")}</option>
              <option value="execucao">{tr("Execution", "Execução")}</option>
            </Select>
          )}
        </Field>
        <Field label={tr("Name", "Nome")} error={touched && !name.trim() ? tr("Give the agent a name.", "Dê um nome ao agente.") : null}>
          {(control) => <Input {...control} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field
          label={tr("Monthly budget ($)", "Orçamento mensal (R$)")}
          error={cents === null ? tr("Use a value like 50 or 49.90.", "Use um valor como 50 ou 49,90.") : null}
          hint={cents !== null ? tr(`Up to ${formatCents(cents)} per month.`, `Até ${formatCents(cents)} por mês.`) : undefined}
        >
          {(control) => <Input {...control} mono inputMode="decimal" value={budget} onChange={(e) => setBudget(e.target.value)} />}
        </Field>
        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className="text-[13px] font-bold">{tr("Model", "Modelo")}</span>
          <ModelPicker
            area={stage === "refinamento" || stage === "execucao" ? "engineering" : "soc"}
            protocol="openai"
            teamId={teamValue}
            value={modelChoice}
            onChange={setModelChoice}
            label={tr("Agent model", "Modelo do agente")}
            defaultLabel={tr("Team / organization default", "Padrão do time / organização")}
            className="w-fit"
          />
        </div>
        <Field className="sm:col-span-2" label={tr("Purpose", "Propósito")}>
          {(control) => <Input {...control} value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder={tr("e.g. hosts missing telemetry in SIEM", "Ex.: hosts sem telemetria no SIEM")} />}
        </Field>
        <div className="sm:col-span-2">
          <div className="mb-1 flex items-center justify-between">
            <label htmlFor="agent-instructions" className="text-[13px] font-bold">
              {tr("Instructions (Markdown)", "Instruções (Markdown)")}
            </label>
            <Button size="sm" variant="ghost" aria-pressed={preview} onClick={() => setPreview(!preview)} icon={preview ? <Pencil className="size-3.5" aria-hidden="true" /> : <Eye className="size-3.5" aria-hidden="true" />}>
              {preview ? t("common.edit") : t("common.preview")}
            </Button>
          </div>
          {preview ? (
            <div className="min-h-40 rounded-md border border-border-soft bg-surface-2 p-3">
              <Markdown source={instructions || tr("_No instructions._", "_Sem instruções._")} />
            </div>
          ) : (
            <Textarea
              id="agent-instructions"
              mono
              rows={9}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder={tr("## Goal\n\n## How to check\n\n## Response format", "## Objetivo\n\n## Como verificar\n\n## Formato da resposta")}
            />
          )}
        </div>
        <fieldset className="sm:col-span-2">
          <legend className="mb-1 text-[13px] font-bold">{tr("Allowed connectors", "Conectores permitidos")}</legend>
          {usable.length === 0 ? (
            <p className="text-xs text-muted">{tr("No connectors for this team or owned by you. Add them in Connectors.", "Nenhum conector deste time ou seu. Cadastre em Conectores.")}</p>
          ) : (
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {usable.map((connector) => (
                <label key={String(connector.id)} className="flex items-center gap-2 text-[13px]">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary"
                    checked={connectorIds.includes(String(connector.id))}
                    onChange={(e) => setConnectorIds((list) => (e.target.checked ? [...list, String(connector.id)] : list.filter((id) => id !== String(connector.id))))}
                  />
                  {connector.name}
                </label>
              ))}
            </div>
          )}
          <p className="mt-1 text-xs text-muted">{tr("Write operations await human approval.", "Escritas esperam aprovação de uma pessoa.")}</p>
        </fieldset>
        <div className="sm:col-span-2">
          <Switch checked={enabled} onChange={setEnabled} label={tr("Agent enabled", "Agente ligado")} showLabel />
        </div>
      </div>
      <div className="pt-3">
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function RunDialog({ agent, onClose, onStarted }: { agent: Agent; onClose: () => void; onStarted: () => void }) {
  const { t, tr } = useI18n();
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    if (!input.trim()) return;
    setBusy(true);
    try {
      await api.runAgent(agent.id, input.trim());
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      onStarted();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr(`Run ${agent.name}`, `Executar ${agent.name}`)}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!input.trim()} icon={<Play className="size-3.5" aria-hidden="true" />}>
            {tr("Run", "Executar")}
          </Button>
        </>
      }
    >
      <Field label={tr("Input", "Entrada")}>
        {(control) => <Textarea {...control} autoFocus rows={6} value={input} onChange={(e) => setInput(e.target.value)} />}
      </Field>
      <div className="pt-3">
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Runs drawer ---------- */

function AgentDrawer({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const { tr } = useI18n();
  const runs = useRuns({ agent_id: agent.id });
  const [openRun, setOpenRun] = useState<string | null>(null);
  const list = [...(runs.data ?? [])].sort((a, b) => String(b.started_at ?? "").localeCompare(String(a.started_at ?? "")));
  return (
    <Dialog open variant="drawer" title={agent.name} onClose={onClose}>
      <p className="text-[13px] text-muted">{agent.purpose || tr("No purpose described.", "Sem propósito descrito.")}</p>
      {agent.instructions && (
        <details className="mt-3 rounded-md border border-border-soft bg-surface-2 px-3 py-2">
          <summary className="cursor-pointer text-[13px] font-bold">{tr("Instructions", "Instruções")}</summary>
          <Markdown source={agent.instructions} className="mt-2" />
        </details>
      )}
      <h3 className="mt-5 mb-1 text-sm font-extrabold text-fg">{tr("Runs", "Execuções")}</h3>
      {runs.data === undefined ? (
        runs.error ? <ErrorBox error={runs.error} /> : <LoadingRows rows={4} />
      ) : list.length === 0 ? (
        <p className="py-3 text-[13px] text-subtle">{tr("No runs yet.", "Nenhuma execução ainda.")}</p>
      ) : (
        <ul className="divide-y divide-border-soft rounded-md border border-border-soft">
          {list.map((run) => {
            const id = String(run.id);
            const [label, tone] = runStatus(run.status);
            return (
              <li key={id}>
                <button type="button" onClick={() => setOpenRun(openRun === id ? null : id)} aria-expanded={openRun === id} className="flex h-9 w-full items-center gap-2.5 px-3 text-left text-[13px] hover:bg-hover">
                  {isActiveRun(run) ? <RunningDots /> : <StatusDot tone={tone === "green" ? "green" : tone === "critical" ? "critical" : "gray"} label={label} />}
                  <span className="font-bold">{runKind(run.kind)}</span>
                  {run.card_key && <span className="font-mono text-xs text-muted">{run.card_key}</span>}
                  <span className="ml-auto flex items-center gap-3 font-mono text-xs text-subtle">
                    <span>{formatNumber((run.tokens_in ?? 0) + (run.tokens_out ?? 0))} tok</span>
                    <CostAmount costCents={run.cost_cents} />
                    <span>{formatRelative(run.started_at)}</span>
                  </span>
                </button>
                {openRun === id && (
                  <div className="space-y-2 border-t border-border-soft px-3 py-2.5">
                    <ModelUsed providerId={run.provider_id} provider={run.provider_name} model={run.model} costCents={run.cost_cents} />
                    {run.input && <p className="font-mono text-xs text-muted">› {run.input}</p>}
                    {run.error && (
                      <p className="font-mono text-xs text-critical-fg">
                        {tr("Error", "Erro")}: {run.error}
                      </p>
                    )}
                    <LogViewer text={run.output} emptyText={isActiveRun(run) ? tr("Waiting for output…", "Aguardando saída…") : tr("No output.", "Sem saída.")} />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}

/* ---------- Page ---------- */

type Dialogs = { kind: "form"; agent: Agent | null } | { kind: "run"; agent: Agent } | null;

export function AgentsPage() {
  const { t, tr } = useI18n();
  const { teams, managedTeams, canManageTeam, roleIn } = useSession();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const [dialog, setDialog] = useState<Dialogs>(null);
  useTitle(t("nav.agents"));
  const agents = useAgents();
  const connectors = useConnectors();
  const runs = useRuns({});
  const drawerId = params.get("agente");
  const drawerAgent = agents.data?.find((agent) => String(agent.id) === drawerId);

  const groups = useMemo(() => {
    const list = agents.data ?? [];
    return teams.map((team) => ({ team, items: list.filter((agent) => sameId(agent.team_id, team.id)) })).filter((group) => group.items.length > 0);
  }, [agents.data, teams]);

  const toggle = async (agent: Agent, enabled: boolean) => {
    queryClient.setQueryData(keys.agents, (list: Agent[] | undefined) => list?.map((a) => (a.id === agent.id ? { ...a, enabled } : a)));
    try {
      await api.updateAgent(agent.id, { enabled });
      toast.success(enabled ? tr(`${agent.name} enabled.`, `${agent.name} ligado.`) : tr(`${agent.name} paused.`, `${agent.name} pausado.`));
    } catch (err) {
      toast.error(messageOf(err));
    }
    void queryClient.invalidateQueries({ queryKey: keys.agents });
  };

  return (
    <>
      <PageHeader
        title={t("nav.agents")}
        actions={
          managedTeams.length > 0 ? (
            <Button variant="primary" onClick={() => setDialog({ kind: "form", agent: null })} icon={<Plus className="size-4" aria-hidden="true" />}>
              {tr("New agent", "Novo agente")}
            </Button>
          ) : null
        }
      />
      <div className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
        {agents.data === undefined ? (
          <div className="px-6 py-4">{agents.error ? <ErrorBox error={agents.error} onRetry={() => void agents.refetch()} /> : <LoadingRows />}</div>
        ) : groups.length === 0 ? (
          <EmptyState
            icon={<Bot className="size-5" />}
            title={tr("No agents yet", "Nenhum agente ainda")}
            message={managedTeams.length ? tr('Create your first with "New agent".', "Crie o primeiro com “Novo agente”.") : tr("The team tech lead creates agents.", "O tech lead do time cria os agentes.")}
          />
        ) : (
          groups.map(({ team, items }) => (
            <section key={String(team.id)} aria-label={team.name}>
              <GroupHeader label={team.name} count={items.length} className="sticky top-14 z-10 border-b border-border-soft bg-surface-2 px-3" />
              {items.map((agent) => {
                const live = (runs.data ?? []).some((run) => sameId(run.agent_id, agent.id) && isActiveRun(run));
                const spent = monthSpent(runs.data ?? [], agent);
                const pct = agent.monthly_budget_cents ? (spent / agent.monthly_budget_cents) * 100 : 0;
                const manage = canManageTeam(agent.team_id);
                const member = roleIn(agent.team_id) !== null;
                return (
                  <div key={String(agent.id)} className="group grid grid-cols-[minmax(0,1fr)_auto] items-center gap-4 border-b border-border-soft/70 px-4 py-2 hover:bg-hover md:grid-cols-[minmax(0,1.6fr)_110px_220px_auto] md:px-6">
                    <button type="button" onClick={() => setParams({ agente: String(agent.id) })} className="flex min-w-0 items-center gap-3 text-left">
                      <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary-soft text-primary-fg">
                        <Bot className="size-4" aria-hidden="true" />
                      </span>
                      <span className="min-w-0">
                        <span className="flex items-center gap-2">
                          <span className="truncate text-[13px] font-bold">{agent.name}</span>
                          {/* State in words; the switch is the only on/off control. */}
                          {live ? (
                            <span className="inline-flex items-center gap-1.5 text-xs font-bold text-green-fg">
                              <StatusDot tone="green" live /> {tr("Running", "Executando")}
                            </span>
                          ) : agent.enabled ? (
                            <span className="text-xs font-semibold text-muted">{tr("Enabled", "Ligado")}</span>
                          ) : (
                            <span className="text-xs font-semibold text-muted">{tr("Paused", "Pausado")}</span>
                          )}
                        </span>
                        <span className="block truncate text-xs text-muted">{agent.purpose || tr("No purpose described", "Sem propósito descrito")}</span>
                      </span>
                    </button>
                    <span className="hidden md:block">
                      <Badge tone={agent.stage ? "blue" : "outline"}>{stageLabel(agent.stage ?? "", tr)}</Badge>
                      {agent.model && <span className="mt-0.5 block truncate font-mono text-xs text-subtle">{agent.model}</span>}
                    </span>
                    {agent.monthly_budget_cents ? (
                      <QuotaBar className="hidden md:block" label={tr("Month", "Mês")} percentUsed={pct} leftLabel={formatCents(spent)} rightLabel={`/ ${formatCents(agent.monthly_budget_cents)}`} />
                    ) : (
                      <span className="hidden text-xs text-muted md:block">
                        {tr(`${formatCents(spent)} this month · no limit`, `${formatCents(spent)} no mês · sem limite`)}
                      </span>
                    )}
                    <span className="flex items-center gap-0.5">
                      {manage && <Switch checked={agent.enabled} onChange={(on) => void toggle(agent, on)} label={tr(`Enable or pause ${agent.name}`, `Ligar ou pausar ${agent.name}`)} />}
                      {member && (
                        <IconButton label={tr("Run", "Executar")} disabled={!agent.enabled} onClick={() => setDialog({ kind: "run", agent })}>
                          <Play className="size-4" aria-hidden="true" />
                        </IconButton>
                      )}
                      <IconButton label={tr("Runs & logs", "Execuções e log")} onClick={() => setParams({ agente: String(agent.id) })}>
                        <History className="size-4" aria-hidden="true" />
                      </IconButton>
                      {manage && (
                        <IconButton label={t("common.edit")} onClick={() => setDialog({ kind: "form", agent })}>
                          <Pencil className="size-4" aria-hidden="true" />
                        </IconButton>
                      )}
                    </span>
                  </div>
                );
              })}
            </section>
          ))
        )}
      </div>
      {dialog?.kind === "form" && <AgentForm agent={dialog.agent} connectors={connectors.data ?? []} onClose={() => setDialog(null)} />}
      {dialog?.kind === "run" && (
        <RunDialog
          agent={dialog.agent}
          onClose={() => setDialog(null)}
          onStarted={() => {
            toast.success(tr("Run started.", "Execução iniciada."));
            setParams({ agente: String(dialog.agent.id) });
            setDialog(null);
          }}
        />
      )}
      {drawerAgent && <AgentDrawer agent={drawerAgent} onClose={() => setParams({})} />}
    </>
  );
}

