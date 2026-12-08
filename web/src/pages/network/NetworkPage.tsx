// Task workspaces' network (docs/task-workspaces.md §6.1): the organization's frame (admin), rules per
// layer, access requests, and per repository the effective list and what the proxy refused.
import { useQuery } from "@tanstack/react-query";
import { Check, Globe, Plus, Trash2, X } from "lucide-react";
import { type ReactNode, useState } from "react";
import { api } from "../../api/platform";
import { type AccessRequest, network, type NetworkPolicy, type NetworkRule, type Observed, type RuleDuration, type RuleInput, type RuleMethods, type RulePhase, type RuleScope } from "../../api/network";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { PageBody, PageHeader, Panel } from "../../components/PageHeader";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { messageOf } from "../../lib/errors";
import { formatRelative } from "../../lib/format";
import { queryClient } from "../../lib/queries";
import { useTitle } from "../../lib/useTitle";

const refresh = () => void queryClient.invalidateQueries({ queryKey: ["network"] });

function useLabels() {
  const { tr } = useI18n();
  return {
    scope: (s: NetworkRule["scope"]) =>
      ({ preset: tr("Preset", "Padrão"), organization: tr("Organization", "Organização"), team: tr("Team", "Time"), repository: tr("Repository", "Repositório") })[s] ?? s,
    phase: (p: RulePhase) => ({ prepare: tr("Prepare", "Preparação"), agent: tr("Agent", "Agente"), both: tr("Both", "Ambas") })[p],
    methods: (m: RuleMethods) => (m === "read" ? tr("read-only", "só leitura") : tr("all methods", "todos os métodos")),
  };
}

function Pager({ page, total, onPage }: { page: number; total: number; onPage: (page: number) => void }) {
  const { tr } = useI18n();
  const pages = Math.max(1, Math.ceil(total / 50));
  if (pages <= 1) return null;
  return (
    <div className="flex items-center justify-end gap-2 pt-2 text-xs text-muted">
      <Button size="sm" disabled={page === 0} onClick={() => onPage(page - 1)}>
        {tr("Previous", "Anterior")}
      </Button>
      <span>
        {page + 1} / {pages}
      </span>
      <Button size="sm" disabled={page + 1 >= pages} onClick={() => onPage(page + 1)}>
        {tr("Next", "Próxima")}
      </Button>
    </div>
  );
}

function RuleLine({ rule, actions }: { rule: NetworkRule; actions?: ReactNode }) {
  const { tr } = useI18n();
  const labels = useLabels();
  const { teamById } = useSession();
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-soft/70 px-3 py-2 text-[13px] last:border-b-0">
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2">
          <span className="truncate font-mono font-semibold">
            {rule.subdomains ? "*." : ""}
            {rule.host}
            {rule.path_prefix ?? ""}
          </span>
          <Badge tone={rule.scope === "preset" ? "outline" : rule.scope === "organization" ? "blue" : "gray"}>{labels.scope(rule.scope)}</Badge>
          <Badge tone={rule.phase === "prepare" ? "outline" : "yellow"}>{labels.phase(rule.phase)}</Badge>
          {rule.expires_at && <Badge tone="violet">{tr(`until ${new Date(rule.expires_at).toLocaleDateString()}`, `até ${new Date(rule.expires_at).toLocaleDateString()}`)}</Badge>}
        </span>
        <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
          <span>{labels.methods(rule.methods)}</span>
          {rule.team_id != null && <span>· {teamById(rule.team_id)?.name ?? tr("team", "time")}</span>}
          {rule.repo && <span className="font-mono">· {rule.repo}</span>}
          <span className="truncate">· {rule.reason}</span>
        </span>
      </span>
      {actions}
    </div>
  );
}

