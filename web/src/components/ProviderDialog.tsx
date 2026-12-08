import { useQuery } from "@tanstack/react-query";
import { CircleCheck, CircleX, PlugZap } from "lucide-react";
import { useState } from "react";
import { AREA_NAMES, AREAS, authName, type ConnectionTest, KIND_LABEL, type ModelProvider, models, PROVIDER_PRESETS, type ProviderKind, type ProviderScope, targetLabel } from "../api/models";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { tr as trStatic, useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { describeCode, messageOf } from "../lib/errors";
import { plural } from "../lib/messages";
import { queryClient } from "../lib/queries";
import { InfoTip } from "./InfoTip";
import { InlineError } from "./QueryState";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "./ui/field";

const headersText = (h?: Record<string, string> | null) =>
  Object.entries(h ?? {})
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");

function parseHeaders(text: string): Record<string, string> | null {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const at = line.indexOf(":");
    if (at < 1) return null;
    out[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return out;
}

const sameHeaders = (a?: Record<string, string> | null, b?: Record<string, string> | null) => headersText(a) === headersText(b);

/** The preset that matches a saved provider (kind + base URL), else the first of its kind. */
const presetOf = (p?: ModelProvider) =>
  p ? (PROVIDER_PRESETS.find((x) => x.kind === p.kind && x.base_url !== "https://" && p.base_url.startsWith(x.base_url)) ?? PROVIDER_PRESETS.find((x) => x.kind === p.kind)) : PROVIDER_PRESETS[0];

const testText = (t: ConnectionTest) =>
  t.ok
    ? trStatic(
        `Connected${t.models != null ? `: ${plural(t.models, "model", "models")} returned by the provider` : ""}.`,
        `Conectou${t.models != null ? `: ${plural(t.models, "modelo", "modelos")} na lista do provedor` : ""}.`,
      )
    : trStatic(
        `Connection failed: ${(t.error && (describeCode(t.error) ?? t.error)) || "no details"}`,
        `Não conectou: ${(t.error && (describeCode(t.error) ?? t.error)) || "sem detalhe"}`,
      );

/**
 * Add (or edit) a model provider in a native dialog: preset, base URL (prefilled, editable), key
 * (password; never shown back), scope by permission and a connection test. The test runs against
 * the saved provider, so testing a new one saves it first and the dialog stays open.
 */
export function ProviderDialog({ provider, fixedScope, onClose, onSaved }: { provider?: ModelProvider; fixedScope?: ProviderScope; onClose: () => void; onSaved?: (p: ModelProvider) => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { me, managedTeams } = useSession();
  const policy = useQuery({ queryKey: ["models", "policy"], queryFn: ({ signal }) => models.policy(signal), retry: false, staleTime: 60_000 });
  const [current, setCurrent] = useState<ModelProvider | undefined>(provider);
  const [presetId, setPresetId] = useState(presetOf(provider)?.id ?? "compatible");
  const [name, setName] = useState(provider?.name ?? PROVIDER_PRESETS[0]?.label ?? "");
  const [baseUrl, setBaseUrl] = useState(provider?.base_url ?? PROVIDER_PRESETS[0]?.base_url ?? "https://");
  const [key, setKey] = useState("");
  const [headers, setHeaders] = useState(headersText(provider?.headers_extra));
  const [active, setActive] = useState(provider?.status !== "disabled");
  const [scope, setScope] = useState<ProviderScope>(provider?.scope ?? fixedScope ?? "personal");
  const [team, setTeam] = useState(provider?.team_id ? String(provider.team_id) : managedTeams.length === 1 ? String(managedTeams[0]?.id) : "");
  // Team and organization providers may use the organization's keyless connection instead of a key.
  const [mode, setMode] = useState<"key" | "connection">(provider?.connection_id ? "connection" : "key");
  const [connectionId, setConnectionId] = useState(provider?.connection_id ? String(provider.connection_id) : "");
  const [targetId, setTargetId] = useState(provider?.target?.workspace_id ?? provider?.target?.service_account_id ?? "");
  const connections = useQuery({
    queryKey: ["models", "connections"],
    queryFn: ({ signal }) => models.connections(signal),
    enabled: me.admin || managedTeams.length > 0,
    retry: false,
    staleTime: 60_000,
  });
  const activeConnections = (connections.data ?? []).filter((c) => c.status === "active");
  const [test, setTest] = useState<ConnectionTest | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const preset = PROVIDER_PRESETS.find((p) => p.id === presetId);
  const kind = (current?.kind ?? preset?.kind ?? "openai_compatible") as ProviderKind;
  const urlOk = /^https:\/\/[^\s/<>]+/i.test(baseUrl.trim()) && !baseUrl.includes("<");
  const parsedHeaders = parseHeaders(headers);
  const editing = Boolean(current);
  const keyless = mode === "connection" && scope !== "personal";
  const connection = activeConnections.find((c) => String(c.id) === connectionId) ?? (connections.data ?? []).find((c) => String(c.id) === connectionId);
  const targetOk = !targetId.trim() || /^[A-Za-z0-9_.:-]{1,120}$/.test(targetId.trim());
  // Some OpenAI-compatible endpoints (internal proxies) take no key; every other kind needs one.
  const needsKey = !editing && !keyless && presetId !== "compatible";
  const valid =
    Boolean(name.trim()) &&
    (keyless ? Boolean(connectionId) && targetOk : urlOk && parsedHeaders !== null && (!needsKey || key)) &&
    (editing || scope !== "team" || team);
  const target = () => {
    const id = targetId.trim();
    if (!id || !connection) return {};
    return connection.kind === "openai_wif" ? { service_account_id: id } : { workspace_id: id };
  };

  const pick = (id: string) => {
    const p = PROVIDER_PRESETS.find((x) => x.id === id);
    if (!p) return;
    setPresetId(id);
    setTest(null);
    setBaseUrl(p.base_url);
    setHeaders(headersText(p.headers));
    if (!name.trim() || PROVIDER_PRESETS.some((x) => x.label === name)) setName(p.label);
  };

  const scopeAllowedIn = (s: ProviderScope) => (policy.data ? AREAS.filter((area) => policy.data.areas[area]?.includes(s)).map((area) => AREA_NAMES[area]) : null);

  /** Create, or patch what changed and set a typed key; returns the saved provider. */
  const persist = async (): Promise<ModelProvider> => {
    const headersExtra = parsedHeaders ?? {};
    if (!current && keyless) {
      const created = await models.createProvider({
        scope,
        ...(scope === "team" ? { team_id: Number(team) || team } : {}),
        name: name.trim(),
        connection_id: Number(connectionId),
        target: target(),
      });
      setCurrent(created);
      return created;
    }
    if (!current) {
      const created = await models.createProvider({
        scope,
        ...(scope === "team" ? { team_id: Number(team) || team } : {}),
        name: name.trim(),
        kind,
        base_url: baseUrl.trim(),
        ...(key ? { credential: key } : {}),
        headers_extra: headersExtra,
      });
      setKey("");
      setCurrent(created);
      return created;
    }
    let next = current;
    const patch: Parameters<typeof models.patchProvider>[2] = {};
    if (name.trim() !== current.name) patch.name = name.trim();
    if (current.connection_id) {
      const next = target();
      if (JSON.stringify(next) !== JSON.stringify(current.target ?? {})) patch.target = next;
    } else {
      if (baseUrl.trim() !== current.base_url) patch.base_url = baseUrl.trim();
      if (!sameHeaders(headersExtra, current.headers_extra)) patch.headers_extra = headersExtra;
    }
    if (active !== (current.status !== "disabled")) patch.status = active ? "active" : "disabled";
    if (Object.keys(patch).length) next = await models.patchProvider(current.id, current.version, patch);
    if (key) {
      next = (await models.putCredential(current.id, key)) ?? { ...next, has_credential: true };
      setKey("");
    }
    setCurrent(next);
    return next;
  };

  const runTest = async () => {
    setTouched(true);
    if (!valid) return;
    setTesting(true);
    setTest(null);
    setError(null);
    let saved: ModelProvider;
    try {
      saved = await persist();
      void queryClient.invalidateQueries({ queryKey: ["models"] });
    } catch (err) {
      setError(err);
      setTesting(false);
      return;
    }
    try {
      setTest(await models.test(saved.id));
    } catch (err) {
      setTest({ ok: false, error: messageOf(err) });
    } finally {
      setTesting(false);
    }
  };

  const save = async () => {
    setTouched(true);
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      const created = !current;
      const saved = await persist();
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      toast.success(
        created
          ? tr(`${saved.name} added. The model catalog will sync shortly.`, `${saved.name} adicionado. O catálogo de modelos chega em instantes.`)
          : tr("Provider saved.", "Provedor salvo."),
      );
      onSaved?.(saved);
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  const removeKey = async () => {
    if (!current) return;
    setBusy(true);
    setError(null);
    try {
      setCurrent((await models.deleteCredential(current.id)) ?? { ...current, has_credential: false });
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      toast.success(tr("Key removed.", "Chave removida."));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const scopeCard = (value: ProviderScope, title: string, text: string, disabled: boolean) => {
    const areas = scopeAllowedIn(value);
    return (
      <label className={cn("flex cursor-pointer gap-2 rounded-lg border p-3 text-[13px]", scope === value ? "border-primary bg-primary-soft/50" : "border-border-soft hover:bg-hover", disabled && "cursor-not-allowed opacity-50 hover:bg-transparent")}>
        <input type="radio" name="provider-scope" className="mt-0.5 accent-primary" checked={scope === value} disabled={disabled} onChange={() => setScope(value)} />
        <span>
          <span className="block font-bold">{title}</span>
          <span className="block text-xs text-muted">{text}</span>
          {areas && (
            <span className="mt-1 block text-xs text-subtle">
              {tr("Policy: ", "Política: ")}
              {areas.length ? tr(`allowed in ${areas.join(", ").toLowerCase()}`, `vale em ${areas.join(", ").toLowerCase()}`) : tr("no areas allow this currently", "nenhuma área aceita hoje")}
            </span>
          )}
        </span>
      </label>
    );
  };

  return (
    <Dialog
      open
      size="lg"
      title={provider ? tr(`Edit ${provider.name}`, `Editar ${provider.name}`) : tr("Add model provider", "Adicionar provedor de modelo")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={() => void runTest()} busy={testing} disabled={busy} icon={<PlugZap className="size-4" aria-hidden="true" />} className="mr-auto">
            {tr("Test connection", "Testar conexão")}
          </Button>
          <Button onClick={onClose} disabled={busy || testing}>
            {current && !provider ? t("common.close") : t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={testing}>
            {editing ? t("common.save") : tr("Add provider", "Adicionar provedor")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {!editing && scope !== "personal" && activeConnections.length > 0 && (
          <fieldset>
            <legend className="pb-1 text-[13px] font-bold">
              {tr("Authentication", "Autenticação")}{" "}
              <InfoTip label={tr("About keyless connections", "Sobre conexões sem chave")}>
                {tr(
                  "The organization's connection proves who KubbiAI is to the vendor with the cluster's identity. No key is stored; each team uses its own workspace or service account.",
                  "A conexão da organização prova quem é o KubbiAI ao fornecedor com a identidade do cluster. Nenhuma chave fica guardada; cada time usa o próprio workspace ou service account.",
                )}
              </InfoTip>
            </legend>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {(["key", "connection"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={mode === value}
                  onClick={() => setMode(value)}
                  className={cn("rounded-lg border px-3 py-2 text-left text-[13px]", mode === value ? "border-primary bg-primary-soft/50 font-bold" : "border-border-soft hover:bg-hover")}
                >
                  {value === "key" ? tr("API key", "Chave de API") : tr("Organization connection, no key", "Conexão da organização, sem chave")}
                </button>
              ))}
            </div>
          </fieldset>
        )}
        {editing ? (
          <p className="text-[13px] text-muted">
            {tr("Type: ", "Tipo: ")}
            <span className="font-semibold text-fg">{KIND_LABEL(kind, baseUrl)}</span>
            {current?.auth && current.auth !== "api_key" && <span> · {authName(current.auth)}</span>}
            {current && !provider && <span> · {tr("already saved", "já salvo")}</span>}
          </p>
        ) : keyless ? null : (
          <fieldset>
            <legend className="pb-1 text-[13px] font-bold">{tr("Type", "Tipo")}</legend>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
              {PROVIDER_PRESETS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  aria-pressed={presetId === p.id}
                  onClick={() => pick(p.id)}
                  className={cn("rounded-lg border px-3 py-2 text-left text-[13px]", presetId === p.id ? "border-primary bg-primary-soft/50 font-bold" : "border-border-soft hover:bg-hover")}
                >
                  {p.label}
                </button>
              ))}
            </div>
            {preset && <p className="pt-1 text-xs text-muted">{preset.hint}</p>}
          </fieldset>
        )}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label={tr("Name", "Nome")} error={touched && !name.trim() ? tr("Enter a name.", "Dê um nome.") : null}>
            {(control) => <Input {...control} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />}
          </Field>
          {keyless || current?.connection_id ? (
            <>
              <Field label={tr("Connection", "Conexão")} error={touched && !connectionId ? tr("Choose a connection.", "Escolha a conexão.") : null}>
                {(control) => (
                  <Select {...control} value={connectionId} disabled={editing} onChange={(e) => setConnectionId(e.target.value)}>
                    <option value="">{tr("Choose…", "Escolha…")}</option>
                    {(connections.data ?? []).map((c) => (
                      <option key={String(c.id)} value={String(c.id)}>
                        {c.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field
                className="sm:col-span-2"
                label={connection ? targetLabel(connection.kind) : tr("Target", "Alvo")}
                optional
                hint={connection?.kind === "openai_wif" ? tr("The team's project service account.", "A service account do projeto do time.") : tr("The team's workspace, e.g. wrkspc_…", "O workspace do time, ex.: wrkspc_…")}
                error={!targetOk ? tr("Letters, digits and _ . : - only.", "Só letras, números e _ . : -.") : null}
              >
                {(control) => <Input {...control} mono value={targetId} maxLength={120} onChange={(e) => setTargetId(e.target.value)} />}
              </Field>
            </>
          ) : (
          <>
          <Field label={tr("Base URL", "URL base")} hint={tr("API root, HTTPS only.", "Raiz da API, só HTTPS.")} error={touched && !urlOk ? tr("Enter a full HTTPS URL.", "Use uma URL HTTPS completa.") : null}>
            {(control) => <Input {...control} mono value={baseUrl} maxLength={300} onChange={(e) => setBaseUrl(e.target.value)} />}
          </Field>
          <Field
            className="sm:col-span-2"
            label={tr("API key", "Chave")}
            optional={!needsKey}
            hint={current?.has_credential ? tr("Already configured. Leave blank to keep.", "Já configurada. Deixe em branco para manter.") : tr("Stored encrypted and never returned to the browser.", "Fica cifrada e nunca volta ao navegador.")}
            error={touched && needsKey && !key ? tr("Enter the provider API key.", "Informe a chave do provedor.") : null}
          >
            {(control) => (
              <div className="flex items-center gap-2">
                <Input {...control} type="password" mono autoComplete="new-password" spellCheck={false} value={key} maxLength={4000} placeholder={current?.has_credential ? tr("•••••••• (configured)", "•••••••• (configurada)") : ""} onChange={(e) => setKey(e.target.value)} />
                {current?.has_credential && (
                  <Button size="sm" variant="ghost" disabled={busy || testing} onClick={() => void removeKey()}>
                    {tr("Remove key", "Remover chave")}
                  </Button>
                )}
              </div>
            )}
          </Field>
          <Field className="sm:col-span-2" label={tr("Extra headers", "Cabeçalhos extras")} optional hint={tr("One per line, Name: value. Non-secret only.", "Um por linha, Nome: valor. Nada secreto.")} error={parsedHeaders === null ? tr("Use Name: value on each line.", "Use Nome: valor em cada linha.") : null}>
            {(control) => <Textarea {...control} mono rows={2} value={headers} onChange={(e) => setHeaders(e.target.value)} />}
          </Field>
          </>
          )}
          {provider && (
            <div className="sm:col-span-2">
              <Switch checked={active} onChange={setActive} label={tr("Provider enabled", "Provedor ligado")} showLabel />
            </div>
          )}
        </div>
        {!editing && !fixedScope && (
          <fieldset>
            <legend className="pb-1 text-[13px] font-bold">{tr("Who can use it", "Quem usa")}</legend>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              {scopeCard("personal", tr("Personal", "Pessoal"), tr("Only runs you trigger.", "Só nas execuções que você dispara."), false)}
              {scopeCard("team", tr("Team", "Time"), managedTeams.length ? tr("Team agents and members. Tech leads only.", "Agentes e pessoas do time. Só o tech lead adiciona.") : tr("Only the team tech lead can add.", "Só o tech lead do time adiciona."), !managedTeams.length)}
              {scopeCard("organization", tr("Organization", "Organização"), me.admin ? tr("Everyone. Admins only.", "Todos. Só admin adiciona.") : tr("Admins only.", "Só o admin adiciona."), !me.admin)}
            </div>
            {scope === "team" && managedTeams.length > 0 && (
              <div className="pt-2">
                <Field label={tr("Team", "Time")} error={touched && !team ? tr("Select a team.", "Escolha o time.") : null}>
                  {(control) => (
                    <Select {...control} value={team} onChange={(e) => setTeam(e.target.value)}>
                      <option value="">{tr("Choose…", "Escolha…")}</option>
                      {managedTeams.map((teamItem) => (
                        <option key={String(teamItem.id)} value={String(teamItem.id)}>
                          {teamItem.name}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
              </div>
            )}
          </fieldset>
        )}
        {fixedScope === "personal" && !editing && (
          <p className="rounded-md bg-gray-soft px-3 py-2 text-xs text-muted">
            {tr("Personal provider: only for runs you trigger", "Provedor pessoal: só nos runs que você dispara")}
            {(() => {
              const areas = scopeAllowedIn("personal");
              return areas ? ` (${tr("currently", "hoje")}: ${areas.join(", ").toLowerCase() || tr("no areas", "nenhuma área")})` : "";
            })()}
            .{" "}
            <InfoTip label={tr("About personal providers", "Sobre o provedor pessoal")}>
              {tr("Applies wherever policy allows. SOC investigations typically require an organization provider.", "Vale onde a política permite. A investigação SOC costuma exigir provedor da organização.")}
            </InfoTip>
          </p>
        )}
        {test && (
          <p role="status" className={cn("flex items-start gap-2 rounded-md px-3 py-2 text-[13px]", test.ok ? "bg-green-soft text-green-fg" : "bg-critical-soft text-critical-fg")}>
            {test.ok ? <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> : <CircleX className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
            {testText(test)}
          </p>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
