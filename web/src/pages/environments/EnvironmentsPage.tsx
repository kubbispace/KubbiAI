// Repository environments (docs/task-workspaces.md §4.1, rollout 4): the toolchain and commands
// detection finds for the AI's task workspaces, where each came from, and the last workspace.
import { useQuery } from "@tanstack/react-query";
import { Container, Search } from "lucide-react";
import { useState } from "react";
import { type Command, type EnvironmentView, environments, PAGE } from "../../api/environments";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { PageBody, PageHeader, Panel } from "../../components/PageHeader";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Input } from "../../components/ui/field";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { useTitle } from "../../lib/useTitle";

type Tr = (en: string, ptBr: string) => string;

function warning(code: string, tr: Tr): string {
  switch (code) {
    case "no_version_pinned":
      return tr("No version pinned: defaults are used", "Nenhuma versão fixada: usa os padrões");
    case "compose_without_services":
      return tr("Docker Compose found, no services declared", "Docker Compose encontrado, sem serviços declarados");
    default:
      return code;
  }
}

function stateLabel(state: string, tr: Tr): string {
  const labels: Record<string, string> = {
    requested: tr("waiting", "na fila"),
    preparing: tr("preparing", "preparando"),
    ready: tr("ready", "pronto"),
    closing: tr("closing", "encerrando"),
    closed: tr("closed", "encerrado"),
    failed: tr("failed", "falhou"),
  };
  return labels[state] ?? state;
}

