import { plural } from "../lib/messages";
import { useQuery } from "@tanstack/react-query";
import { Bot, Brain, Eye, KeyRound, Pencil, Plus, RefreshCw, ShieldCheck, Star, Wrench } from "lucide-react";
import { useState } from "react";
import { AUTH_KINDS, type AuthKind, areaName, AREAS, authName, type CatalogEntry, KIND_LABEL, type ModelArea, type ModelChoice, type ModelPolicy, type ModelProvider, models, type ProviderScope, scopeName, tokens } from "../api/models";
import type { Id } from "../api/types";
import { ModelPicker } from "../components/ModelPicker";
import { EmptyState } from "../components/EmptyState";
import { InfoTip } from "../components/InfoTip";
import { Avatar } from "../components/Person";
import { ProviderDialog } from "../components/ProviderDialog";
import { ErrorBox, InlineError, LoadingRows } from "../components/QueryState";
import { Badge } from "../components/ui/badge";
import { Button, IconButton } from "../components/ui/button";
import { Dialog } from "../components/ui/dialog";
import { Select, Switch } from "../components/ui/field";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { describeCode, isMissing, messageOf } from "../lib/errors";
import { formatRelative } from "../lib/format";
import { queryClient } from "../lib/queries";

const ROWS = 8;
const SCOPES: ProviderScope[] = ["organization", "team", "personal"];
const CAP_ICONS: Record<string, typeof Wrench> = { tools: Wrench, vision: Eye, reasoning: Brain };
const refresh = () => void queryClient.invalidateQueries({ queryKey: ["models"] });

/** Catalog of everything the person sees (no area: no seal; hidden models only for who manages). */
const useAllModels = () => useQuery({ queryKey: ["models", "catalog", "", ""], queryFn: ({ signal }) => models.catalog(null, null, signal), retry: false, staleTime: 30_000 });

/** Policy seal: which areas accept providers of this scope. */
function PolicySeal({ provider, policy }: { provider: ModelProvider; policy?: ModelPolicy }) {
  const { tr } = useI18n();
  const areas = policy ? AREAS.filter((a) => policy.areas[a]?.includes(provider.scope)) : null;
  if (!areas) return null;
  const all = areas.length === AREAS.length;
  return (
    <Badge
      tone={all ? "green" : areas.length ? "yellow" : "critical"}
      icon={<ShieldCheck className="size-3" aria-hidden="true" />}
      title={areas.length ? tr(`Allowed in: ${areas.map((a) => areaName(a)).join(", ")}`, `Vale em: ${areas.map((a) => areaName(a)).join(", ")}`) : tr("No area allows this provider", "Nenhuma área aceita este provedor")}
    >
      {all ? tr("all areas", "todas as áreas") : areas.length ? areas.map((a) => areaName(a).split(" ")[0]?.toLowerCase()).join(", ") : tr("blocked", "bloqueado")}
    </Badge>
  );
}

/* ---------- Catalog (drawer) ---------- */

function NumberCell({ value, onSave, disabled, label, decimals }: { value?: number | null; onSave: (v: number | null) => void; disabled: boolean; label: string; decimals?: boolean }) {
  const { locale } = useI18n();
  if (disabled) return <span className="font-mono text-xs">{value == null ? "—" : decimals ? value.toLocaleString(locale) : tokens(value)}</span>;
  return (
    <input
      key={String(value ?? "")}
      aria-label={label}
      inputMode="decimal"
      defaultValue={value ?? ""}
      placeholder="—"
      onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      onBlur={(e) => {
        const raw = e.currentTarget.value.trim().replace(",", ".");
        const next = raw === "" ? null : Number(raw);
        if (next !== (value ?? null) && (next === null || Number.isFinite(next))) onSave(next);
      }}
      className="h-7 w-20 rounded border border-transparent bg-transparent px-1 text-right font-mono text-xs hover:border-border-soft focus:border-primary focus:bg-surface focus:outline-none"
    />
  );
}

