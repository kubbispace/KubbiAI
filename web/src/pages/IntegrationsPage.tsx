import { ExternalLink, GitFork, KeyRound, Link2Off, Plug, Plus, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, GITHUB_CONNECT_URL } from "../api/platform";
import type { CatalogConnector, GithubInstallation } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { InfoTip } from "../components/InfoTip";
import { ConnectorDialog } from "../components/ConnectorDialog";
import { PageBody, PageHeader, Panel } from "../components/PageHeader";
import { ErrorBox, LoadingRows } from "../components/QueryState";
import { RefLink } from "../components/RefLink";
import { StatusDot } from "../components/StatusDot";
import { Badge } from "../components/ui/badge";
import { Button, buttonClass, IconButton } from "../components/ui/button";
import { Field, Input, Switch } from "../components/ui/field";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { messageOf } from "../lib/errors";
import { formatDateTime, formatRelative, safeHref } from "../lib/format";
import { isMissing, keys, queryClient, useCatalog, useConnectors, useGithubIntegration } from "../lib/queries";
import { useTitle } from "../lib/useTitle";
import { ChatIntegration } from "./ChatIntegration";
import { AlertSourcesSection } from "./integrations/AlertSources";
import { CodeRunnersSection } from "./integrations/CodeRunners";
import { EdgesSection } from "./integrations/Edges";
import { MeetingsSection } from "./integrations/Meetings";

const count = (value: number | string[] | undefined) => (Array.isArray(value) ? value.length : (value ?? 0));

