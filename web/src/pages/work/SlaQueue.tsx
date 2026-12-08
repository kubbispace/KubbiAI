import { useQueries } from "@tanstack/react-query";
import { ShieldCheck, UserRound } from "lucide-react";
import { Link } from "react-router-dom";
import { type SlaRow, work } from "../../api/work";
import { Panel } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { isMissing } from "../../lib/errors";
import { SourceMark } from "../integrations/AlertSources";
import { SlaBadge } from "./sla";

/** Home: Incident/SIEM items whose SLA is at risk or breached, soonest first. Hidden when the gateway has no SLA yet. */
export function SlaQueue() {
  const { tr } = useI18n();
  const { nameOf, avatarOf, myTeams } = useSession();
  const queries = useQueries({
    queries: myTeams.map((team) => ({ queryKey: ["work", "sla", String(team.id)], queryFn: ({ signal }: { signal: AbortSignal }) => work.sla(team.id, signal), retry: false, refetchInterval: 60_000 })),
  });
  if (!myTeams.length || queries.every((q) => isMissing(q.error))) return null;
  const now = Date.now();
  const atRisk = (r: SlaRow) => {
    if (r.state === "breached") return true;
    if (r.state !== "running" || !r.due_at) return false;
    const left = (Date.parse(r.due_at) - now) / 1000;
    return left <= Math.max(1800, (r.goal_minutes ?? 0) * 60 * 0.2);
  };
  const loading = queries.some((q) => q.isLoading);
  const failed = queries.find((q) => q.error && !isMissing(q.error))?.error;
  const list = queries
    .flatMap((q) => q.data ?? [])
    .filter((r) => (!r.type || r.type === "incident" || r.type === "siem_alert") && atRisk(r))
    .sort((a, b) => (a.due_at ?? "").localeCompare(b.due_at ?? ""));
  const rows = { data: loading ? undefined : list, error: failed };
  return (
    <Panel title={tr("SLA at risk", "SLA em risco")} actions={<span className="font-mono text-xs text-subtle">{list.length}</span>} bodyClassName="p-0">
      {rows.data === undefined ? (
        <div className="p-3">{rows.error ? <ErrorBox error={rows.error} /> : <LoadingRows rows={3} />}</div>
      ) : list.length ? (
        <ul>
          {list.slice(0, 10).map((item) => (
            <li key={item.key} className="flex items-center gap-2.5 border-b border-border-soft/70 px-4 py-2 text-[13px] last:border-b-0">
              {/* Minimum, not fixed: "-23 h 59 min" is ~100 px and must never run over the source mark. */}
              <span className="min-w-[6.5rem] shrink-0">
                <SlaBadge sla={{ metric: item.metric, state: item.state, due_at: item.due_at, remaining_minutes: item.remaining_minutes, goal_minutes: item.goal_minutes }} compact className="tabular-nums" />
              </span>
              <span className="grid size-5 shrink-0 place-items-center" title={item.origin ? tr(`Alert from ${item.origin.name}`, `Alerta de ${item.origin.name}`) : tr("Opened manually", "Aberto manualmente")}>
                {item.origin ? <SourceMark kind={item.origin.kind} className="size-4" /> : <span className="size-1.5 rounded-full bg-border" aria-hidden="true" />}
              </span>
              <span className="min-w-0 flex-1">
                <Link to={`/itens/${encodeURIComponent(item.key)}`} className="block truncate font-semibold hover:text-primary-fg" title={item.title ?? item.key}>
                  {item.title ?? item.key}
                </Link>
                <span className="block truncate text-xs text-muted">
                  <span className="font-mono">{item.key}</span> · {item.metric === "first_response" ? tr("1st response", "1ª resposta") : tr("resolution", "resolução")}
                  {item.origin ? ` · ${item.origin.name}` : ` · ${tr("opened manually", "aberto manualmente")}`}
                </span>
              </span>
              {item.assignee ? (
                <Avatar name={item.assignee_person?.display_name ?? nameOf(item.assignee)} subject={item.assignee} src={item.assignee_person?.avatar_url ?? avatarOf(item.assignee)} size={20} />
              ) : (
                // Same size as an avatar, so the title keeps the width; red because an SLA at risk with no owner is the problem.
                <span className="grid size-5 shrink-0 place-items-center rounded-full border border-dashed border-critical-fg text-critical-fg" title={tr("Unassigned", "Sem responsável")}>
                  <UserRound className="size-3" aria-hidden="true" />
                  <span className="sr-only">{tr("Unassigned", "Sem responsável")}</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="flex items-center gap-2 px-4 py-3 text-[13px] text-muted">
          <ShieldCheck className="size-4 text-green-fg" aria-hidden="true" /> {tr("No incidents or SIEM alerts with SLA at risk.", "Nenhum incidente ou alerta SIEM com SLA em risco.")}
          {!list.some((r) => r.origin) && (
            <Link to="/integracoes" className="ml-auto text-xs font-bold text-primary-fg hover:underline">
              {tr("Connect ELK or CrowdStrike", "Conectar ELK ou CrowdStrike")}
            </Link>
          )}
        </p>
      )}
    </Panel>
  );
}
