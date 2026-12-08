import { RelativeTime } from "../components/RelativeTime";
import { Check, ChevronRight, KeyRound, Pencil, RefreshCw, Send, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/platform";
import type { Connector, ConnectorCall, OperationParameter } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { InfoTip } from "../components/InfoTip";
import { KeyDialog } from "../components/KeyDialog";
import { Dialog } from "../components/ui/dialog";
import { Markdown } from "../components/Markdown";
import { PageHeader, Panel } from "../components/PageHeader";
import { ErrorBox, InlineError, LoadingRows } from "../components/QueryState";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Field, Input, Select, Textarea } from "../components/ui/field";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { ApiError, messageOf } from "../lib/errors";
import { formatRelative, pretty } from "../lib/format";
import { AUTH_SCHEMES, callStatus } from "../lib/labels";
import { keys, queryClient, useCalls, useConnector } from "../lib/queries";
import { useTitle } from "../lib/useTitle";

function Method({ method }: { method: string }) {
  const m = method.toUpperCase();
  return (
    <span className={cn("inline-block w-14 rounded px-1 text-center font-mono text-xs font-medium", m === "GET" || m === "HEAD" || m === "READ" ? "bg-primary-soft text-primary-fg" : m === "DELETE" ? "bg-critical-soft text-critical-fg" : "bg-yellow-soft text-yellow-fg")}>
      {m}
    </span>
  );
}

const paramKey = (p: OperationParameter) => `${p.in}:${p.name}`;

function coerceMcpValue(param: OperationParameter, raw: string): unknown {
  if (param.type === "integer") {
    const parsed = Number.parseInt(raw, 10);
    if (!Number.isFinite(parsed) || String(parsed) !== raw.trim()) throw new Error(`Invalid integer for ${param.name}`);
    return parsed;
  }
  if (param.type === "number") {
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) throw new Error(`Invalid number for ${param.name}`);
    return parsed;
  }
  if (param.type === "boolean") return raw === "true";
  return raw;
}