function InstallationRow({ installation, admin }: { installation: GithubInstallation; admin: boolean }) {
  const { tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const sync = async () => {
    setBusy(true);
    try {
      await api.syncInstallation(installation.id);
      toast.success(tr(`Sync queued for ${installation.org}.`, `Sincronização de ${installation.org} enfileirada.`));
      void queryClient.invalidateQueries({ queryKey: keys.github });
      void queryClient.invalidateQueries({ queryKey: keys.teams });
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  const ok = !installation.status || ["active", "ativo", "ok", "synced"].includes(installation.status);
  return (
    <div className="flex h-10 items-center gap-3 border-b border-border-soft/70 px-4 last:border-b-0">
      <StatusDot tone={ok ? "green" : "yellow"} label={installation.status ?? tr("active", "ativa")} />
      <span className="min-w-0 flex-1 truncate font-mono text-[13px] font-medium">{installation.org}</span>
      <span className="font-mono text-xs text-muted">{count(installation.repos)} repos</span>
      <span className="font-mono text-xs text-muted">
        {count(installation.teams)} {tr("teams", "times")}
      </span>
      <span className="hidden w-44 text-right font-mono text-xs text-subtle sm:inline" title={formatDateTime(installation.synced_at)}>
        {installation.synced_at ? tr(`synced ${formatRelative(installation.synced_at)}`, `sincronizado ${formatRelative(installation.synced_at)}`) : tr("never synced", "nunca sincronizado")}
      </span>
      {admin && (
        <IconButton label={tr("Sync now", "Sincronizar agora")} disabled={busy} onClick={() => void sync()}>
          <RefreshCw className={busy ? "size-4 animate-spin" : "size-4"} aria-hidden="true" />
        </IconButton>
      )}
    </div>
  );
}

/** GitHub's App manifest flow: the browser posts the manifest to GitHub, which creates the App
 * after the admin confirms and hands its credentials back to the platform (docs/github.md). */
function CreateGithubApp() {
  const { tr } = useI18n();
  const toast = useToast();
  const [owner, setOwner] = useState<"personal" | "organization">("personal");
  const [org, setOrg] = useState("");
  const [name, setName] = useState(() => `KubbiAI ${Math.random().toString(36).slice(2, 6)}`);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true);
    try {
      const target = await api.createGithubApp({ owner, org: owner === "organization" ? org.trim() : undefined, name: name.trim(), public: open });
      const form = document.createElement("form");
      form.method = "POST";
      form.action = target.action;
      const field = document.createElement("input");
      field.type = "hidden";
      field.name = "manifest";
      field.value = target.manifest;
      form.appendChild(field);
      document.body.appendChild(form);
      form.submit();
    } catch (err) {
      toast.error(messageOf(err));
      setBusy(false);
    }
  };
  return (
    <form
      className="mx-auto max-w-lg space-y-3 py-2"
      onSubmit={(e) => {
        e.preventDefault();
        void create();
      }}
    >
      <div className="flex items-center gap-2">
        <GitFork className="size-5 text-muted" aria-hidden="true" />
        <h3 className="text-sm font-extrabold">{tr("Connect GitHub", "Conectar o GitHub")}</h3>
        <InfoTip label={tr("About the GitHub App", "Sobre o GitHub App")}>
          {tr(
            "GitHub creates the App with the permissions the platform needs and hands its keys back to the platform, which keeps them encrypted. Then install it on an organization or account.",
            "O GitHub cria o App com as permissões que a plataforma usa e devolve as chaves para a plataforma, que as guarda cifradas. Depois é só instalar numa organização ou conta.",
          )}
        </InfoTip>
      </div>
      <Field label={tr("App name", "Nome do App")}>{(control) => <Input {...control} value={name} onChange={(e) => setName(e.target.value)} maxLength={34} required />}</Field>
      <fieldset className="space-y-1.5">
        <legend className="text-xs font-bold text-muted">{tr("Owner", "Dono")}</legend>
        <label className="flex items-center gap-2 text-[13px]">
          <input type="radio" name="owner" checked={owner === "personal"} onChange={() => setOwner("personal")} />
          {tr("My GitHub account", "Minha conta do GitHub")}
        </label>
        <label className="flex items-center gap-2 text-[13px]">
          <input type="radio" name="owner" checked={owner === "organization"} onChange={() => setOwner("organization")} />
          {tr("An organization I own", "Uma organização de que sou dono")}
        </label>
        {owner === "organization" && <Input value={org} onChange={(e) => setOrg(e.target.value)} placeholder="my-org" aria-label={tr("Organization", "Organização")} mono required className="max-w-xs" />}
      </fieldset>
      <div className="flex items-center gap-2 text-[13px]">
        <Switch checked={open} onChange={setOpen} label={tr("Installable on other accounts and organizations", "Instalável em outras contas e organizações")} showLabel />
        <InfoTip label={tr("About installing elsewhere", "Sobre instalar em outras contas")}>
          {tr("Off: only the owner installs it. On: other organizations and personal accounts can install it too.", "Desligado: só o dono instala. Ligado: outras organizações e contas pessoais também podem instalar.")}
        </InfoTip>
      </div>
      <Button type="submit" variant="solid" busy={busy} disabled={!name.trim() || (owner === "organization" && !org.trim())} icon={<ExternalLink className="size-3.5" aria-hidden="true" />}>
        {tr("Create on GitHub", "Criar no GitHub")}
      </Button>
    </form>
  );
}

function GithubAppLine() {
  const { tr } = useI18n();
  const github = useGithubIntegration();
  const app = github.data?.app;
  if (app?.source !== "platform") return null;
  const href = safeHref(app.html_url);
  return (
    <div className="flex h-10 items-center gap-2 border-b border-border-soft/70 px-4 text-[13px]">
      <GitFork className="size-4 text-muted" aria-hidden="true" />
      <span className="font-bold">{app.name}</span>
      <span className="text-muted">
        {tr("by", "de")} <span className="font-mono">{app.owner}</span>
      </span>
      {app.public ? <Badge tone="gray">{tr("any account", "qualquer conta")}</Badge> : <Badge tone="gray">{tr("owner only", "só o dono")}</Badge>}
      {href && (
        <a href={href} target="_blank" rel="noreferrer" className="ml-auto text-xs font-bold text-primary-fg hover:underline">
          {tr("Settings on GitHub", "Configurações no GitHub")}
        </a>
      )}
    </div>
  );
}

function OrgGithub() {
  const { tr } = useI18n();
  const { me } = useSession();
  const github = useGithubIntegration();
  if (github.data === undefined) {
    if (isMissing(github.error)) {
      return <EmptyState placement="upper" icon={<GitFork className="size-5" />} title={tr("GitHub integration unavailable", "Integração com o GitHub indisponível")} message={tr("Not available in this environment.", "Indisponível neste ambiente.")} />;
    }
    return github.error ? <ErrorBox error={github.error} onRetry={() => void github.refetch()} /> : <LoadingRows rows={3} />;
  }
  const data = github.data;
  const installHref = safeHref(data.install_url);
  if (!data.configured) {
    if (data.can_create_app) return <CreateGithubApp />;
    return (
      <EmptyState
        placement="upper"
        icon={<GitFork className="size-5" />}
        title={tr("GitHub is not connected yet", "O GitHub ainda não está conectado")}
        message={tr("Ask an administrator to connect GitHub.", "Peça a um administrador para conectar o GitHub.")}
      />
    );
  }
  const installLabel = me.admin ? tr("Install on GitHub", "Instalar no GitHub") : tr("Install on my account", "Instalar na minha conta");
  if (!data.installations.length) {
    return (
      <EmptyState
        placement="upper"
        icon={<GitFork className="size-5" />}
        title={tr("Install the organization GitHub App", "Instale o GitHub App da organização")}
        message={tr("Teams, members, and repositories sync automatically after installation.", "Times, membros e repositórios chegam sozinhos depois da instalação.")}
        action={
          installHref ? (
            <a href={installHref} className={buttonClass("primary")}>
              {installLabel}
            </a>
          ) : (
            <p className="text-xs text-muted">{tr("Connect your GitHub to install the App on your account.", "Conecte seu GitHub para instalar o App na sua conta.")}</p>
          )
        }
      />
    );
  }
  return (
    <div className="-mx-4 -my-4">
      <GithubAppLine />
      {data.installations.map((installation) => (
        <InstallationRow key={String(installation.id)} installation={installation} admin={me.admin} />
      ))}
      {installHref && (
        <a href={installHref} className="flex h-10 items-center gap-2 px-4 text-[13px] font-bold text-primary-fg hover:bg-hover">
          <ExternalLink className="size-3.5" aria-hidden="true" /> {me.admin ? tr("Install on another organization or account", "Instalar em outra organização ou conta") : installLabel}
        </a>
      )}
    </div>
  );
}

function MyGithub() {
  const { tr } = useI18n();
  const { me } = useSession();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (!me.github) {
    return <p className="text-[13px] text-muted">{tr("Not available in this environment.", "Indisponível neste ambiente.")}</p>;
  }
  const disconnect = async () => {
    if (!window.confirm(tr("Disconnect your GitHub account?", "Desconectar sua conta do GitHub?"))) return;
    setBusy(true);
    try {
      await api.disconnectGithub();
      void queryClient.invalidateQueries({ queryKey: keys.me });
      toast.success(tr("GitHub disconnected.", "GitHub desconectado."));
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  return me.github.connected ? (
    <div className="flex items-center gap-3">
      <StatusDot tone="green" />
      <span className="flex-1 text-[13px]">
        {tr("Connected as", "Conectado como")} <span className="font-mono font-medium">@{me.github.login}</span>
      </span>
      <Button size="sm" variant="danger-ghost" busy={busy} onClick={() => void disconnect()} icon={<Link2Off className="size-3.5" aria-hidden="true" />}>
        {tr("Disconnect", "Desconectar")}
      </Button>
    </div>
  ) : (
    <div className="space-y-3">
      <p className="text-[13px] text-muted">{tr("Join GitHub teams and sign PRs.", "Para entrar nos times do GitHub e assinar os PRs.")}</p>
      {/* Full-page navigation: the gateway runs the GitHub authorization (state + PKCE in the session). */}
      <a href={GITHUB_CONNECT_URL} className={buttonClass("solid")}>
        <GitFork className="size-4" aria-hidden="true" /> {tr("Connect GitHub", "Conectar GitHub")}
      </a>
    </div>
  );
}

/** "My key" inline: password field + Save; afterwards only "configured". */
function InlineKey({ entry }: { entry: CatalogConnector }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(entry.my_key);
  if (saved) return <Badge tone="green">{tr("configured", "configurada")}</Badge>;
  const save = async () => {
    if (!value) return;
    setBusy(true);
    try {
      await api.putCredential(entry.id, "user", value);
      setValue("");
      setSaved(true);
      void queryClient.invalidateQueries({ queryKey: keys.catalog });
      void queryClient.invalidateQueries({ queryKey: keys.connectors });
      void queryClient.invalidateQueries({ queryKey: keys.me });
      toast.success(tr(`Your key for ${entry.name} was saved.`, `Sua chave de ${entry.name} foi salva.`));
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="flex items-center gap-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <input
        type="password"
        aria-label={tr(`My key for ${entry.name}`, `Minha chave de ${entry.name}`)}
        placeholder={tr("My key", "Minha chave")}
        autoComplete="new-password"
        spellCheck={false}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        className="h-7 w-44 rounded-md border border-border-soft bg-surface px-2 font-mono text-[13px] focus:border-primary focus:outline-none"
      />
      <Button type="submit" size="sm" variant="solid" busy={busy} disabled={!value} icon={<KeyRound className="size-3.5" aria-hidden="true" />}>
        {t("common.save")}
      </Button>
    </form>
  );
}

/**
 * Connectors I can use and my key for each. `inFlow` (onboarding): nothing navigates away; new
 * connectors are created in a dialog and show up here, references open in a new tab.
 */
const KEYS_PAGE = 15;

export function MyKeys({ inFlow }: { inFlow?: boolean } = {}) {
  const { t, tr } = useI18n();
  const { managedTeams, teamById } = useSession();
  const catalog = useCatalog();
  const connectors = useConnectors();
  const [adding, setAdding] = useState(false);
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(KEYS_PAGE);
  const entries: CatalogConnector[] | undefined =
    catalog.data ??
    (isMissing(catalog.error) && connectors.data
      ? connectors.data.map((c) => ({ id: c.id, name: c.name, base_url: c.base_url, team_id: c.team_id, auth_scheme: c.auth_scheme, my_key: Boolean(c.credentials?.some((k) => k.scope === "user" && k.configured)) }))
      : undefined);
  if (!entries) return <LoadingRows rows={3} />;
  const term = q.trim().toLowerCase();
  // Missing keys first: the list is a to-do. Search and pages keep it short with hundreds of teams.
  const matching = entries
    .filter((e) => !term || `${e.name} ${e.team_id ? (teamById(e.team_id)?.name ?? "") : tr("personal", "pessoal")}`.toLowerCase().includes(term))
    .sort((a, b) => Number(Boolean(a.my_key)) - Number(Boolean(b.my_key)));
  const visible = matching.slice(0, shown);
  const canPublish = managedTeams.length > 0;
  const askLead = !canPublish ? (
    <p className="max-w-sm text-xs text-muted">{tr("Team connector: ask the tech lead.", "Conector do time: peça ao tech lead.")}</p>
  ) : null;
  const add = (
    <Button size="sm" variant={entries.length ? "ghost" : "solid"} icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setAdding(true)}>
      {tr("Add connector", "Adicionar conector")}
    </Button>
  );
  return (
    <>
      {entries.length ? (
        <div className="-mx-4 -my-4">
          {entries.length > KEYS_PAGE && (
            <div className="border-b border-border-soft/70 px-4 py-2">
              <Input
                aria-label={tr("Search connector or team", "Buscar conector ou time")}
                value={q}
                onChange={(e) => {
                  setQ(e.target.value);
                  setShown(KEYS_PAGE);
                }}
                placeholder={tr(`Search among ${entries.length} connectors…`, `Buscar entre ${entries.length} conectores…`)}
                className="h-8"
              />
            </div>
          )}
          {visible.map((entry) => (
            <div key={String(entry.id)} className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-soft/70 px-4 py-1.5 last:border-b-0">
              <KeyRound className="size-4 text-muted" aria-hidden="true" />
              <span className="min-w-0 flex-1">
                {inFlow ? (
                  <RefLink to={`/conectores/${entry.id}`} className="truncate text-[13px] font-bold" title={tr("Opens details in a new tab", "Abre os detalhes em nova aba")}>
                    {entry.name}
                  </RefLink>
                ) : (
                  <Link to={`/conectores/${entry.id}`} className="truncate text-[13px] font-bold hover:underline">
                    {entry.name}
                  </Link>
                )}
                <span className="block text-xs text-subtle">
                  {entry.team_id ? tr(`team ${teamById(entry.team_id)?.name ?? ""}`, `time ${teamById(entry.team_id)?.name ?? ""}`) : tr("personal", "pessoal")}
                </span>
              </span>
              <InlineKey entry={entry} />
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-3 px-4 py-2">
            {matching.length > visible.length && (
              <Button size="sm" onClick={() => setShown(shown + KEYS_PAGE)}>
                {t("common.show_more", { count: matching.length - visible.length })}
              </Button>
            )}
            {add}
            {askLead}
          </div>
        </div>
      ) : (
        <EmptyState
          placement="upper"
          icon={<Plug className="size-5" />}
          message={tr("No connectors in your teams. Add a personal one.", "Nenhum conector nos seus times. Adicione um pessoal.")}
          action={
            <div className="flex flex-col items-center gap-2">
              {add}
              {askLead}
            </div>
          }
        />
      )}
      {adding && <ConnectorDialog onClose={() => setAdding(false)} />}
    </>
  );
}

/** What GitHub's redirects bring back (?github=…): the App created, an installation, the account. */
function useGithubReturn() {
  const { tr } = useI18n();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const result = params.get("github");
  // biome-ignore lint/correctness/useExhaustiveDependencies: react only when the redirect param changes.
  useEffect(() => {
    if (!result) return;
    const done: Record<string, string> = {
      app_created: tr("GitHub App created. Now install it on an organization or account.", "GitHub App criado. Agora instale numa organização ou conta."),
      installed: tr("GitHub App installed. Repositories and teams arrive by sync.", "GitHub App instalado. Repositórios e times chegam pela sincronização."),
      connected: tr("GitHub connected.", "GitHub conectado."),
    };
    if (done[result]) toast.success(done[result]);
    else toast.error(tr(`GitHub did not finish (${result}).`, `O GitHub não concluiu (${result}).`));
    void queryClient.invalidateQueries({ queryKey: keys.github });
    void queryClient.invalidateQueries({ queryKey: keys.me });
    setParams({}, { replace: true });
  }, [result]);
}

export function IntegrationsPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.integrations"));
  const { me } = useSession();
  useGithubReturn();
  return (
    <>
      <PageHeader title={t("nav.integrations")} />
      <PageBody className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        <Panel title={tr("Organization GitHub", "GitHub da organização")} className="xl:col-span-2">
          <OrgGithub />
        </Panel>
        <Panel title={tr("My GitHub connection", "Minha conexão com o GitHub")}>
          <MyGithub />
        </Panel>
        <Panel title={tr("My API keys", "Minhas chaves de API")}>
          <MyKeys />
        </Panel>
        <Panel title={tr("Slack & Google Chat", "Slack e Google Chat")} className="xl:col-span-2">
          <ChatIntegration />
        </Panel>
        <Panel title={tr("Google Meet & Recordings", "Google Meet e Gravações")} className="xl:col-span-2">
          <MeetingsSection />
        </Panel>
        <Panel title={tr("Cluster zones & workers", "Zonas e workers do cluster")} className="xl:col-span-2">
          <EdgesSection />
        </Panel>
        <Panel title={tr("Security & ITSM", "Segurança e ITSM")} className="xl:col-span-2">
          <AlertSourcesSection />
        </Panel>
        {me.admin && (
          <Panel title={tr("Code execution", "Execução de código")} className="xl:col-span-2">
            <CodeRunnersSection />
          </Panel>
        )}
      </PageBody>
    </>
  );
}
