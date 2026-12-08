import { Gauge, KeyRound, Library, Plug, Plus, Server } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { CatalogConnector } from "../api/types";
import { ConnectorDialog } from "../components/ConnectorDialog";
import { EmptyState } from "../components/EmptyState";
import { KeyDialog } from "../components/KeyDialog";
import { PageHeader } from "../components/PageHeader";
import { Avatar } from "../components/Person";
import { ErrorBox, LoadingRows } from "../components/QueryState";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { useSession } from "../context/session";
import { useI18n } from "../i18n";
import { formatRelative } from "../lib/format";
import { AUTH_SCHEMES } from "../lib/labels";
import { isMissing, useCatalog, useConnectors } from "../lib/queries";
import { useTitle } from "../lib/useTitle";
import { ToolLimitsDialog } from "./integrations/ToolLimits";

function CatalogList({ entries, onAddKey }: { entries: CatalogConnector[]; onAddKey: (entry: CatalogConnector) => void }) {
  const { tr } = useI18n();
  const { teamById, me, myName } = useSession();
  if (!entries.length) {
    return <EmptyState icon={<Library className="size-5" />} title={tr("The catalog is empty", "O catálogo está vazio")} message={tr("Connectors published for your team appear here.", "Conectores publicados para o seu time aparecem aqui.")} />;
  }
  return (
    <div>
      {entries.map((entry) => {
        const isMcp = entry.kind === "mcp";
        const noAuth = entry.auth_scheme === "none";
        return (
          <div key={String(entry.id)} className="flex h-11 items-center gap-3 border-b border-border-soft/70 px-4 hover:bg-hover md:px-6">
            {isMcp ? <Server className="size-4 text-primary-fg" aria-hidden="true" /> : <Plug className="size-4 text-muted" aria-hidden="true" />}
            <Link to={`/conectores/${entry.id}`} className="min-w-0 flex-1 truncate text-[13px] font-bold hover:underline">
              {entry.name}
              {entry.base_url && <span className="ml-2 font-mono text-xs font-normal text-subtle">{entry.base_url}</span>}
            </Link>
            <Badge tone={isMcp ? "blue" : "outline"}>{isMcp ? "MCP" : "OpenAPI"}</Badge>
            <Badge tone="outline">{entry.team_id ? (teamById(entry.team_id)?.name ?? tr("team", "time")) : tr("personal", "pessoal")}</Badge>
            {noAuth ? (
              <Badge tone="gray">{tr("no auth", "sem auth")}</Badge>
            ) : entry.my_key ? (
              <span className="flex items-center gap-1.5">
                <Avatar name={myName} subject={me.subject} src={me.avatar_url} size={20} statusLabel={tr("key configured by you", "chave configurada por você")} status="green" />
                <Badge tone="green" icon={<KeyRound className="size-3" aria-hidden="true" />}>
                  {tr("my key", "minha chave")}
                </Badge>
              </span>
            ) : (
              <Button size="sm" variant="solid" onClick={() => onAddKey(entry)} icon={<KeyRound className="size-3.5" aria-hidden="true" />}>
                {tr("Add my key", "Adicionar minha chave")}
              </Button>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function ConnectorsPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.connectors"));
  const { me, teamById, nameOf, avatarOf } = useSession();
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const [keyFor, setKeyFor] = useState<CatalogConnector | null>(null);
  const [limits, setLimits] = useState(false);
  const connectors = useConnectors();
  const catalog = useCatalog();
  // Older gateways have no /connectors/catalog: derive it from the connectors I can see.
  const catalogEntries: CatalogConnector[] | undefined =
    catalog.data ??
    (isMissing(catalog.error) && connectors.data
      ? connectors.data.map((c) => ({ id: c.id, kind: c.kind, name: c.name, base_url: c.base_url, team_id: c.team_id, auth_scheme: c.auth_scheme, my_key: c.auth_scheme === "none" || Boolean(c.credentials?.some((k) => k.scope === "user" && k.configured)) }))
      : undefined);
  const missingKeys = catalogEntries?.filter((entry) => !entry.my_key && entry.auth_scheme !== "none").length ?? 0;

  return (
    <>
      <PageHeader
        title={t("nav.connectors")}
        actions={
          <>
            {/* ADR 0010: every call to a registered API waits its turn in the tool gateway. */}
            <Button variant="ghost" onClick={() => setLimits(true)} icon={<Gauge className="size-4" aria-hidden="true" />}>
              {tr("Limits & queue", "Limites e fila")}
            </Button>
            <Button variant="primary" onClick={() => setCreating(true)} icon={<Plus className="size-4" aria-hidden="true" />}>
              {tr("New connector", "Novo conector")}
            </Button>
          </>
        }
      />
      {limits && <ToolLimitsDialog kind="openapi" sources={[]} demo={false} onClose={() => setLimits(false)} />}
      <Tabs defaultValue="todos" className="flex flex-1 flex-col">
        <div className="border-b border-border-soft px-4 md:px-6">
          <TabsList className="border-b-0">
            <TabsTrigger value="todos">
              {t("nav.connectors")} <span className="font-mono text-xs text-subtle">{connectors.data?.length ?? ""}</span>
            </TabsTrigger>
            <TabsTrigger value="catalogo">
              {tr("Catalog", "Catálogo")} {missingKeys > 0 && <Badge tone="yellow">{tr(`${missingKeys} missing key`, `${missingKeys} sem chave`)}</Badge>}
            </TabsTrigger>
          </TabsList>
        </div>
        <TabsContent value="todos" className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
          {connectors.data === undefined ? (
            <div className="px-6 py-4">{connectors.error ? <ErrorBox error={connectors.error} onRetry={() => void connectors.refetch()} /> : <LoadingRows />}</div>
          ) : connectors.data.length === 0 ? (
            <EmptyState
              icon={<Plug className="size-5" />}
              title={tr("No connectors", "Nenhum conector")}
              message={tr("Register an OpenAPI 3 API or connect a Remote MCP server.", "Cadastre uma API OpenAPI 3 ou conecte um servidor MCP remoto.")}
              action={
                <Button variant="solid" onClick={() => setCreating(true)} icon={<Plus className="size-4" aria-hidden="true" />}>
                  {tr("New connector", "Novo conector")}
                </Button>
              }
            />
          ) : (
            connectors.data.map((connector) => {
              const isMcp = connector.kind === "mcp";
              const noAuth = connector.auth_scheme === "none";
              const mine = connector.credentials?.some((k) => k.scope === "user" && k.configured);
              const team = connector.credentials?.some((k) => k.scope === "team" && k.configured);
              const count = connector.operations?.length ?? 0;
              return (
                <Link key={String(connector.id)} to={`/conectores/${connector.id}`} className="flex h-11 items-center gap-3 border-b border-border-soft/70 px-4 hover:bg-hover md:px-6">
                  {isMcp ? <Server className="size-4 shrink-0 text-primary-fg" aria-hidden="true" /> : <Plug className="size-4 shrink-0 text-muted" aria-hidden="true" />}
                  <span className="min-w-0 flex-1 truncate">
                    <span className="text-[13px] font-bold">{connector.name}</span>
                    <span className="ml-2 font-mono text-xs text-subtle">{connector.base_url}</span>
                  </span>
                  <Badge tone={isMcp ? "blue" : "outline"}>{isMcp ? "MCP" : "OpenAPI"}</Badge>
                  <span className="hidden font-mono text-xs text-muted md:inline">
                    {count} {isMcp ? tr("tools", "tools") : "ops"}
                  </span>
                  <Badge tone="outline" className="hidden sm:inline-flex">{AUTH_SCHEMES[connector.auth_scheme] ?? connector.auth_scheme}</Badge>
                  <Badge tone="gray">{connector.team_id ? (teamById(connector.team_id)?.name ?? tr("team", "time")) : tr("personal", "pessoal")}</Badge>
                  {noAuth ? (
                    <Badge tone="gray">{tr("no auth", "sem auth")}</Badge>
                  ) : mine ? (
                    <Badge tone="green">{tr("my key", "minha chave")}</Badge>
                  ) : team ? (
                    <Badge tone="blue">{tr("team key", "chave do time")}</Badge>
                  ) : (
                    <Badge tone="yellow">{tr("no key", "sem chave")}</Badge>
                  )}
                  <span className="hidden w-36 items-center justify-end gap-1.5 truncate text-xs text-subtle lg:flex">
                    <Avatar name={nameOf(connector.owner)} subject={connector.owner} src={avatarOf(connector.owner)} size={20} decorative />
                    {connector.owner === me.subject ? tr("you", "você") : nameOf(connector.owner)} · {formatRelative(connector.created_at)}
                  </span>
                </Link>
              );
            })
          )}
        </TabsContent>
        <TabsContent value="catalogo" className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
          {catalogEntries === undefined ? (
            <div className="px-6 py-4">{catalog.error && !isMissing(catalog.error) ? <ErrorBox error={catalog.error} /> : <LoadingRows />}</div>
          ) : (
            <CatalogList entries={catalogEntries} onAddKey={setKeyFor} />
          )}
        </TabsContent>
      </Tabs>
      {creating && <ConnectorDialog onClose={() => setCreating(false)} onCreated={(created) => navigate(`/conectores/${encodeURIComponent(String(created.id))}`)} />}
      {keyFor && <KeyDialog connector={keyFor} onClose={() => setKeyFor(null)} />}
    </>
  );
}
