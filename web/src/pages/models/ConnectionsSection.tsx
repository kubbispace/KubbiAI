// Keyless model connections (docs/model-credentials.md): the admin registers how KubbiAI proves who
// it is to a vendor with the cluster's identity. The screen gives what to copy to the vendor's
// console (issuer, subject, audience, the key set in the vendor's format) and tests the exchange.
import { useQuery } from "@tanstack/react-query";
import { CircleCheck, CircleX, Copy, KeyRound, Pencil, PlugZap, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { type ConnectionKind, connectionKindName, type IdentitySetup, type ModelConnection, models, targetLabel } from "../../api/models";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Textarea } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { describeCode, messageOf } from "../../lib/errors";
import { formatRelative } from "../../lib/format";
import { queryClient } from "../../lib/queries";

const refresh = () => void queryClient.invalidateQueries({ queryKey: ["models"] });

function CopyLine({ label, value }: { label: string; value: string | null | undefined }) {
  const { tr } = useI18n();
  const toast = useToast();
  return (
    <div className="flex items-center gap-2 text-xs">
      <span className="w-20 shrink-0 font-bold text-muted">{label}</span>
      <code className="min-w-0 flex-1 truncate rounded bg-gray-soft px-2 py-1 font-mono">{value || "—"}</code>
      {value && (
        <IconButton label={tr(`Copy ${label}`, `Copiar ${label}`)} onClick={() => void navigator.clipboard?.writeText(value).then(() => toast.success(tr("Copied.", "Copiado.")))}>
          <Copy className="size-3.5" aria-hidden="true" />
        </IconButton>
      )}
    </div>
  );
}

/** What the admin copies to the vendor's console, from the gateway's own token for that vendor. */
function SetupBox({ kind, setup }: { kind: ConnectionKind; setup?: IdentitySetup }) {
  const { tr } = useI18n();
  if (!setup?.configured) {
    return (
      <p className="rounded-md bg-yellow-soft px-3 py-2 text-xs text-yellow-fg">
        {tr("This gateway has no identity token for this vendor. Enable it in the Helm values (modelIdentity).", "Este gateway não tem token de identidade para este fornecedor. Ligue em modelIdentity nos valores do Helm.")}
      </p>
    );
  }
  return (
    <div className="space-y-1.5 rounded-md border border-border-soft p-3">
      <p className="flex items-center gap-1 pb-1 text-xs font-bold">
        {tr("In the vendor's console", "No console do fornecedor")}
        <InfoTip label={tr("About the vendor setup", "Sobre a configuração no fornecedor")}>
          {kind === "anthropic_wif"
            ? tr(
                "Claude Console › Workload identity: add the issuer with the key set below, a rule matching this subject and audience, scope workspace:inference, and a service account that is a member of each team's workspace. Turn off the single-use JWT check if several teams share the rule.",
                "Claude Console › Workload identity: cadastre o emissor com o conjunto de chaves abaixo, uma regra para este subject e público, escopo workspace:inference e uma service account membro do workspace de cada time. Desligue a checagem de JWT de uso único se vários times dividirem a regra.",
              )
            : tr(
                "OpenAI dashboard › Workload identity: add the cluster as an identity provider with the key set below and map this subject to each team's project service account.",
                "Painel da OpenAI › Workload identity: cadastre o cluster como provedor de identidade com o conjunto de chaves abaixo e mapeie este subject para a service account do projeto de cada time.",
              )}
        </InfoTip>
      </p>
      <CopyLine label={tr("Issuer", "Emissor")} value={setup.issuer} />
      <CopyLine label="Subject" value={setup.subject} />
      <CopyLine label={tr("Audience", "Público")} value={setup.audience?.[0] ?? setup.default_audience} />
      <CopyLine label={tr("Key set", "Chaves")} value="kubectl get --raw /openid/v1/jwks" />
    </div>
  );
}