function RuleDialog({ initial, asRequest, onClose }: { initial?: Partial<RuleInput>; asRequest?: boolean; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { me, managedTeams } = useSession();
  const labels = useLabels();
  const teams = asRequest ? me.memberships.map((m) => ({ id: m.team_id, name: m.team })) : managedTeams.map((team) => ({ id: team.id, name: team.name }));
  const scopes: RuleScope[] = asRequest || me.admin ? ["repository", "team", "organization"] : ["repository", "team"];
  const [scope, setScope] = useState<RuleScope>(initial?.scope ?? "repository");
  const [team, setTeam] = useState(initial?.team_id != null ? String(initial.team_id) : teams.length === 1 ? String(teams[0]?.id) : "");
  const [repo, setRepo] = useState(initial?.repo ?? "");
  const [host, setHost] = useState(initial?.host ?? "");
  const [subdomains, setSubdomains] = useState(Boolean(initial?.subdomains));
  const [path, setPath] = useState(initial?.path_prefix ?? "");
  const [methods, setMethods] = useState<RuleMethods>(initial?.methods ?? "read");
  const [phase, setPhase] = useState<RulePhase>(initial?.phase ?? "prepare");
  const [duration, setDuration] = useState<RuleDuration>(initial?.duration ?? "permanent");
  const [days, setDays] = useState("7");
  const [reason, setReason] = useState(initial?.reason ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const valid = Boolean(host.trim() && reason.trim()) && (scope === "organization" || team) && (scope !== "repository" || /^[\w.-]+\/[\w.-]+$/.test(repo.trim()));

  const save = async () => {
    setTouched(true);
    if (!valid) return;
    setBusy(true);
    setError(null);
    const input: RuleInput = {
      scope,
      ...(scope !== "organization" ? { team_id: Number(team) } : {}),
      ...(scope === "repository" ? { repo: repo.trim() } : {}),
      host: host.trim(),
      subdomains,
      path_prefix: path.trim() || null,
      methods,
      phase,
      duration,
      ...(duration === "days" ? { days: Number(days) } : {}),
      reason: reason.trim(),
    };
    try {
      if (asRequest) {
        await network.request(input);
        toast.success(tr("Request sent.", "Pedido enviado."));
      } else {
        const saved = await network.addRule(input);
        toast.success(saved.rule ? tr("Rule added.", "Regra adicionada.") : tr("Sent for approval.", "Enviada para aprovação."));
      }
      refresh();
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={asRequest ? tr("Request access", "Pedir liberação") : tr("New rule", "Nova regra")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {asRequest ? tr("Send request", "Enviar pedido") : tr("Add rule", "Adicionar regra")}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field label={tr("Scope", "Escopo")}>
          {(control) => (
            <Select {...control} value={scope} onChange={(e) => setScope(e.target.value as RuleScope)}>
              {scopes.map((s) => (
                <option key={s} value={s}>
                  {labels.scope(s)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {scope !== "organization" && (
          <Field label={tr("Team", "Time")} error={touched && !team ? tr("Choose a team.", "Escolha o time.") : null}>
            {(control) => (
              <Select {...control} value={team} onChange={(e) => setTeam(e.target.value)}>
                <option value="">{tr("Choose…", "Escolha…")}</option>
                {teams.map((item) => (
                  <option key={String(item.id)} value={String(item.id)}>
                    {item.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )}
        {scope === "repository" && (
          <Field className="sm:col-span-2" label={tr("Repository", "Repositório")} hint="owner/name" error={touched && !/^[\w.-]+\/[\w.-]+$/.test(repo.trim()) ? tr("Use owner/name.", "Use dono/nome.") : null}>
            {(control) => <Input {...control} mono value={repo} maxLength={201} onChange={(e) => setRepo(e.target.value)} />}
          </Field>
        )}
        <Field label="Host" error={touched && !host.trim() ? tr("Enter a host.", "Informe o host.") : null}>
          {(control) => <Input {...control} mono value={host} maxLength={253} placeholder="downloads.example.com" onChange={(e) => setHost(e.target.value)} />}
        </Field>
        <Field label={tr("URL prefix", "Prefixo de URL")} optional>
          {(control) => <Input {...control} mono value={path} maxLength={300} placeholder="/releases/" onChange={(e) => setPath(e.target.value)} />}
        </Field>
        <div className="sm:col-span-2">
          <Switch checked={subdomains} onChange={setSubdomains} label={tr("Include subdomains", "Incluir subdomínios")} showLabel />
        </div>
        <Field label={tr("Methods", "Métodos")}>
          {(control) => (
            <Select {...control} value={methods} onChange={(e) => setMethods(e.target.value as RuleMethods)}>
              <option value="read">{labels.methods("read")}</option>
              <option value="all">{labels.methods("all")}</option>
            </Select>
          )}
        </Field>
        <Field label={tr("Phase", "Fase")}>
          {(control) => (
            <Select {...control} value={phase} onChange={(e) => setPhase(e.target.value as RulePhase)}>
              {(["prepare", "agent", "both"] as const).map((p) => (
                <option key={p} value={p}>
                  {labels.phase(p)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={tr("Duration", "Duração")}>
          {(control) => (
            <Select {...control} value={duration} onChange={(e) => setDuration(e.target.value as RuleDuration)}>
              <option value="run">{tr("This run", "Esta execução")}</option>
              <option value="days">{tr("Some days", "Alguns dias")}</option>
              <option value="permanent">{tr("Permanent", "Permanente")}</option>
            </Select>
          )}
        </Field>
        {duration === "days" && (
          <Field label={tr("Days", "Dias")}>
            {(control) => <Input {...control} inputMode="numeric" value={days} maxLength={3} onChange={(e) => setDays(e.target.value)} />}
          </Field>
        )}
        <Field className="sm:col-span-2" label={tr("Reason", "Motivo")} error={touched && !reason.trim() ? tr("Say why.", "Diga o motivo.") : null}>
          {(control) => <Input {...control} value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />}
        </Field>
      </div>
      <div className="pt-3">
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function PolicyPanel() {
  const { tr } = useI18n();
  const toast = useToast();
  const policy = useQuery({ queryKey: ["network", "policy"], queryFn: ({ signal }) => network.policy(signal), retry: false });
  const [draft, setDraft] = useState<NetworkPolicy | null>(null);
  const [deny, setDeny] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (policy.data === undefined) return policy.error ? <ErrorBox error={policy.error} /> : <LoadingRows rows={2} />;
  const value = draft ?? policy.data;
  const set = (patch: Partial<NetworkPolicy>) => setDraft({ ...value, ...patch });
  const save = async () => {
    setBusy(true);
    try {
      const denyList = (deny ?? value.deny.join("\n")).split("\n").map((d) => d.trim()).filter(Boolean);
      await network.putPolicy({ preset: value.preset, agent: value.agent, team_rules: value.team_rules, max_days: value.max_days, learning: value.learning, deny: denyList }, policy.data.version);
      setDraft(null);
      setDeny(null);
      refresh();
      toast.success(tr("Network policy saved.", "Política de rede salva."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="grid grid-cols-1 gap-3 text-[13px] sm:grid-cols-2">
      <div className="sm:col-span-2 flex flex-wrap items-center gap-4">
        <Switch checked={value.preset} onChange={(on) => set({ preset: on })} label={tr("Package registries in the prepare phase", "Registros de pacotes na preparação")} showLabel />
        <InfoTip label={tr("About the preset", "Sobre a lista padrão")}>
          {tr(`npm, PyPI, Go, Maven, crates.io, RubyGems, NuGet and toolchain downloads, read-only (version ${value.preset_version}).`, `npm, PyPI, Go, Maven, crates.io, RubyGems, NuGet e downloads de toolchains, só leitura (versão ${value.preset_version}).`)}
        </InfoTip>
      </div>
      <Field label={tr("Agent phase", "Fase do agente")}>
        {(control) => (
          <Select {...control} value={value.agent} onChange={(e) => set({ agent: e.target.value as NetworkPolicy["agent"] })}>
            <option value="off">{tr("No network", "Sem rede")}</option>
            <option value="admin">{tr("Rules by admins only", "Regras só pelo admin")}</option>
            <option value="teams">{tr("Tech leads may add rules", "Tech leads podem criar regras")}</option>
          </Select>
        )}
      </Field>
      <Field label={tr("Team rules", "Regras de time")}>
        {(control) => (
          <Select {...control} value={value.team_rules} onChange={(e) => set({ team_rules: e.target.value as NetworkPolicy["team_rules"] })}>
            <option value="yes">{tr("Tech leads decide", "Tech lead decide")}</option>
            <option value="approval">{tr("Need admin approval", "Precisam do admin")}</option>
            <option value="no">{tr("Admins only", "Só admin")}</option>
          </Select>
        )}
      </Field>
      <Field label={tr("Longest temporary rule (days)", "Regra temporária mais longa (dias)")}>
        {(control) => <Input {...control} inputMode="numeric" value={String(value.max_days)} maxLength={3} onChange={(e) => set({ max_days: Number(e.target.value) || 1 })} />}
      </Field>
      <div className="flex items-end">
        <Switch checked={value.learning} onChange={(on) => set({ learning: on })} label={tr("Learning mode for new repositories", "Modo aprendizado em repositórios novos")} showLabel />
      </div>
      <Field className="sm:col-span-2" label={tr("Always denied", "Sempre bloqueados")} optional hint={tr("One host per line, on top of the built-in list.", "Um host por linha, além da lista embutida.")}>
        {(control) => <Textarea {...control} mono rows={3} value={deny ?? value.deny.join("\n")} onChange={(e) => setDeny(e.target.value)} />}
      </Field>
      <div className="sm:col-span-2">
        <Button variant="solid" size="sm" busy={busy} disabled={!draft && deny === null} onClick={() => void save()}>
          {tr("Save policy", "Salvar política")}
        </Button>
      </div>
    </div>
  );
}

function RulesPanel() {
  const { tr } = useI18n();
  const toast = useToast();
  const { me, managedTeams } = useSession();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [adding, setAdding] = useState(false);
  const list = useQuery({ queryKey: ["network", "rules", q, page], queryFn: ({ signal }) => network.rules({ q, page }, signal), retry: false });
  const canRemove = (r: NetworkRule) => me.admin || (r.scope !== "organization" && managedTeams.some((team) => String(team.id) === String(r.team_id)));
  const remove = async (r: NetworkRule) => {
    try {
      await network.removeRule(r.id);
      refresh();
      toast.success(tr("Rule removed.", "Regra removida."));
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Input value={q} placeholder={tr("Search host or repository", "Buscar host ou repositório")} className="max-w-xs" onChange={(e) => {
            setQ(e.target.value);
            setPage(0);
          }} aria-label={tr("Search rules", "Buscar regras")} />
        {(me.admin || managedTeams.length > 0) && (
          <Button size="sm" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setAdding(true)}>
            {tr("New rule", "Nova regra")}
          </Button>
        )}
      </div>
      {list.data === undefined ? (
        list.error ? <ErrorBox error={list.error} /> : <LoadingRows rows={3} />
      ) : list.data.data.length === 0 ? (
        <EmptyState icon={<Globe className="size-5" />} title={tr("No rules", "Nenhuma regra")} message={tr("Workspaces reach only the package registries.", "Os workspaces alcançam só os registros de pacotes.")} />
      ) : (
        <div className="overflow-hidden rounded-lg border border-border-soft">
          {list.data.data.map((r) => (
            <RuleLine
              key={String(r.id)}
              rule={r}
              actions={
                canRemove(r) ? (
                  <IconButton label={tr(`Remove ${r.host}`, `Remover ${r.host}`)} onClick={() => void remove(r)}>
                    <Trash2 className="size-3.5" aria-hidden="true" />
                  </IconButton>
                ) : null
              }
            />
          ))}
        </div>
      )}
      {list.data && <Pager page={page} total={list.data.total} onPage={setPage} />}
      {adding && <RuleDialog onClose={() => setAdding(false)} />}
    </div>
  );
}

function RequestsPanel() {
  const { tr } = useI18n();
  const toast = useToast();
  const { me } = useSession();
  const [page, setPage] = useState(0);
  const list = useQuery({ queryKey: ["network", "requests", page], queryFn: ({ signal }) => network.requests("pending", page, signal), retry: false });
  const act = async (r: AccessRequest, approve: boolean) => {
    try {
      await network.decide(r.id, { approve });
      refresh();
      toast.success(approve ? tr("Approved.", "Aprovado.") : r.requested_by === me.subject ? tr("Cancelled.", "Cancelado.") : tr("Denied.", "Negado."));
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  if (list.data === undefined) return list.error ? <ErrorBox error={list.error} /> : <LoadingRows rows={2} />;
  if (list.data.data.length === 0) return <p className="text-[13px] text-subtle">{tr("No pending requests.", "Nenhum pedido pendente.")}</p>;
  return (
    <div className="space-y-2">
      <div className="overflow-hidden rounded-lg border border-border-soft">
        {list.data.data.map((r) => (
          <RuleLine
            key={String(r.id)}
            rule={{ ...r, id: r.id, expires_at: null }}
            actions={
              <span className="flex items-center gap-1">
                <span className="text-xs text-muted">{r.requested_by}</span>
                {r.requested_by !== me.subject && (
                  <IconButton label={tr(`Approve ${r.host}`, `Aprovar ${r.host}`)} onClick={() => void act(r, true)}>
                    <Check className="size-3.5" aria-hidden="true" />
                  </IconButton>
                )}
                <IconButton label={r.requested_by === me.subject ? tr(`Cancel ${r.host}`, `Cancelar ${r.host}`) : tr(`Deny ${r.host}`, `Negar ${r.host}`)} onClick={() => void act(r, false)}>
                  <X className="size-3.5" aria-hidden="true" />
                </IconButton>
              </span>
            }
          />
        ))}
      </div>
      <Pager page={page} total={list.data.total} onPage={setPage} />
    </div>
  );
}

function RepositoryPanel() {
  const { tr } = useI18n();
  const { me, managedTeams } = useSession();
  const [team, setTeam] = useState(me.memberships.length === 1 ? String(me.memberships[0]?.team_id) : "");
  const [repo, setRepo] = useState("");
  const [asking, setAsking] = useState<Observed | null>(null);
  const ready = Boolean(team && /^[\w.-]+\/[\w.-]+$/.test(repo.trim()));
  const effective = useQuery({ queryKey: ["network", "effective", team, repo], queryFn: ({ signal }) => network.effective(team, repo.trim(), signal), enabled: ready, retry: false });
  const observed = useQuery({ queryKey: ["network", "observed", team, repo], queryFn: ({ signal }) => network.observed(team, repo.trim(), 0, signal), enabled: ready, retry: false });
  const lead = me.admin || managedTeams.some((item) => String(item.id) === team);
  // The team's repositories as suggestions (a team has few; the field still takes any name).
  const repos = useQuery({ queryKey: ["network", "repos", team], queryFn: ({ signal }) => api.repos(team, signal), enabled: Boolean(team), staleTime: 60_000 });
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Select value={team} onChange={(e) => setTeam(e.target.value)} aria-label={tr("Team", "Time")} className="w-48">
          <option value="">{tr("Team…", "Time…")}</option>
          {me.memberships.map((m) => (
            <option key={String(m.team_id)} value={String(m.team_id)}>
              {m.team}
            </option>
          ))}
        </Select>
        <Input value={repo} mono placeholder="owner/name" className="max-w-xs" list="network-repos" onChange={(e) => setRepo(e.target.value)} aria-label={tr("Repository", "Repositório")} />
        <datalist id="network-repos">
          {(repos.data ?? []).map((r) => (
            <option key={r.full_name} value={r.full_name} />
          ))}
        </datalist>
      </div>
      {!ready ? (
        <p className="text-[13px] text-subtle">{tr("Pick a team and a repository.", "Escolha um time e um repositório.")}</p>
      ) : (
        <>
          <h4 className="text-xs font-bold text-muted">{tr("Reachable", "Alcançáveis")}</h4>
          {effective.data === undefined ? (
            effective.error ? <ErrorBox error={effective.error} /> : <LoadingRows rows={2} />
          ) : (
            <div className="max-h-72 overflow-auto rounded-lg border border-border-soft">
              {effective.data.data.map((r) => (
                <RuleLine key={String(r.id)} rule={r} />
              ))}
            </div>
          )}
          <h4 className="flex items-center gap-1 text-xs font-bold text-muted">
            {tr("Blocked", "Bloqueados")}
            <InfoTip label={tr("About blocked connections", "Sobre conexões bloqueadas")}>{tr("Connections the proxy refused for this repository.", "Conexões que o proxy recusou para este repositório.")}</InfoTip>
          </h4>
          {observed.data === undefined ? (
            observed.error ? <ErrorBox error={observed.error} /> : <LoadingRows rows={1} />
          ) : observed.data.data.length === 0 ? (
            <p className="text-[13px] text-subtle">{tr("Nothing blocked.", "Nada bloqueado.")}</p>
          ) : (
            <div className="overflow-hidden rounded-lg border border-border-soft">
              {observed.data.data.map((o) => (
                <div key={String(o.id)} className="flex flex-wrap items-center gap-2 border-b border-border-soft/70 px-3 py-2 text-[13px] last:border-b-0">
                  <span className="min-w-0 flex-1">
                    <span className="font-mono font-semibold">{o.host}</span>
                    <span className="ml-2 text-xs text-muted">
                      {o.method} · {o.phase} · ×{o.count} · {formatRelative(o.last_seen)}
                      {o.step ? ` · ${o.step}` : ""}
                    </span>
                  </span>
                  <Button size="sm" onClick={() => setAsking(o)}>
                    {lead ? tr("Allow", "Liberar") : tr("Request access", "Pedir liberação")}
                  </Button>
                </div>
              ))}
            </div>
          )}
        </>
      )}
      {asking && (
        <RuleDialog
          asRequest={!lead}
          initial={{ scope: "repository", team_id: Number(team), repo: repo.trim(), host: asking.suggestion.host, path_prefix: asking.suggestion.path_prefix, methods: asking.suggestion.methods, phase: asking.phase }}
          onClose={() => setAsking(null)}
        />
      )}
    </div>
  );
}

export function NetworkPage() {
  const { tr } = useI18n();
  const { me, managedTeams } = useSession();
  useTitle(tr("Network", "Rede"));
  const approver = me.admin || managedTeams.length > 0;
  return (
    <>
      <PageHeader title={tr("Network", "Rede")} />
      <PageBody className="max-w-5xl space-y-5">
        {me.admin && (
          <Panel title={tr("Organization policy", "Política da organização")}>
            <PolicyPanel />
          </Panel>
        )}
        <Panel title={tr("By repository", "Por repositório")}>
          <RepositoryPanel />
        </Panel>
        <Panel title={approver ? tr("Requests to decide", "Pedidos para decidir") : tr("My requests", "Meus pedidos")}>
          <RequestsPanel />
        </Panel>
        <Panel title={tr("Rules", "Regras")}>
          <RulesPanel />
        </Panel>
      </PageBody>
    </>
  );
}
