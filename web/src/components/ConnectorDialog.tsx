import { FileUp, Plug, Server } from "lucide-react";
import { type ChangeEvent, useState } from "react";
import { api } from "../api/platform";
import type { AuthScheme, Connector, ConnectorInput, ConnectorKind } from "../api/types";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { AUTH_SCHEMES } from "../lib/labels";
import { keys, queryClient } from "../lib/queries";
import { InlineError } from "./QueryState";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, Input, Select, Textarea } from "./ui/field";

const MAX_SPEC_BYTES = 1_000_000;

/**
 * New connector (name, base URL, OpenAPI pasted or uploaded, docs, auth, scope) in a native
 * dialog, so any flow can create one without leaving the page. Personal is open to everyone; a
 * team connector only to its tech lead (or an admin).
 */
export function ConnectorDialog({ onClose, onCreated }: { onClose: () => void; onCreated?: (connector: Connector) => void }) {
  const { t, tr } = useI18n();
  const { managedTeams, myTeams } = useSession();
  const toast = useToast();
  const [kind, setKind] = useState<ConnectorKind>("openapi");
  const [form, setForm] = useState({ name: "", base_url: "https://", spec: "", docs: "", auth_scheme: "bearer" as AuthScheme, auth_header: "" });
  const [scope, setScope] = useState<"personal" | "team">("personal");
  const [team, setTeam] = useState(managedTeams.length === 1 ? String(managedTeams[0]?.id) : "");
  const [fileName, setFileName] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const isMcp = kind === "mcp";
  const urlOk = /^(https:\/\/[^\s/]+|http:\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/|$))/i.test(form.base_url.trim());
  const specOk = isMcp || /["']?openapi["']?\s*:\s*["']?3\./.test(form.spec);
  const canPublish = managedTeams.length > 0;
  const leads = myTeams.filter((tm) => !managedTeams.some((m) => String(m.id) === String(tm.id)));

  const onFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (file.size > MAX_SPEC_BYTES) {
      setError(new Error(tr("File is too large (1 MB maximum).", "Arquivo grande demais (máximo de 1 MB).")));
      return;
    }
    setFileName(file.name);
    const text = await file.text();
    setForm((current) => ({ ...current, spec: text }));
  };

  const submit = async () => {
    setTouched(true);
    if (!form.name.trim() || !urlOk || (!isMcp && !form.spec.trim()) || (form.auth_scheme === "header" && !form.auth_header.trim())) return;
    if (scope === "team" && !team) return;
    const chosen = managedTeams.find((tm) => String(tm.id) === team);
    const input: ConnectorInput = {
      name: form.name.trim(),
      kind,
      base_url: form.base_url.trim(),
      ...(isMcp ? {} : { spec: form.spec }),
      auth_scheme: form.auth_scheme,
      ...(form.docs.trim() ? { docs: form.docs } : {}),
      ...(form.auth_scheme === "header" ? { auth_header: form.auth_header.trim() } : {}),
      ...(scope === "team" && chosen ? { team_id: chosen.id } : {}),
    };
    setBusy(true);
    setError(null);
    try {
      let created = await api.createConnector(input);
      if (isMcp && form.auth_scheme === "none") {
        try {
          created = await api.discoverConnector(created.id);
        } catch {
          // Discovery can be retried from the connector detail page.
        }
      }
      void queryClient.invalidateQueries({ queryKey: keys.connectors });
      void queryClient.invalidateQueries({ queryKey: keys.catalog });
      if (isMcp) {
        toast.success(
          form.auth_scheme === "none"
            ? tr(
                `${created.name} connected (${created.operations?.length ?? 0} MCP tools discovered).`,
                `${created.name} conectado (${created.operations?.length ?? 0} ferramentas MCP descobertas).`,
              )
            : tr(
                `${created.name} created. Add your key and click Sync MCP tools.`,
                `${created.name} criado. Adicione sua chave e clique em Sincronizar ferramentas MCP.`,
              ),
        );
      } else {
        toast.success(tr(`${created.name} created. Now configure your key.`, `${created.name} criado. Agora configure a sua chave.`));
      }
      onCreated?.(created);
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  const kindCard = (value: ConnectorKind, icon: React.ReactNode, title: string, text: string) => (
    <label
      className={cn(
        "flex cursor-pointer gap-2.5 rounded-lg border p-3 text-[13px]",
        kind === value ? "border-primary bg-primary-soft/50" : "border-border-soft hover:bg-hover",
      )}
    >
      <input type="radio" name="connector-kind" className="mt-0.5 accent-primary" checked={kind === value} onChange={() => setKind(value)} />
      <span className="min-w-0">
        <span className="flex items-center gap-1.5 font-bold">
          {icon}
          {title}
        </span>
        <span className="mt-0.5 block text-xs text-muted">{text}</span>
      </span>
    </label>
  );

  const scopeCard = (value: "personal" | "team", title: string, text: string, disabled?: boolean) => (
    <label
      className={cn(
        "flex cursor-pointer gap-2 rounded-lg border p-3 text-[13px]",
        scope === value ? "border-primary bg-primary-soft/50" : "border-border-soft hover:bg-hover",
        disabled && "cursor-not-allowed opacity-50 hover:bg-transparent",
      )}
    >
      <input type="radio" name="connector-scope" className="mt-0.5 accent-primary" checked={scope === value} disabled={disabled} onChange={() => setScope(value)} />
      <span>
        <span className="block font-bold">{title}</span>
        <span className="block text-xs text-muted">{text}</span>
      </span>
    </label>
  );

  return (
    <Dialog
      open
      size="lg"
      title={tr("Add connector", "Adicionar conector")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {tr("Create connector", "Criar conector")}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <fieldset className="sm:col-span-2">
          <legend className="pb-1 text-[13px] font-bold">{tr("Connector type", "Tipo de conector")}</legend>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {kindCard(
              "openapi",
              <Plug className="size-3.5 text-muted" aria-hidden="true" />,
              tr("OpenAPI 3 API", "API OpenAPI 3"),
              tr("Register an HTTP API from its OpenAPI 3 JSON or YAML spec.", "Cadastre uma API HTTP a partir da especificação OpenAPI 3."),
            )}
            {kindCard(
              "mcp",
              <Server className="size-3.5 text-primary-fg" aria-hidden="true" />,
              tr("Remote MCP Server", "Servidor MCP Remoto"),
              tr("Connect a Streamable HTTP MCP server with automatic tools/list discovery.", "Conecte um servidor MCP via Streamable HTTP com descoberta via tools/list."),
            )}
          </div>
        </fieldset>
        <Field label={tr("Name", "Nome")} error={touched && !form.name.trim() ? tr("Give the connector a name.", "Dê um nome ao conector.") : null}>
          {(control) => <Input {...control} autoFocus value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={isMcp ? "Linear MCP, GitHub MCP, SRE MCP…" : ""} />}
        </Field>
        <Field
          label={isMcp ? tr("MCP endpoint URL", "URL do servidor MCP") : tr("Base URL", "URL base")}
          hint={isMcp ? tr("Streamable HTTP endpoint (HTTPS).", "Endpoint Streamable HTTP (HTTPS).") : tr("HTTPS only.", "Só HTTPS.")}
          error={touched && !urlOk ? tr("Use an HTTPS URL.", "Use uma URL HTTPS.") : null}
        >
          {(control) => <Input {...control} mono type="url" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} placeholder={isMcp ? "https://mcp.example.com/mcp" : "https://api.example.com"} />}
        </Field>
        <Field label={tr("Authentication", "Autenticação")}>
          {(control) => (
            <Select {...control} value={form.auth_scheme} onChange={(e) => setForm({ ...form, auth_scheme: e.target.value as AuthScheme })}>
              {Object.entries(AUTH_SCHEMES).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {form.auth_scheme === "header" ? (
          <Field label={tr("Header name", "Nome do cabeçalho")} error={touched && !form.auth_header.trim() ? tr("Enter the header name.", "Informe o cabeçalho.") : null}>
            {(control) => <Input {...control} mono value={form.auth_header} onChange={(e) => setForm({ ...form, auth_header: e.target.value })} placeholder="X-API-Key" />}
          </Field>
        ) : (
          <span className="hidden sm:block" />
        )}
        <fieldset className="sm:col-span-2">
          <legend className="pb-1 text-[13px] font-bold">{tr("Who can use it", "Quem usa")}</legend>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {scopeCard("personal", t("scope.personal"), tr("Only you and your investigations, using your own key.", "Só você e as suas investigações, com a sua chave."))}
            {scopeCard(
              "team",
              t("scope.team_single"),
              canPublish
                ? tr("People and agents on the team. The tech lead approves writes.", "Pessoas e agentes do time. O tech lead aprova as escritas.")
                : tr("Only a tech lead can publish for the team.", "Só o tech lead publica para o time."),
              !canPublish,
            )}
          </div>
          {scope === "team" && canPublish && (
            <div className="pt-2">
              <Field label={t("scope.team_single")} error={touched && !team ? tr("Choose a team.", "Escolha o time.") : null}>
                {(control) => (
                  <Select {...control} value={team} onChange={(e) => setTeam(e.target.value)}>
                    <option value="">{tr("Select…", "Escolha…")}</option>
                    {managedTeams.map((tm) => (
                      <option key={String(tm.id)} value={String(tm.id)}>
                        {tm.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
          )}
          {!canPublish && leads.length > 0 && (
            <p className="pt-1.5 text-xs text-muted">
              {tr(`To publish to ${leads.map((tm) => tm.name).join(", ")}, contact the team's tech lead.`, `Para publicar em ${leads.map((tm) => tm.name).join(", ")}, fale com o tech lead do time.`)}
            </p>
          )}
        </fieldset>
        {isMcp ? (
          <div className="rounded-lg border border-border-soft bg-surface-2 p-3 text-xs text-muted sm:col-span-2">
            <p className="font-bold text-fg">{tr("Governed MCP tool discovery & approvals", "Descoberta e governança de ferramentas MCP")}</p>
            <ul className="mt-1.5 list-disc space-y-1 pl-4">
              <li>{tr("Tools are discovered via Streamable HTTP (initialize + tools/list) right after you save your key.", "As ferramentas são descobertas via Streamable HTTP (initialize + tools/list) logo após configurar a chave.")}</li>
              <li>{tr("Only tools marked readOnlyHint: true execute directly; all other tools default to writes and require explicit human approval.", "Apenas ferramentas com readOnlyHint: true executam direto; todas as demais exigem aprovação humana explícita.")}</li>
              <li>{tr("Credentials stay Fernet-encrypted on the gateway and are never sent to the browser or AI models.", "As credenciais ficam cifradas com Fernet no gateway e nunca chegam ao navegador ou aos modelos de IA.")}</li>
            </ul>
          </div>
        ) : (
          <div className="sm:col-span-2">
            <div className="mb-1 flex items-center justify-between">
              <label htmlFor="connector-spec" className="text-[13px] font-bold">
                {tr("OpenAPI 3 specification (JSON or YAML)", "Especificação OpenAPI 3 (JSON ou YAML)")}
              </label>
              <label className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md px-2 text-[13px] font-semibold text-primary-fg hover:bg-hover focus-within:outline-2 focus-within:outline-primary">
                <FileUp className="size-3.5" aria-hidden="true" /> {tr("Upload file", "Enviar arquivo")}
                <input type="file" className="sr-only" accept=".json,.yaml,.yml,application/json,application/yaml,text/yaml" onChange={(e) => void onFile(e)} />
              </label>
            </div>
            <Textarea
              id="connector-spec"
              mono
              rows={8}
              spellCheck={false}
              value={form.spec}
              onChange={(e) => {
                setFileName(null);
                setForm({ ...form, spec: e.target.value });
              }}
              placeholder={'openapi: 3.0.3\ninfo:\n  title: My API\n  version: "1.0"\npaths: {}'}
              aria-invalid={touched && !specOk ? true : undefined}
            />
            <p className={cn("mt-1 text-xs", touched && !specOk ? "font-semibold text-critical-fg" : "text-muted")}>
              {touched && !specOk
                ? tr("Does not look like OpenAPI 3 (missing openapi: 3.x).", "Não parece OpenAPI 3 (falta o campo openapi: 3.x).")
                : fileName
                  ? tr(`Loaded file: ${fileName}`, `Arquivo carregado: ${fileName}`)
                  : tr("Paste the spec or upload a file. Maximum 1 MB.", "Cole o conteúdo ou envie o arquivo. Máximo de 1 MB.")}
            </p>
          </div>
        )}
        <Field className="sm:col-span-2" label={tr("Documentation", "Documentação")} optional hint="Markdown.">
          {(control) => <Textarea {...control} rows={3} value={form.docs} onChange={(e) => setForm({ ...form, docs: e.target.value })} />}
        </Field>
      </div>
      <div className="pt-3">
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