function ConnectionDialog({ connection, setup, onClose }: { connection?: ModelConnection; setup?: Record<ConnectionKind, IdentitySetup>; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [kind, setKind] = useState<ConnectionKind>(connection?.kind ?? "anthropic_wif");
  const [name, setName] = useState(connection?.name ?? "");
  const [org, setOrg] = useState(connection?.config?.organization_id ?? "");
  const [rule, setRule] = useState(connection?.config?.federation_rule_id ?? "");
  const [account, setAccount] = useState(connection?.config?.service_account_id ?? "");
  const [idp, setIdp] = useState(connection?.config?.identity_provider_id ?? "");
  const [audience, setAudience] = useState(connection?.audience ?? "");
  const [jwks, setJwks] = useState("");
  const [document, setDocument] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const anthropic = kind === "anthropic_wif";
  const valid = Boolean(name.trim()) && (anthropic ? Boolean(org.trim() && rule.trim()) : Boolean(idp.trim() && account.trim()));

  const save = async () => {
    setTouched(true);
    if (!valid) return;
    setBusy(true);
    setError(null);
    const config = anthropic
      ? { organization_id: org.trim(), federation_rule_id: rule.trim(), ...(account.trim() ? { service_account_id: account.trim() } : {}) }
      : { identity_provider_id: idp.trim(), service_account_id: account.trim() };
    try {
      const saved = connection
        ? await models.patchConnection(connection.id, connection.version, { name: name.trim(), config, ...(audience.trim() ? { audience: audience.trim() } : {}) })
        : await models.createConnection({ name: name.trim(), kind, config, ...(audience.trim() ? { audience: audience.trim() } : {}) });
      if (jwks.trim()) setDocument((await models.putKeys(saved.id, jwks.trim())).document);
      refresh();
      toast.success(tr("Connection saved.", "Conexão salva."));
      if (!jwks.trim()) onClose();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      size="lg"
      title={connection ? tr(`Edit ${connection.name}`, `Editar ${connection.name}`) : tr("New connection", "Nova conexão")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {document ? t("common.close") : t("common.cancel")}
          </Button>
          {!document && (
            <Button type="submit" variant="solid" busy={busy}>
              {t("common.save")}
            </Button>
          )}
        </>
      }
    >
      <div className="space-y-4">
        {!connection && (
          <div className="grid grid-cols-2 gap-1.5">
            {(["anthropic_wif", "openai_wif"] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={kind === value}
                onClick={() => setKind(value)}
                className={cn("rounded-lg border px-3 py-2 text-left text-[13px]", kind === value ? "border-primary bg-primary-soft/50 font-bold" : "border-border-soft hover:bg-hover")}
              >
                {connectionKindName(value)}
              </button>
            ))}
          </div>
        )}
        <SetupBox kind={kind} setup={setup?.[kind]} />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field className="sm:col-span-2" label={tr("Name", "Nome")} error={touched && !name.trim() ? tr("Enter a name.", "Dê um nome.") : null}>
            {(control) => <Input {...control} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />}
          </Field>
          {anthropic ? (
            <>
              <Field label={tr("Organization ID", "ID da organização")} error={touched && !org.trim() ? tr("Required.", "Obrigatório.") : null}>
                {(control) => <Input {...control} mono value={org} maxLength={120} onChange={(e) => setOrg(e.target.value)} />}
              </Field>
              <Field label={tr("Federation rule ID", "ID da regra")} hint="fdrl_…" error={touched && !rule.trim() ? tr("Required.", "Obrigatório.") : null}>
                {(control) => <Input {...control} mono value={rule} maxLength={120} onChange={(e) => setRule(e.target.value)} />}
              </Field>
              <Field label={tr("Service account ID", "ID da service account")} optional hint="svac_…">
                {(control) => <Input {...control} mono value={account} maxLength={120} onChange={(e) => setAccount(e.target.value)} />}
              </Field>
            </>
          ) : (
            <>
              <Field label={tr("Identity provider ID", "ID do provedor de identidade")} error={touched && !idp.trim() ? tr("Required.", "Obrigatório.") : null}>
                {(control) => <Input {...control} mono value={idp} maxLength={120} onChange={(e) => setIdp(e.target.value)} />}
              </Field>
              <Field label={tr("Default service account ID", "ID da service account padrão")} error={touched && !account.trim() ? tr("Required.", "Obrigatório.") : null}>
                {(control) => <Input {...control} mono value={account} maxLength={120} onChange={(e) => setAccount(e.target.value)} />}
              </Field>
            </>
          )}
          <Field label={tr("Audience", "Público")} optional hint={setup?.[kind]?.default_audience}>
            {(control) => <Input {...control} mono value={audience} maxLength={300} onChange={(e) => setAudience(e.target.value)} />}
          </Field>
          <Field
            className="sm:col-span-2"
            label={tr("Cluster key set", "Chaves do cluster")}
            optional
            hint={tr("Paste the output of the kubectl command. You get it back in the vendor's format.", "Cole a saída do comando kubectl. Volta no formato do fornecedor.")}
          >
            {(control) => <Textarea {...control} mono rows={3} value={jwks} onChange={(e) => setJwks(e.target.value)} />}
          </Field>
        </div>
        {document && (
          <div className="space-y-1">
            <CopyLine label={tr("For vendor", "Para o fornecedor")} value={document} />
            <pre className="max-h-48 overflow-auto rounded-md bg-gray-soft p-2 font-mono text-xs">{document}</pre>
          </div>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function TestDialog({ connection, onClose }: { connection: ModelConnection; onClose: () => void }) {
  const { t, tr } = useI18n();
  const [target, setTarget] = useState("");
  const [result, setResult] = useState<{ ok: boolean; error: string | null; expires_in: number | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      const id = target.trim();
      const shaped = id ? (connection.kind === "openai_wif" ? { service_account_id: id } : { workspace_id: id }) : undefined;
      setResult(await models.testConnection(connection.id, shaped));
      refresh();
    } catch (err) {
      setResult({ ok: false, error: messageOf(err), expires_in: null });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr(`Test ${connection.name}`, `Testar ${connection.name}`)}
      onClose={onClose}
      onSubmit={() => void run()}
      footer={
        <>
          <Button onClick={onClose}>{t("common.close")}</Button>
          <Button type="submit" variant="solid" busy={busy} icon={<PlugZap className="size-4" aria-hidden="true" />}>
            {tr("Exchange a token", "Trocar um token")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={targetLabel(connection.kind)} optional>
          {(control) => <Input {...control} mono value={target} maxLength={120} onChange={(e) => setTarget(e.target.value)} />}
        </Field>
        {result && (
          <p role="status" className={cn("flex items-start gap-2 rounded-md px-3 py-2 text-[13px]", result.ok ? "bg-green-soft text-green-fg" : "bg-critical-soft text-critical-fg")}>
            {result.ok ? <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> : <CircleX className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
            {result.ok
              ? tr(`Token received, valid for ${Math.round((result.expires_in ?? 0) / 60)} min.`, `Token recebido, válido por ${Math.round((result.expires_in ?? 0) / 60)} min.`)
              : tr(`Refused: ${(result.error && (describeCode(result.error) ?? result.error)) || "no details"}. See the vendor's authentication history.`, `Recusado: ${(result.error && (describeCode(result.error) ?? result.error)) || "sem detalhe"}. Veja o histórico de autenticação no fornecedor.`)}
          </p>
        )}
      </div>
    </Dialog>
  );
}

type Dialogs = { kind: "edit"; connection?: ModelConnection } | { kind: "test"; connection: ModelConnection } | null;

export function ConnectionsSection() {
  const { tr } = useI18n();
  const toast = useToast();
  const list = useQuery({ queryKey: ["models", "connections"], queryFn: ({ signal }) => models.connections(signal), retry: false });
  const setup = useQuery({ queryKey: ["models", "identity"], queryFn: ({ signal }) => models.identity(signal), retry: false, staleTime: 60_000 });
  const [dialog, setDialog] = useState<Dialogs>(null);
  const remove = async (connection: ModelConnection) => {
    try {
      await models.deleteConnection(connection.id);
      refresh();
      toast.success(tr("Connection removed.", "Conexão removida."));
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  return (
    <section className="space-y-2">
      <div className="flex items-center gap-2">
        <h3 className="flex items-center gap-1 text-sm font-extrabold">
          {tr("Keyless connections", "Conexões sem chave")}
          <InfoTip label={tr("About keyless connections", "Sobre conexões sem chave")}>
            {tr("The cluster's identity is exchanged for short-lived vendor tokens. Nothing secret is stored.", "A identidade do cluster é trocada por tokens curtos do fornecedor. Nada secreto fica guardado.")}
          </InfoTip>
        </h3>
        <Button size="sm" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setDialog({ kind: "edit" })}>
          {tr("New connection", "Nova conexão")}
        </Button>
      </div>
      {list.data === undefined ? (
        list.error ? <ErrorBox error={list.error} /> : <LoadingRows rows={2} />
      ) : list.data.length === 0 ? (
        <EmptyState icon={<KeyRound className="size-5" />} title={tr("No connections", "Nenhuma conexão")} message={tr("Connect Anthropic or OpenAI without storing keys.", "Conecte Anthropic ou OpenAI sem guardar chaves.")} />
      ) : (
        <div className="overflow-hidden rounded-lg border border-border-soft">
          {list.data.map((c) => (
            <div key={String(c.id)} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-soft/70 px-3 py-2 text-[13px] last:border-b-0">
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="truncate font-bold">{c.name}</span>
                  {c.status === "disabled" && <Badge tone="gray">{tr("disabled", "desligada")}</Badge>}
                  {c.last_error ? (
                    <Badge tone="critical" title={describeCode(c.last_error) ?? c.last_error}>
                      {tr("exchange failing", "troca falhando")}
                    </Badge>
                  ) : c.last_ok_at ? (
                    <Badge tone="green">{tr("healthy", "funcionando")}</Badge>
                  ) : null}
                  {c.key_changed && <Badge tone="yellow">{tr("cluster key changed", "chave do cluster mudou")}</Badge>}
                </span>
                <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                  <span>{connectionKindName(c.kind)}</span>
                  <span>· {tr(`${c.providers ?? 0} providers`, `${c.providers ?? 0} provedores`)}</span>
                  {c.last_ok_at && <span>· {tr("last token", "último token")} {formatRelative(c.last_ok_at)}</span>}
                </span>
              </span>
              <IconButton label={tr(`Test ${c.name}`, `Testar ${c.name}`)} onClick={() => setDialog({ kind: "test", connection: c })}>
                <PlugZap className="size-3.5" aria-hidden="true" />
              </IconButton>
              <IconButton label={tr(`Edit ${c.name}`, `Editar ${c.name}`)} onClick={() => setDialog({ kind: "edit", connection: c })}>
                <Pencil className="size-3.5" aria-hidden="true" />
              </IconButton>
              {!c.providers && (
                <IconButton label={tr(`Remove ${c.name}`, `Remover ${c.name}`)} onClick={() => void remove(c)}>
                  <Trash2 className="size-3.5" aria-hidden="true" />
                </IconButton>
              )}
            </div>
          ))}
        </div>
      )}
      {dialog?.kind === "edit" && <ConnectionDialog connection={dialog.connection} setup={setup.data} onClose={() => setDialog(null)} />}
      {dialog?.kind === "test" && <TestDialog connection={dialog.connection} onClose={() => setDialog(null)} />}
    </section>
  );
}