function Commands({ title, items, tip }: { title: string; items: Command[]; tip?: string }) {
  if (!items.length) return null;
  return (
    <section className="space-y-1">
      <h3 className="flex items-center gap-1 text-xs font-bold text-muted">
        {title}
        {tip && <InfoTip label={title}>{tip}</InfoTip>}
      </h3>
      <ul className="space-y-1">
        {items.map((c) => (
          <li key={`${c.dir ?? ""}:${c.run}`} className="flex flex-wrap items-baseline gap-x-2 text-[13px]">
            <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-xs">
              {c.dir && c.dir !== "." ? `${c.dir}: ` : ""}
              {c.run}
            </code>
            {c.source && <span className="text-xs text-subtle">{c.source}</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Details({ view }: { view: EnvironmentView }) {
  const { tr } = useI18n();
  const env = view.environment;
  const tools = Object.entries(env.tools);
  const last = view.last_workspace;
  return (
    <div className="space-y-4">
      <p className="text-xs text-muted">
        {tr("Default branch at", "Branch padrão em")} <code className="font-mono">{view.sha.slice(0, 7)}</code>
      </p>
      {env.warnings.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {env.warnings.map((w) => (
            <Badge key={w} tone="yellow">
              {warning(w, tr)}
            </Badge>
          ))}
        </div>
      )}
      <section className="space-y-1">
        <h3 className="flex items-center gap-1 text-xs font-bold text-muted">
          {tr("Toolchain", "Ferramentas")}
          <InfoTip label={tr("About the toolchain", "Sobre as ferramentas")}>
            {tr(
              "Versions come from the repository's own files; .kubbi/workspace.yaml overrides them.",
              "As versões vêm dos arquivos do próprio repositório; o .kubbi/workspace.yaml tem prioridade.",
            )}
          </InfoTip>
        </h3>
        {tools.length === 0 ? (
          <p className="text-[13px] text-subtle">{tr("Nothing detected.", "Nada detectado.")}</p>
        ) : (
          <table className="text-[13px]">
            <tbody>
              {tools.map(([name, spec]) => (
                <tr key={name} className="border-b border-border-soft/70 last:border-b-0">
                  <td className="py-1 pr-8 font-bold">{name}</td>
                  <td className="py-1 pr-8 font-mono">{spec.version}</td>
                  <td className="py-1 text-xs text-subtle">{spec.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <Commands title={tr("Installs", "Instalações")} items={env.installs} />
      {env.setup && <Commands title={tr("Setup", "Preparação")} items={[{ run: env.setup, source: ".kubbi/workspace.yaml" }]} />}
      <Commands
        title={tr("Checks", "Verificações")}
        items={env.checks.length ? env.checks : env.hints.filter((h) => !h.source?.startsWith(".github/")).slice(0, 5)}
        tip={tr("The AI's code must pass these before it is published.", "O código da IA precisa passar nelas antes de ser publicado.")}
      />
      {env.services.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-xs font-bold text-muted">{tr("Services", "Serviços")}</h3>
          <div className="flex flex-wrap gap-1.5">
            {env.services.map((s) => (
              <Badge key={s.name}>{`${s.name} · ${s.image}`}</Badge>
            ))}
          </div>
        </section>
      )}
      <section className="space-y-1">
        <h3 className="text-xs font-bold text-muted">{tr("Last workspace", "Último workspace")}</h3>
        {last === null ? (
          <p className="text-[13px] text-subtle">{tr("None yet.", "Nenhum ainda.")}</p>
        ) : (
          <p className="flex flex-wrap items-center gap-2 text-[13px]">
            <Badge tone={last.state === "failed" ? "critical" : "gray"}>{stateLabel(last.state, tr)}</Badge>
            <span>{last.kind === "code" ? tr("code", "código") : tr("reading", "leitura")}</span>
            {last.prepare_seconds != null && <span className="text-muted">{tr(`prepared in ${last.prepare_seconds} s`, `preparado em ${last.prepare_seconds} s`)}</span>}
            {last.error && <span className="text-muted">— {last.error}</span>}
          </p>
        )}
      </section>
    </div>
  );
}

export function EnvironmentsPage() {
  const { tr } = useI18n();
  useTitle(tr("Environments", "Ambientes"));
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const repos = useQuery({ queryKey: ["environments", "repos", q, page], queryFn: ({ signal }) => environments.repos(q.trim(), page * PAGE, signal) });
  const view = useQuery({
    queryKey: ["environments", "view", selected],
    queryFn: ({ signal }) => environments.view(selected ?? "", signal),
    enabled: selected !== null,
    retry: false,
    staleTime: 60_000,
  });
  const total = repos.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  return (
    <>
      <PageHeader title={tr("Environments", "Ambientes")} />
      <PageBody className="grid max-w-6xl gap-5 lg:grid-cols-[minmax(0,320px)_1fr]">
        <Panel title={tr("Repositories", "Repositórios")}>
          <div className="relative mb-2">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-subtle" aria-hidden="true" />
            <Input
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setPage(0);
              }}
              placeholder={tr("Search", "Buscar")}
              aria-label={tr("Search repositories", "Buscar repositórios")}
              className="pl-8"
            />
          </div>
          {repos.data === undefined ? (
            repos.error ? <ErrorBox error={repos.error} /> : <LoadingRows rows={4} />
          ) : repos.data.data.length === 0 ? (
            <p className="py-3 text-[13px] text-subtle">{tr("No repositories.", "Nenhum repositório.")}</p>
          ) : (
            <ul className="-mx-1">
              {repos.data.data.map((r) => (
                <li key={r.full_name}>
                  <button
                    type="button"
                    onClick={() => setSelected(r.full_name)}
                    aria-current={selected === r.full_name}
                    className={cn("w-full truncate rounded-lg px-2 py-1.5 text-left font-mono text-[13px] hover:bg-surface-2", selected === r.full_name && "bg-primary-soft text-primary-fg")}
                  >
                    {r.full_name}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {pages > 1 && (
            <div className="flex items-center justify-end gap-2 pt-2 text-xs text-muted">
              <Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
                {tr("Previous", "Anterior")}
              </Button>
              <span>
                {page + 1} / {pages}
              </span>
              <Button size="sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
                {tr("Next", "Próxima")}
              </Button>
            </div>
          )}
        </Panel>
        <Panel title={selected ?? tr("Environment", "Ambiente")}>
          {selected === null ? (
            <EmptyState icon={<Container className="size-5" aria-hidden="true" />} title={tr("Pick a repository", "Escolha um repositório")} message={tr("See what the AI's workspace installs and runs.", "Veja o que o workspace da IA instala e roda.")} />
          ) : view.data === undefined ? (
            view.error ? <ErrorBox error={view.error} /> : <LoadingRows rows={5} />
          ) : (
            <Details view={view.data} />
          )}
        </Panel>
      </PageBody>
    </>
  );
}