function CatalogDrawer({ provider, can, onClose }: { provider: ModelProvider; can: boolean; onClose: () => void }) {
  const { tr } = useI18n();
  const toast = useToast();
  const catalog = useAllModels();
  const [refreshing, setRefreshing] = useState(false);
  const [showHidden, setShowHidden] = useState(true);
  const capLabel = (c: string) => (c === "tools" ? tr("tools", "ferramentas") : c === "vision" ? tr("vision", "visão") : c === "reasoning" ? tr("reasoning", "raciocínio") : c);
  const curate = async (model: CatalogEntry, patch: Parameters<typeof models.curate>[2]) => {
    try {
      await models.curate(provider.id, model.model, patch);
      refresh();
    } catch (error) {
      toast.error(`${model.model}: ${messageOf(error)}`);
    }
  };
  const list = (catalog.data ?? []).filter((m) => String(m.provider_id) === String(provider.id) && (showHidden || !m.hidden));
  return (
    <Dialog open variant="drawer" title={tr(`Catalog · ${provider.name}`, `Catálogo · ${provider.name}`)} onClose={onClose}>
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <span className="text-muted">
            {provider.catalog_fetched_at
              ? tr(`Fetched from provider ${formatRelative(provider.catalog_fetched_at)}`, `Lido do provedor ${formatRelative(provider.catalog_fetched_at)}`)
              : tr("Not yet fetched from provider", "Ainda não lido do provedor")}
          </span>
          <label className="ml-auto flex items-center gap-1.5 text-xs text-muted">
            <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} className="accent-primary" /> {tr("show hidden", "mostrar ocultos")}
          </label>
          {can && (
            <Button
              size="sm"
              busy={refreshing}
              icon={<RefreshCw className="size-3.5" aria-hidden="true" />}
              onClick={async () => {
                setRefreshing(true);
                try {
                  const result = (await models.refresh(provider.id)) as { ok?: boolean; models?: number; error?: string | null } | undefined;
                  refresh();
                  if (result?.ok === false) {
                    toast.error(
                      tr(
                        `Refresh failed: ${(result.error && describeCode(result.error)) ?? result.error ?? "no details"}`,
                        `Não atualizou: ${(result.error && describeCode(result.error)) ?? result.error ?? "sem detalhe"}`,
                      ),
                    );
                  } else {
                    toast.success(
                      result?.models != null
                        ? tr(`Catalog updated: ${plural(result.models, "model", "models")}.`, `Catálogo atualizado: ${plural(result.models, "modelo", "modelos")}.`)
                        : tr("Catalog updated.", "Catálogo atualizado."),
                    );
                  }
                } catch (error) {
                  toast.error(messageOf(error));
                } finally {
                  setRefreshing(false);
                }
              }}
            >
              {tr("Refresh catalog", "Atualizar catálogo")}
            </Button>
          )}
        </div>
        {provider.catalog_error && (
          <p role="alert" className="rounded-md bg-critical-soft px-3 py-2 text-xs text-critical-fg">
            {tr("Last fetch failed", "Última leitura falhou")}: {describeCode(provider.catalog_error) ?? provider.catalog_error}
          </p>
        )}
        {!can && <p className="text-xs text-muted">{tr("Read-only.", "Somente leitura.")}</p>}
        {catalog.data === undefined ? (
          catalog.error ? (
            <ErrorBox error={catalog.error} />
          ) : (
            <LoadingRows rows={6} />
          )
        ) : !list.length ? (
          <EmptyState icon={<Bot className="size-5" />} title={tr("Empty catalog", "Catálogo vazio")} message={tr("Test the connection or refresh the list.", "Teste a conexão ou atualize a lista.")} />
        ) : (
          <div className="-mx-1 overflow-x-auto">
            <table className="w-full min-w-[620px] text-[13px]">
              <thead>
                <tr className="text-left text-xs font-bold text-muted">
                  <th className="px-1 py-1.5">{tr("Model", "Modelo")}</th>
                  <th className="px-1 py-1.5 text-right">{tr("Context", "Janela")}</th>
                  <th className="px-1 py-1.5 text-right">{tr("Max output", "Saída máx.")}</th>
                  <th className="px-1 py-1.5 text-right" title={tr("USD per million tokens", "US$ por milhão de tokens")}>
                    {tr("Input", "Entrada")}
                  </th>
                  <th className="px-1 py-1.5 text-right" title={tr("USD per million tokens", "US$ por milhão de tokens")}>
                    {tr("Output", "Saída")}
                  </th>
                  <th className="px-1 py-1.5">{tr("Capab.", "Capac.")}</th>
                  <th className="px-1 py-1.5">{tr("Visible", "Visível")}</th>
                  <th className="px-1 py-1.5">{tr("Default", "Padrão")}</th>
                </tr>
              </thead>
              <tbody>
                {list.map((m) => (
                  <tr key={m.model} className={cn("border-t border-border-soft/70", m.hidden && "opacity-55")}>
                    <td className="max-w-64 px-1 py-1">
                      <span className="block truncate font-mono text-xs font-semibold" title={m.model}>
                        {m.model}
                      </span>
                      {m.name && m.name !== m.model && <span className="block truncate text-xs text-subtle">{m.name}</span>}
                    </td>
                    <td className="px-1 text-right">
                      <NumberCell label={tr(`Context window for ${m.model}`, `Janela de ${m.model}`)} value={m.context_window} disabled={!can} onSave={(v) => void curate(m, { context_window: v })} />
                    </td>
                    <td className="px-1 text-right">
                      <NumberCell label={tr(`Max output for ${m.model}`, `Saída máxima de ${m.model}`)} value={m.max_output} disabled={!can} onSave={(v) => void curate(m, { max_output: v })} />
                    </td>
                    <td className="px-1 text-right">
                      <NumberCell label={tr(`Input price for ${m.model}`, `Preço de entrada de ${m.model}`)} value={m.input_price} decimals disabled={!can} onSave={(v) => void curate(m, { input_price: v })} />
                    </td>
                    <td className="px-1 text-right">
                      <NumberCell label={tr(`Output price for ${m.model}`, `Preço de saída de ${m.model}`)} value={m.output_price} decimals disabled={!can} onSave={(v) => void curate(m, { output_price: v })} />
                    </td>
                    <td className="px-1">
                      <span className="flex gap-1">
                        {(m.capabilities ?? []).map((c) => {
                          const Icon = CAP_ICONS[c];
                          if (!Icon) return null;
                          return <Icon key={c} className="size-3.5 text-muted" role="img" aria-label={capLabel(c)} />;
                        })}
                      </span>
                    </td>
                    <td className="px-1">
                      <Switch checked={!m.hidden} disabled={!can} label={m.hidden ? tr(`Show ${m.model}`, `Mostrar ${m.model}`) : tr(`Hide ${m.model}`, `Esconder ${m.model}`)} onChange={(visible) => void curate(m, { hidden: !visible })} />
                    </td>
                    <td className="px-1">
                      <button
                        type="button"
                        disabled={!can || m.hidden}
                        aria-pressed={Boolean(m.default)}
                        aria-label={m.default ? tr(`${m.model} is the default for this provider`, `${m.model} é o padrão deste provedor`) : tr(`Set ${m.model} as default for this provider`, `Tornar ${m.model} o padrão deste provedor`)}
                        onClick={() => void curate(m, { default: !m.default })}
                        className={cn("rounded p-1 disabled:opacity-40", m.default ? "text-yellow-fg" : "text-subtle hover:bg-hover")}
                      >
                        <Star className={cn("size-3.5", m.default && "fill-current")} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="pt-2 text-xs text-subtle">{tr("Price in USD per million tokens.", "Preço em US$ por milhão de tokens.")}</p>
          </div>
        )}
      </div>
    </Dialog>
  );
}

/* ---------- Policy (admin) ---------- */

function PolicyDialog({ policy, onClose }: { policy: ModelPolicy; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [areas, setAreas] = useState(policy.areas);
  const [domains, setDomains] = useState((policy.allowed_domains ?? []).join("\n"));
  const [auth, setAuth] = useState<Record<ProviderScope, AuthKind[]>>(
    policy.auth_kinds ?? { personal: ["api_key", "openrouter_oauth"], team: ["api_key", "anthropic_wif", "openai_wif"], organization: ["api_key", "anthropic_wif", "openai_wif"] },
  );
  const [keyAge, setKeyAge] = useState(policy.key_max_age_days ? String(policy.key_max_age_days) : "");
  const keyAgeOk = !keyAge.trim() || (/^\d+$/.test(keyAge.trim()) && Number(keyAge) >= 1 && Number(keyAge) <= 3650);
  const toggleAuth = (scope: ProviderScope, kind: AuthKind) =>
    setAuth((current) => ({ ...current, [scope]: current[scope]?.includes(kind) ? current[scope].filter((k) => k !== kind) : [...(current[scope] ?? []), kind] }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const toggle = (area: ModelArea, scope: ProviderScope) =>
    setAreas((current) => ({ ...current, [area]: current[area]?.includes(scope) ? current[area].filter((s) => s !== scope) : [...(current[area] ?? []), scope] }));
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      if (!keyAgeOk) return;
      await models.putPolicy(
        { areas, allowed_domains: domains.split("\n").map((d) => d.trim()).filter(Boolean), auth_kinds: auth, ...(keyAge.trim() ? { key_max_age_days: Number(keyAge) } : {}) },
        policy.version,
      );
      refresh();
      toast.success(tr("Policy saved: applies to the next request of each run.", "Política salva: vale no próximo pedido de cada run."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr("Model policy", "Política de modelos")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {tr("Save policy", "Salvar política")}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-[13px]">
        <p className="flex items-center gap-1 text-muted">
          {tr("Scopes each area may use", "Escopos que cada área pode usar")}{" "}
          <InfoTip label={tr("About model policy", "Sobre a política de modelos")}>{tr("Applies to the next request of each agent.", "Vale no próximo pedido de cada agente.")}</InfoTip>
        </p>
        <table className="w-full">
          <thead>
            <tr className="text-left text-xs font-bold text-muted">
              <th className="py-1">{tr("Area", "Área")}</th>
              {SCOPES.map((s) => (
                <th key={s} className="py-1 text-center">
                  {scopeName(s)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {AREAS.map((area) => (
              <tr key={area} className="border-t border-border-soft">
                <td className="py-2 font-semibold">{areaName(area)}</td>
                {SCOPES.map((s) => (
                  <td key={s} className="py-2 text-center">
                    <input type="checkbox" aria-label={`${areaName(area)}: ${scopeName(s)}`} checked={Boolean(areas[area]?.includes(s))} onChange={() => toggle(area, s)} className="accent-primary" />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <label className="block">
          <span className="text-[13px] font-bold">{tr("Allowed domains", "Domínios permitidos")}</span>
          <span className="block text-xs text-muted">{tr("One per line. Blank = any HTTPS.", "Um por linha. Vazio = qualquer HTTPS.")}</span>
          <textarea value={domains} onChange={(e) => setDomains(e.target.value)} rows={3} className="mt-1 w-full rounded-md border border-border-soft bg-surface px-2 py-1.5 font-mono text-[13px]" />
        </label>
        <p className="flex items-center gap-1 text-muted">
          {tr("How each scope authenticates", "Como cada escopo se autentica")}{" "}
          <InfoTip label={tr("About authentication", "Sobre a autenticação")}>
            {tr("Personal providers never use the organization's identity.", "Provedores pessoais nunca usam a identidade da organização.")}
          </InfoTip>
        </p>
        <table className="w-full">
          <thead>
            <tr className="text-left text-xs font-bold text-muted">
              <th className="py-1">{tr("Method", "Método")}</th>
              {SCOPES.map((s) => (
                <th key={s} className="py-1 text-center">
                  {scopeName(s)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {AUTH_KINDS.map((kind) => (
              <tr key={kind} className="border-t border-border-soft">
                <td className="py-2 font-semibold">{authName(kind)}</td>
                {SCOPES.map((s) => {
                  const never = s === "personal" && kind !== "api_key" && kind !== "openrouter_oauth";
                  const onlyPersonal = s !== "personal" && kind === "openrouter_oauth";
                  return (
                    <td key={s} className="py-2 text-center">
                      {never || onlyPersonal ? (
                        <span className="text-subtle">—</span>
                      ) : (
                        <input type="checkbox" aria-label={`${authName(kind)}: ${scopeName(s)}`} checked={Boolean(auth[s]?.includes(kind))} onChange={() => toggleAuth(s, kind)} className="accent-primary" />
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <label className="block">
          <span className="text-[13px] font-bold">{tr("Rotate keys after (days)", "Trocar chaves após (dias)")}</span>
          <span className="block text-xs text-muted">{tr("Blank = no reminder.", "Vazio = sem lembrete.")}</span>
          <input value={keyAge} onChange={(e) => setKeyAge(e.target.value)} inputMode="numeric" className="mt-1 w-28 rounded-md border border-border-soft bg-surface px-2 py-1.5 font-mono text-[13px]" />
          {!keyAgeOk && <span className="block text-xs text-critical-fg">{tr("Between 1 and 3650.", "Entre 1 e 3650.")}</span>}
        </label>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Defaults (resolution: choice → preference → team → organization) ---------- */

function DefaultRow({ teamId, label, can }: { teamId: Id | null; label: string; can: boolean }) {
  const { tr } = useI18n();
  const toast = useToast();
  const current = useQuery({ queryKey: ["models", "defaults", String(teamId ?? "")], queryFn: ({ signal }) => models.defaults(teamId, signal), retry: false });
  const [busy, setBusy] = useState(false);
  const save = async (choice: ModelChoice | null) => {
    setBusy(true);
    try {
      await models.putDefault(teamId, choice);
      refresh();
      toast.success(choice ? `${label}: ${choice.model}.` : tr(`${label}: no custom default.`, `${label}: sem padrão próprio.`));
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };
  if (isMissing(current.error)) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 px-3 py-2 text-[13px]">
      <span className="w-44 shrink-0 font-semibold">{label}</span>
      {can ? (
        <ModelPicker
          compact
          teamId={teamId}
          value={current.data ?? null}
          onChange={(c) => void save(c)}
          label={label}
          defaultLabel={teamId ? tr("Use organization default", "Usar o da organização") : tr("No default (server default)", "Sem padrão (o do servidor)")}
          className={cn(busy && "opacity-60")}
        />
      ) : (
        <span className="font-mono text-xs text-muted">{current.data?.model ?? (teamId ? tr("organization default", "o da organização") : tr("server default", "o do servidor"))}</span>
      )}
    </div>
  );
}

/* ---------- Section ---------- */

/** Integrations → Models: providers by scope with policy seal, catalog with curation, defaults, policy. */
export function ModelsSection() {
  const { t, tr } = useI18n();
  const { me, nameOf, avatarOf, teamById, canManageTeam, managedTeams } = useSession();
  const providers = useQuery({ queryKey: ["models", "providers"], queryFn: ({ signal }) => models.providers(signal), retry: false });
  const policy = useQuery({ queryKey: ["models", "policy"], queryFn: ({ signal }) => models.policy(signal), retry: false, staleTime: 60_000 });
  const catalog = useAllModels();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<ModelProvider | null>(null);
  const [drawer, setDrawer] = useState<ModelProvider | null>(null);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [expanded, setExpanded] = useState<Partial<Record<ProviderScope, boolean>>>({});
  const [defaultsTeam, setDefaultsTeam] = useState("");

  if (isMissing(providers.error))
    return <EmptyState placement="upper" icon={<Bot className="size-5" />} message={tr("Not available in this environment.", "Indisponível neste ambiente.")} />;
  if (providers.data === undefined) return providers.error ? <ErrorBox error={providers.error} onRetry={() => void providers.refetch()} /> : <LoadingRows rows={4} />;
  const list = providers.data;
  /** Same rule as the server: organization → admin; team → its tech lead; personal → the owner. */
  const canManage = (p: ModelProvider) => (p.scope === "organization" ? me.admin : p.scope === "team" ? canManageTeam(p.team_id) : p.owner === me.subject);
  const counts = new Map<string, number>();
  for (const m of catalog.data ?? []) counts.set(String(m.provider_id), (counts.get(String(m.provider_id)) ?? 0) + 1);

  return (
    <div className="space-y-4">
      {policy.data && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-surface-2 px-3 py-2 text-xs">
          <ShieldCheck className="size-4 text-primary-fg" aria-hidden="true" />
          <span className="font-bold">{tr("Policy", "Política")}</span>
          {AREAS.map((area) => (
            <span key={area} className="text-muted">
              <span className="font-semibold text-fg">{areaName(area)}</span>: {(policy.data.areas[area] ?? []).map((s) => scopeName(s).toLowerCase()).join(", ") || tr("none", "nenhum")}
            </span>
          ))}
          {policy.data.allowed_domains?.length ? (
            <span className="text-muted">
              · {tr("domains", "domínios")}: {policy.data.allowed_domains.join(", ")}
            </span>
          ) : null}
          {me.admin && (
            <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setPolicyOpen(true)}>
              {tr("Edit policy", "Editar política")}
            </Button>
          )}
        </div>
      )}
      {SCOPES.map((scope) => {
        const all = list.filter((p) => p.scope === scope);
        const rows = expanded[scope] ? all : all.slice(0, ROWS);
        return (
          <section key={scope} aria-label={tr(`${scopeName(scope)} providers`, `Provedores ${scopeName(scope)}`)}>
            <h3 className="pb-1 text-sm font-extrabold text-fg">{scope === "personal" ? tr("Personal (yours)", "Pessoais (seus)") : scopeName(scope)}</h3>
            {rows.length ? (
              <div className="overflow-hidden rounded-lg border border-border-soft">
                {rows.map((p) => {
                  const can = canManage(p);
                  const count = counts.get(String(p.id));
                  return (
                    <div key={String(p.id)} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-soft/70 px-3 py-2 text-[13px] last:border-b-0">
                      {/* On a phone the details take the whole line and the actions wrap below. */}
                      <span className="min-w-[min(100%,18rem)] flex-1">
                        <span className="flex flex-wrap items-center gap-2">
                          <span className="truncate font-bold">{p.name}</span>
                          {p.source === "config" && <Badge tone="blue">{tr("server", "do servidor")}</Badge>}
                          {p.source === "demo" && <Badge tone="outline">{tr("demo", "exemplo")}</Badge>}
                          {p.status === "disabled" && <Badge tone="gray">{tr("disabled", "desligado")}</Badge>}
                          {p.auth && p.auth !== "api_key" && <Badge tone="green">{authName(p.auth)}</Badge>}
                          {p.credential_old && (
                            <Badge tone="yellow" title={tr(`Key set ${p.credential_age_days} days ago`, `Chave definida há ${p.credential_age_days} dias`)}>
                              {tr("rotate key", "trocar chave")}
                            </Badge>
                          )}
                          {p.catalog_error && (
                            <Badge tone="critical" title={describeCode(p.catalog_error) ?? p.catalog_error}>
                              {tr("catalog error", "catálogo com erro")}
                            </Badge>
                          )}
                          <PolicySeal provider={p} policy={policy.data} />
                        </span>
                        <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                          <span>{KIND_LABEL(p.kind, p.base_url)}</span>
                          <span className="truncate font-mono text-xs">{p.base_url}</span>
                          {p.scope === "team" && p.team_id && <span>· {teamById(p.team_id)?.name ?? tr("team", "time")}</span>}
                          {p.catalog_fetched_at && (
                            <span>
                              · {tr("fetched", "lido")} {formatRelative(p.catalog_fetched_at)}
                            </span>
                          )}
                        </span>
                      </span>
                      {p.owner && p.scope !== "organization" && <Avatar name={nameOf(p.owner)} subject={p.owner} src={avatarOf(p.owner)} size={20} />}
                      {p.source !== "config" && !p.connection_id && (
                        <span className="flex items-center gap-1 text-xs text-muted" title={p.has_credential ? tr("Key configured (encrypted on platform)", "Chave configurada (cifrada na plataforma)") : tr("No key", "Sem chave")}>
                          <KeyRound className={cn("size-3.5", p.has_credential ? "text-green-fg" : "text-subtle")} aria-hidden="true" />
                          {p.has_credential ? tr("key", "chave") : tr("no key", "sem chave")}
                        </span>
                      )}
                      <Button size="sm" onClick={() => setDrawer(p)}>
                        {tr("Catalog", "Catálogo")}
                        {count != null ? ` (${count})` : ""}
                      </Button>
                      {can && p.source !== "config" && (
                        <IconButton label={tr(`Edit ${p.name}`, `Editar ${p.name}`)} onClick={() => setEditing(p)}>
                          <Pencil className="size-3.5" aria-hidden="true" />
                        </IconButton>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : null}
            {all.length > rows.length && (
              <Button size="sm" variant="ghost" className="mt-1" onClick={() => setExpanded({ ...expanded, [scope]: true })}>
                {tr(`Show all (${all.length})`, `Mostrar todos (${all.length})`)}
              </Button>
            )}
            {!all.length && (
              <p className="rounded-lg border border-dashed border-border-soft px-3 py-2 text-xs text-subtle">
                {scope === "organization"
                  ? tr("None: agents use the server default model.", "Nenhum: os agentes usam o modelo do servidor.")
                  : scope === "team"
                    ? tr("No team providers. The tech lead can add one.", "Nenhum provedor de time. O tech lead adiciona.")
                    : tr("No personal providers. Add your own if policy allows.", "Nenhum provedor pessoal. Use o seu, se a política permitir.")}
              </p>
            )}
          </section>
        );
      })}
      <Button size="sm" variant="solid" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setAdding(true)}>
        {tr("Add provider", "Adicionar provedor")}
      </Button>
      <section aria-label={tr("Default models", "Modelos padrão")}>
        <h3 className="flex items-center gap-1 pb-1.5 text-sm font-extrabold text-fg">
          {tr("Defaults", "Padrões")}{" "}
          <InfoTip label={tr("About default resolution", "Sobre a ordem dos padrões")}>{tr("Order: user choice, team default, organization default.", "Ordem: escolha da pessoa, padrão do time, padrão da organização.")}</InfoTip>
        </h3>
        <div className="divide-y divide-border-soft/70 rounded-lg border border-border-soft">
          <DefaultRow teamId={null} label={t("scope.organization")} can={me.admin} />
          {managedTeams.length > 0 && (
            <div className="flex items-center gap-2 px-3 py-2">
              <Select aria-label={t("scope.team_single")} value={defaultsTeam} onChange={(e) => setDefaultsTeam(e.target.value)} className="w-56">
                <option value="">{tr("Team default…", "Padrão de um time…")}</option>
                {managedTeams.map((tItem) => (
                  <option key={String(tItem.id)} value={String(tItem.id)}>
                    {tItem.name}
                  </option>
                ))}
              </Select>
            </div>
          )}
          {defaultsTeam && <DefaultRow key={defaultsTeam} teamId={defaultsTeam} label={tr(`Team ${teamById(defaultsTeam)?.name ?? ""}`, `Time ${teamById(defaultsTeam)?.name ?? ""}`)} can />}
        </div>
      </section>
      {adding && <ProviderDialog onClose={() => setAdding(false)} />}
      {editing && <ProviderDialog provider={editing} onClose={() => setEditing(null)} />}
      {drawer && <CatalogDrawer provider={drawer} can={canManage(drawer)} onClose={() => setDrawer(null)} />}
      {policyOpen && policy.data && <PolicyDialog policy={policy.data} onClose={() => setPolicyOpen(false)} />}
    </div>
  );
}