function TestCall({ connector }: { connector: Connector }) {
  const { tr } = useI18n();
  const isMcp = connector.kind === "mcp";
  const operations = connector.operations ?? [];
  const [selectedId, setSelectedId] = useState(operations[0]?.operation_id ?? "");
  const operationId = operations.some((op) => op.operation_id === selectedId) ? selectedId : (operations[0]?.operation_id ?? "");
  const [values, setValues] = useState<Record<string, string>>({});
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<ConnectorCall | null>(null);
  const operation = operations.find((op) => op.operation_id === operationId);
  const openApiParams = (operation?.parameters ?? []).filter((p) => p.in === "path" || p.in === "query");
  const mcpParams = isMcp ? (operation?.parameters ?? []) : [];
  const mcpScalarOnly = isMcp && mcpParams.length > 0 && mcpParams.every((p) => !p.type || ["string", "integer", "number", "boolean"].includes(p.type));
  const hasBody = isMcp ? !mcpScalarOnly : operation?.body === "optional" || operation?.body === "required";
  const isWrite = operation
    ? operation.read_only !== undefined
      ? !operation.read_only
      : !["GET", "HEAD", "READ"].includes(operation.method.toUpperCase())
    : false;

  if (!operations.length) {
    return (
      <p className="text-[13px] text-subtle">
        {isMcp
          ? tr("No MCP tools discovered yet. Configure your key and click Sync MCP tools.", "Nenhuma ferramenta MCP descoberta ainda. Configure sua chave e clique em Sincronizar ferramentas MCP.")
          : tr("This specification has no operations.", "A especificação não tem operações.")}
      </p>
    );
  }

  const submit = async () => {
    if (!operation) return;
    setError(null);
    setResult(null);
    if (isMcp) {
      let args: Record<string, unknown> = {};
      if (mcpScalarOnly) {
        const missing = mcpParams.filter((p) => p.required && !values[paramKey(p)]?.trim());
        if (missing.length) return setError(new Error(tr(`Fill in: ${missing.map((p) => p.name).join(", ")}.`, `Preencha: ${missing.map((p) => p.name).join(", ")}.`)));
        try {
          for (const param of mcpParams) {
            const raw = values[paramKey(param)]?.trim();
            if (raw) args[param.name] = coerceMcpValue(param, raw);
          }
        } catch (err) {
          return setError(err);
        }
      } else if (body.trim()) {
        try {
          const parsed = JSON.parse(body);
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
            return setError(new Error(tr("Arguments must be a JSON object.", "Os argumentos precisam ser um objeto JSON.")));
          }
          args = parsed as Record<string, unknown>;
        } catch {
          return setError(new Error(tr("Arguments must be valid JSON.", "Os argumentos precisam ser um JSON válido.")));
        }
      }
      setBusy(true);
      try {
        const call = await api.callConnector(connector.id, {
          operation_id: operation.operation_id,
          arguments: args,
        });
        setResult(call);
        void queryClient.invalidateQueries({ queryKey: keys.calls(connector.id) });
      } catch (err) {
        setError(err);
      } finally {
        setBusy(false);
      }
      return;
    }

    const missing = openApiParams.filter((p) => (p.required || p.in === "path") && !values[paramKey(p)]?.trim());
    if (missing.length) return setError(new Error(tr(`Fill in: ${missing.map((p) => p.name).join(", ")}.`, `Preencha: ${missing.map((p) => p.name).join(", ")}.`)));
    if (operation.body === "required" && !body.trim()) return setError(new Error(tr("This operation requires a JSON body.", "Esta operação exige um corpo JSON.")));
    let parsed: unknown;
    if (hasBody && body.trim()) {
      try {
        parsed = JSON.parse(body);
      } catch {
        return setError(new Error(tr("The body must be valid JSON.", "O corpo precisa ser um JSON válido.")));
      }
    }
    const pick = (where: string) => Object.fromEntries(openApiParams.filter((p) => p.in === where && values[paramKey(p)]?.trim()).map((p) => [p.name, values[paramKey(p)]?.trim() ?? ""]));
    setBusy(true);
    try {
      const pathParams = pick("path");
      const query = pick("query");
      const call = await api.callConnector(connector.id, {
        operation_id: operation.operation_id,
        ...(Object.keys(pathParams).length ? { path_params: pathParams } : {}),
        ...(Object.keys(query).length ? { query } : {}),
        ...(parsed !== undefined ? { body: parsed } : {}),
      });
      setResult(call);
      void queryClient.invalidateQueries({ queryKey: keys.calls(connector.id) });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const formParams = isMcp ? (mcpScalarOnly ? mcpParams : []) : openApiParams;
  const [label, tone] = result ? callStatus(result.status) : ["", "gray"];
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <Field label={isMcp ? tr("MCP tool", "Ferramenta MCP") : tr("Operation", "Operação")}>
        {(control) => (
          <Select
            {...control}
            value={operationId}
            onChange={(e) => {
              setSelectedId(e.target.value);
              setValues({});
              setBody("");
              setResult(null);
              setError(null);
            }}
          >
            {operations.map((op) => (
              <option key={op.operation_id} value={op.operation_id}>
                {isMcp
                  ? `${op.method.toUpperCase()} ${op.operation_id}${op.summary ? ` — ${op.summary}` : ""}`
                  : `${op.method.toUpperCase()} ${op.path} — ${op.summary || op.operation_id}`}
              </option>
            ))}
          </Select>
        )}
      </Field>
      {isWrite && (
        <p className="rounded-md border-l-4 border-yellow bg-yellow-soft px-3 py-2 text-[13px]">
          {isMcp
            ? tr("Write tool: the call stays pending until you approve it on the side.", "Ferramenta de escrita: a chamada fica pendente até você aprovar ao lado.")
            : tr("Write operation: the call stays pending until you approve it on the side.", "Operação de escrita: a chamada fica pendente até você aprovar ao lado.")}
        </p>
      )}
      {formParams.length > 0 && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {formParams.map((param) => (
            <Field
              key={paramKey(param)}
              label={
                isMcp ? (
                  <>
                    {param.name} {param.type && <span className="font-normal text-subtle">({param.type})</span>}
                  </>
                ) : (
                  <>
                    {param.name} <span className="font-normal text-subtle">({param.in === "path" ? tr("path", "caminho") : "query"})</span>
                  </>
                )
              }
              optional={!param.required && param.in !== "path"}
              hint={param.description}
            >
              {(control) =>
                param.enum?.length ? (
                  <Select {...control} value={values[paramKey(param)] ?? ""} onChange={(e) => setValues({ ...values, [paramKey(param)]: e.target.value })}>
                    <option value="">—</option>
                    {param.enum.map((option) => (
                      <option key={String(option)} value={String(option)}>
                        {String(option)}
                      </option>
                    ))}
                  </Select>
                ) : param.type === "boolean" ? (
                  <Select {...control} value={values[paramKey(param)] ?? ""} onChange={(e) => setValues({ ...values, [paramKey(param)]: e.target.value })}>
                    <option value="">—</option>
                    <option value="true">true</option>
                    <option value="false">false</option>
                  </Select>
                ) : (
                  <Input {...control} mono value={values[paramKey(param)] ?? ""} placeholder={param.type ?? undefined} onChange={(e) => setValues({ ...values, [paramKey(param)]: e.target.value })} />
                )
              }
            </Field>
          ))}
        </div>
      )}
      {hasBody && (
        <Field label={isMcp ? tr("Arguments (JSON)", "Argumentos (JSON)") : tr("Body (JSON)", "Corpo (JSON)")} optional={operation?.body !== "required"}>
          {(control) => <Textarea {...control} mono rows={5} spellCheck={false} value={body} placeholder="{}" onChange={(e) => setBody(e.target.value)} />}
        </Field>
      )}
      <InlineError error={error} />
      <div className="flex justify-end">
        <Button type="submit" variant="solid" busy={busy} icon={<Send className="size-3.5" aria-hidden="true" />}>
          {isMcp ? tr("Run tool", "Executar ferramenta") : tr("Test call", "Testar chamada")}
        </Button>
      </div>
      {result && (
        <div className="space-y-2 border-t border-border-soft pt-3" aria-live="polite">
          <p className="flex flex-wrap items-center gap-2">
            <Badge tone={tone === "green" ? "green" : tone === "yellow" ? "yellow" : tone === "critical" ? "critical" : "gray"}>{label}</Badge>
            {typeof result.http_status === "number" && <Badge tone="outline" mono>HTTP {result.http_status}</Badge>}
            <span className="font-mono text-xs text-muted">
              {result.method} {result.path}
            </span>
          </p>
          {result.status !== "pending_approval" && result.response != null && <pre className="max-h-80 overflow-auto rounded-md border border-border-soft bg-surface-2 p-3 font-mono text-xs">{pretty(result.response)}</pre>}
        </div>
      )}
    </form>
  );
}

function CredentialRow({ connector, scope, configured, editable }: { connector: Connector; scope: "user" | "team"; configured: boolean; editable: boolean }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const title = scope === "user" ? tr("My key", "Minha chave") : tr("Team key", "Chave do time");
  const remove = async () => {
    if (!window.confirm(tr(`Remove ${title.toLowerCase()} for ${connector.name}?`, `Remover ${title.toLowerCase()} de ${connector.name}?`))) return;
    setBusy(true);
    try {
      await api.deleteCredential(connector.id, scope);
      void queryClient.invalidateQueries({ queryKey: keys.connector(connector.id) });
      void queryClient.invalidateQueries({ queryKey: keys.catalog });
      toast.success(scope === "user" ? tr("My key removed.", "Minha chave removida.") : tr("Team key removed.", "Chave do time removida."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex items-center gap-2 py-1.5">
      <KeyRound className="size-4 text-muted" aria-hidden="true" />
      <span className="flex-1 text-[13px] font-bold">{title}</span>
      {configured ? <Badge tone="green">{tr("configured", "configurada")}</Badge> : <Badge tone="yellow">{tr("not configured", "não configurada")}</Badge>}
      {editable && (
        <>
          <Button size="sm" onClick={() => setEditing(true)}>
            {configured ? tr("Replace", "Substituir") : t("common.add")}
          </Button>
          {configured && (
            <Button size="sm" variant="danger-ghost" busy={busy} onClick={() => void remove()} aria-label={tr(`Remove ${title.toLowerCase()}`, `Remover ${title.toLowerCase()}`)} icon={<Trash2 className="size-3.5" aria-hidden="true" />} />
          )}
        </>
      )}
      {editing && <KeyDialog connector={connector} scope={scope} onClose={() => setEditing(false)} />}
    </div>
  );
}

function CallsList({ calls, me }: { calls: ConnectorCall[]; me: string }) {
  const { tr } = useI18n();
  const { nameOf } = useSession();
  const [open, setOpen] = useState<string | null>(null);
  if (!calls.length) return <p className="py-2 text-[13px] text-subtle">{tr("No calls yet.", "Nenhuma chamada ainda.")}</p>;
  const sorted = [...calls].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  return (
    <ul className="-mx-4 divide-y divide-border-soft">
      {sorted.map((call) => {
        const id = String(call.id);
        const [label, tone] = callStatus(call.status);
        return (
          <li key={id}>
            <button type="button" onClick={() => setOpen(open === id ? null : id)} aria-expanded={open === id} className="flex h-9 w-full items-center gap-2.5 px-4 text-left text-[13px] hover:bg-hover">
              <ChevronRight className={cn("size-3.5 text-subtle transition-transform", open === id && "rotate-90")} aria-hidden="true" />
              <Method method={call.method} />
              <span className="min-w-0 flex-1 truncate font-mono text-xs">{call.path}</span>
              <Badge tone={tone === "green" ? "green" : tone === "yellow" ? "yellow" : tone === "critical" ? "critical" : "gray"}>{label}</Badge>
              {typeof call.http_status === "number" && <span className="font-mono text-xs text-muted">{call.http_status}</span>}
              <span className="hidden w-20 truncate text-right text-xs text-subtle sm:inline">{call.subject === me ? tr("you", "você") : nameOf(call.subject)}</span>
              <RelativeTime value={call.created_at} className="text-right" />
            </button>
            {open === id && (
              <div className="grid grid-cols-1 gap-3 px-4 pb-3 md:grid-cols-2">
                <pre className="max-h-60 overflow-auto rounded-md border border-border-soft bg-surface-2 p-2.5 font-mono text-xs">{pretty(call.request) || "—"}</pre>
                <pre className="max-h-60 overflow-auto rounded-md border border-border-soft bg-surface-2 p-2.5 font-mono text-xs">{pretty(call.response) || "—"}</pre>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function PendingCall({ call, connectorId }: { call: ConnectorCall; connectorId: Connector["id"] }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const decide = async (approve: boolean) => {
    setBusy(approve ? "approve" : "reject");
    try {
      if (approve) await api.approveCall(call.id);
      else await api.rejectCall(call.id);
      toast.success(approve ? tr("Call approved and sent.", "Chamada aprovada e enviada.") : tr("Call rejected.", "Chamada recusada."));
      void queryClient.invalidateQueries({ queryKey: keys.calls(connectorId) });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(null);
    }
  };
  return (
    <li className="space-y-2 rounded-lg border border-yellow-2 bg-yellow-soft p-3">
      <p className="flex items-center gap-2">
        <Method method={call.method} />
        <span className="truncate font-mono text-xs">{call.path}</span>
      </p>
      <p className="text-xs text-muted">
        {call.operation_id} · {formatRelative(call.created_at)}
      </p>
      {call.request != null && <pre className="max-h-40 overflow-auto rounded-md bg-surface p-2 font-mono text-xs">{pretty(call.request)}</pre>}
      <div className="flex gap-2">
        <Button size="sm" variant="solid" busy={busy === "approve"} disabled={busy !== null} onClick={() => void decide(true)} icon={<Check className="size-3.5" aria-hidden="true" />}>
          {t("common.approve")}
        </Button>
        <Button size="sm" variant="danger" busy={busy === "reject"} disabled={busy !== null} onClick={() => void decide(false)} icon={<X className="size-3.5" aria-hidden="true" />}>
          {t("common.reject")}
        </Button>
      </div>
    </li>
  );
}

function EditConnectorDialog({ connector, onClose }: { connector: Connector; onClose: () => void }) {
  const { tr, t } = useI18n();
  const toast = useToast();
  const [name, setName] = useState(connector.name);
  const [baseUrl, setBaseUrl] = useState(connector.base_url);
  const [docs, setDocs] = useState(connector.docs ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const moved = baseUrl.trim() !== connector.base_url;
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.updateConnector(connector.id, { name: name.trim(), base_url: baseUrl.trim(), docs });
      void queryClient.invalidateQueries({ queryKey: keys.connector(connector.id) });
      void queryClient.invalidateQueries({ queryKey: keys.connectors });
      toast.success(moved ? tr("Saved. Add the keys again for the new address.", "Salvo. Cadastre as chaves de novo para o novo endereço.") : tr("Saved.", "Salvo."));
      onClose();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      size="sm"
      title={tr(`Edit ${connector.name}`, `Editar ${connector.name}`)}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!name.trim() || !baseUrl.trim()}>
            {tr("Save", "Salvar")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr("Name", "Nome")}>{(control) => <Input {...control} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
        <Field label={tr("Address", "Endereço")} hint={moved ? tr("A new address removes the saved keys.", "Um novo endereço apaga as chaves salvas.") : undefined}>
          {(control) => <Input {...control} mono spellCheck={false} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />}
        </Field>
        <Field label={tr("Documentation", "Documentação")} optional>
          {(control) => <Textarea {...control} rows={4} value={docs} onChange={(e) => setDocs(e.target.value)} />}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

export function ConnectorDetailPage() {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { id = "" } = useParams();
  const { me, canManageTeam, teamById } = useSession();
  const connector = useConnector(id);
  const calls = useCalls(id);
  const [syncing, setSyncing] = useState(false);
  const [editing, setEditing] = useState(false);
  const navigate = useNavigate();
  useTitle(connector.data?.name ?? tr("Connector", "Conector"));
  const crumbs = (
    <span className="flex items-center gap-1.5 text-[13px] text-muted">
      <Link to="/conectores" className="font-semibold hover:text-fg">
        {t("nav.connectors")}
      </Link>
      <ChevronRight className="size-3.5" aria-hidden="true" />
    </span>
  );

  if (!connector.data) {
    return (
      <>
        <PageHeader title="" crumbs={crumbs} />
        <div className="px-6 py-6">
          {connector.error instanceof ApiError && connector.error.status === 404 ? (
            <EmptyState
              title={tr("Connector not found", "Conector não encontrado")}
              message={tr("It does not exist or is not visible to you.", "Ele não existe ou não está visível para você.")}
              action={
                <Link to="/conectores" className="font-bold text-primary-fg">
                  {tr("Back to connectors", "Voltar para conectores")}
                </Link>
              }
            />
          ) : connector.error ? (
            <ErrorBox error={connector.error} onRetry={() => void connector.refetch()} />
          ) : (
            <LoadingRows />
          )}
        </div>
      </>
    );
  }

  const data = connector.data;
  const isMcp = data.kind === "mcp";
  const credentials = data.credentials ?? [];
  const mine = credentials.some((c) => c.scope === "user" && c.configured && (!c.subject || c.subject === me.subject));
  const teamKey = credentials.some((c) => c.scope === "team" && c.configured);
  const pending = (calls.data ?? []).filter((call) => call.status === "pending_approval" && call.subject === me.subject);
  const team = data.team_id ? teamById(data.team_id) : undefined;
  const canManage = me.admin || (data.team_id ? canManageTeam(data.team_id) : data.owner === me.subject);

  const syncMcp = async () => {
    setSyncing(true);
    try {
      const updated = await api.discoverConnector(data.id);
      void queryClient.invalidateQueries({ queryKey: keys.connector(data.id) });
      void queryClient.invalidateQueries({ queryKey: keys.connectors });
      toast.success(
        tr(
          `Synced ${updated.operations?.length ?? 0} MCP tools from ${data.name}.`,
          `${updated.operations?.length ?? 0} ferramentas MCP sincronizadas de ${data.name}.`,
        ),
      );
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setSyncing(false);
    }
  };

  const remove = async () => {
    if (!window.confirm(tr(`Delete ${data.name}? Its keys and call history go with it.`, `Apagar ${data.name}? As chaves e o histórico de chamadas vão junto.`))) return;
    try {
      await api.deleteConnector(data.id);
      void queryClient.invalidateQueries({ queryKey: keys.connectors });
      toast.success(tr(`${data.name} deleted.`, `${data.name} apagado.`));
      navigate("/conectores");
    } catch (err) {
      toast.error(messageOf(err));
    }
  };

  return (
    <>
      {editing && <EditConnectorDialog connector={data} onClose={() => setEditing(false)} />}
      <PageHeader
        title={data.name}
        crumbs={crumbs}
        actions={
          <>
            {canManage && (
              <>
                <Button size="sm" variant="ghost" onClick={() => setEditing(true)} icon={<Pencil className="size-3.5" aria-hidden="true" />}>
                  {tr("Edit", "Editar")}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => void remove()} icon={<Trash2 className="size-3.5" aria-hidden="true" />}>
                  {tr("Delete", "Apagar")}
                </Button>
              </>
            )}
            <Badge tone={isMcp ? "blue" : "outline"}>{isMcp ? "MCP" : "OpenAPI"}</Badge>
            <Badge tone="outline">{AUTH_SCHEMES[data.auth_scheme] ?? data.auth_scheme}</Badge>
            <Badge tone="gray">{team ? tr(`team ${team.name}`, `time ${team.name}`) : tr("personal", "pessoal")}</Badge>
            {isMcp && canManage && (
              <Button size="sm" variant="primary" busy={syncing} onClick={() => void syncMcp()} icon={<RefreshCw className="size-3.5" aria-hidden="true" />}>
                {tr("Sync MCP tools", "Sincronizar tools MCP")}
              </Button>
            )}
          </>
        }
      />
      <div className="grid grid-cols-1 flex-1 gap-5 p-4 md:p-6 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <p className="font-mono text-[13px] text-muted">{data.base_url}</p>
            {isMcp && data.mcp?.server_info?.name && (
              <span className="font-mono text-xs text-subtle">
                {data.mcp.server_info.name}
                {data.mcp.server_info.version ? ` v${data.mcp.server_info.version}` : ""}
              </span>
            )}
            {isMcp && data.mcp?.synced_at && (
              <span className="text-xs text-subtle">
                {tr("Synced", "Sincronizado")} {formatRelative(data.mcp.synced_at)}
              </span>
            )}
          </div>
          <Panel title={isMcp ? tr("Test MCP tool", "Testar ferramenta MCP") : tr("Test call", "Testar chamada")}>
            <TestCall connector={data} />
          </Panel>
          <Panel
            title={isMcp ? tr("MCP tools", "Ferramentas MCP") : tr("Operations", "Operações")}
            actions={<span className="font-mono text-xs text-subtle">{data.operations?.length ?? 0}</span>}
            bodyClassName={(data.operations?.length ?? 0) > 0 ? "p-0" : undefined}
          >
            {(data.operations?.length ?? 0) === 0 ? (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-[13px] text-subtle">
                  {isMcp
                    ? tr("No tools synced yet. Click Sync MCP tools to query tools/list.", "Nenhuma ferramenta sincronizada. Clique em Sincronizar tools MCP para consultar tools/list.")
                    : tr("This specification has no operations.", "Esta especificação não tem operações.")}
                </p>
                {isMcp && canManage && (
                  <Button size="sm" variant="solid" busy={syncing} onClick={() => void syncMcp()} icon={<RefreshCw className="size-3.5" aria-hidden="true" />}>
                    {tr("Sync MCP tools", "Sincronizar tools MCP")}
                  </Button>
                )}
              </div>
            ) : (
              (data.operations ?? []).map((op) => (
                <div key={op.operation_id} className="flex h-9 items-center gap-3 border-b border-border-soft/70 px-4 last:border-b-0">
                  <Method method={op.method} />
                  <span className="min-w-0 shrink-0 font-mono text-xs">{isMcp ? op.operation_id : op.path}</span>
                  <span className="ml-auto truncate text-[13px] text-muted">{op.summary || op.operation_id}</span>
                </div>
              ))
            )}
          </Panel>
          <Panel title={tr("Call history", "Histórico de chamadas")}>
            {calls.data ? <CallsList calls={calls.data} me={me.subject} /> : calls.error ? <ErrorBox error={calls.error} /> : <LoadingRows rows={3} />}
          </Panel>
          {data.docs && (
            <Panel title={tr("Documentation", "Documentação")}>
              <Markdown source={data.docs} />
            </Panel>
          )}
        </div>
        <aside className="space-y-5" aria-label={tr("Keys & approvals", "Chaves e aprovações")}>
          <Panel
            title={
              <>
                {tr("Keys", "Chaves")}{" "}
                <InfoTip label={tr("About keys", "Sobre as chaves")}>
                  {tr("Encrypted at rest and never returned to the browser. Your personal key takes precedence over the team key.", "Ficam cifradas e nunca voltam ao navegador. A sua vale antes da do time.")}
                </InfoTip>
              </>
            }
          >
            {data.auth_scheme === "none" ? (
              <p className="text-[13px] text-subtle">{tr("No authentication required for this connector.", "Este conector não exige autenticação.")}</p>
            ) : (
              <>
                <CredentialRow connector={data} scope="user" configured={mine} editable />
                {data.team_id && <CredentialRow connector={data} scope="team" configured={teamKey} editable={canManageTeam(data.team_id)} />}
              </>
            )}
          </Panel>
          <Panel title={tr("Pending approvals", "Aprovações pendentes")} actions={<span className="font-mono text-xs text-subtle">{pending.length}</span>}>
            {pending.length === 0 ? (
              <p className="text-[13px] text-subtle">{tr("No write calls awaiting your approval.", "Nenhuma chamada de escrita esperando você.")}</p>
            ) : (
              <ul className="space-y-3">
                {pending.map((call) => (
                  <PendingCall key={String(call.id)} call={call} connectorId={data.id} />
                ))}
              </ul>
            )}
          </Panel>
        </aside>
      </div>
    </>
  );
}
