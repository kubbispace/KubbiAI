import { useQuery } from "@tanstack/react-query";
import { BarChart3 } from "lucide-react";
import { useState } from "react";
import type { Id } from "../../api/types";
import { type Sprint, work } from "../../api/work";
import { ColumnChart, LineChart, Scatter, StackedArea } from "../../components/charts/charts";
import { ChartCard, fmt, shortDate } from "../../components/charts/frame";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { ErrorBox } from "../../components/QueryState";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing } from "../../lib/errors";
import type { SchemaIndex } from "./model";

const ORD = ["--ord-5", "--ord-4", "--ord-3", "--ord-2", "--ord-1"];
const ORD_INK = ["--ord-ink-5", "--ord-ink-4", "--ord-ink-3", "--ord-ink-2", "--ord-ink-1"];

const since = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-card border border-border-soft bg-surface px-4 py-3">
      <p className="text-xs font-semibold text-muted">{label}</p>
      <p className="mt-0.5 text-2xl font-black">{value}</p>
      {hint && <p className="text-xs text-subtle">{hint}</p>}
    </div>
  );
}

const stateOf = (q: { error: unknown; isFetching: boolean; data: unknown }) => ({ missing: isMissing(q.error), stale: q.isFetching && q.data !== undefined });

/** Reports of the team: burndown, velocity, cycle/lead time, CFD and throughput (all from the item history). */
/** Percentile of a sorted copy (nearest rank). */
function percentile(values: number[], p: number): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1))] ?? null;
}

export function Reports({ teamId, sprints, index }: { teamId: Id; sprints: Sprint[]; index: SchemaIndex }) {
  const { t, tr } = useI18n();
  const [days, setDays] = useState(30);
  const [metric, setMetric] = useState<"cycle" | "lead">("cycle");
  const usable = sprints.filter((s) => s.state !== "planning");
  const [sprintId, setSprintId] = useState<string | null>(null);
  const sprint = usable.find((s) => String(s.id) === sprintId) ?? usable.find((s) => s.state === "active") ?? usable[usable.length - 1];
  const from = since(days);

  const periods = [
    { days: 30, label: tr("Last 30 days", "Últimos 30 dias") },
    { days: 90, label: tr("Last 90 days", "Últimos 90 dias") },
    { days: 180, label: tr("Last 180 days", "Últimos 180 dias") },
  ];
  const categoryBands: { id: string; name: string }[] = [
    { id: "backlog", name: "Backlog" },
    { id: "todo", name: tr("To do", "A fazer") },
    { id: "progress", name: tr("In progress", "Em andamento") },
    { id: "waiting", name: tr("Waiting", "Aguardando") },
    { id: "done", name: tr("Done", "Concluído") },
  ];

  const burndown = useQuery({ queryKey: ["work", "report", "burndown", String(sprint?.id)], queryFn: ({ signal }) => work.burndown(sprint?.id ?? 0, signal), enabled: Boolean(sprint), retry: false });
  const velocity = useQuery({ queryKey: ["work", "report", "velocity", String(teamId)], queryFn: ({ signal }) => work.velocity(teamId, signal), retry: false });
  const cycle = useQuery({ queryKey: ["work", "report", "cycle", String(teamId), from], queryFn: ({ signal }) => work.cycleTime(teamId, from, signal), retry: false, placeholderData: (prev) => prev });
  const cfd = useQuery({ queryKey: ["work", "report", "cfd", String(teamId), from], queryFn: ({ signal }) => work.cfd(teamId, from, signal), retry: false, placeholderData: (prev) => prev });
  const throughput = useQuery({ queryKey: ["work", "report", "throughput", String(teamId), from], queryFn: ({ signal }) => work.throughput(teamId, from, signal), retry: false, placeholderData: (prev) => prev });

  if ([velocity, cycle, cfd, throughput].every((q) => isMissing(q.error))) {
    return (
      <EmptyState
        icon={<BarChart3 className="size-5" />}
        title={tr("Reports unavailable", "Relatórios indisponíveis")}
        message={tr("Contact your environment administrator.", "Fale com o administrador do ambiente.")}
      />
    );
  }

  const vel = (velocity.data?.sprints ?? []).map((sp, i) => ({ name: sp.name, committed: velocity.data?.committed[i] ?? 0, completed: velocity.data?.completed[i] ?? 0 }));
  const lastThree = vel.slice(-3);
  const avgVelocity = lastThree.length ? lastThree.reduce((n, r) => n + r.completed, 0) / lastThree.length : null;
  const weeks = (throughput.data?.buckets ?? []).map((b, i) => ({ start: b, count: throughput.data?.values[i] ?? 0 }));
  const doneInPeriod = weeks.reduce((n, p) => n + p.count, 0);
  const cycleItems = (cycle.data?.items ?? []).map((r) => ({ ...r, title: r.title ?? index.type(r.type)?.name ?? r.key }));
  const cycleDays = cycleItems.map((r) => r.cycle_days).filter((v): v is number => v !== null && v !== undefined);
  const leadDays = cycleItems.map((r) => r.lead_days);
  const stats = { cycle_p50: percentile(cycleDays, 50), cycle_p85: percentile(cycleDays, 85), lead_p50: percentile(leadDays, 50), lead_p85: percentile(leadDays, 85) };
  const bd = burndown.data;
  const pts = (bd?.days ?? []).map((date, i) => ({ date, remaining: bd?.remaining[i] ?? null, ideal: bd?.ideal[i] ?? null, scope: bd?.scope?.[i] ?? null }));
  const unit = "pts";
  // CFD: statuses folded into five ordered bands (waiting statuses apart), done at the bottom; ordinal ramp.
  const bandOf = (status: string, category: string) =>
    category === "done" ? "done" : category === "cancelled" ? null : index.status(status)?.waiting ? "waiting" : category === "in_progress" ? "progress" : category === "todo" ? "todo" : "backlog";
  const cfdDays = cfd.data?.days ?? [];
  const folded = categoryBands.map((band) => ({
    ...band,
    counts: cfdDays.map((_, d) => (cfd.data?.series ?? []).filter((s) => bandOf(s.status, s.category) === band.id).reduce((n, s) => n + (s.values[d] ?? 0), 0)),
  })).filter((band) => band.counts.some((v) => v > 0));
  const cfdSeries = folded;
  const bands = [...folded].reverse().map((s, i) => ({ name: s.name, color: ORD[i] ?? "--ord-1", ink: ORD_INK[i] ?? "--ord-ink-1", counts: s.counts }));

  return (
    <div className="space-y-4 px-4 py-4 md:px-6">
      <div className="flex flex-wrap items-center gap-2" role="toolbar" aria-label={tr("Report filters", "Filtros dos relatórios")}>
        {periods.map((p) => (
          <button
            key={p.days}
            type="button"
            aria-pressed={days === p.days}
            onClick={() => setDays(p.days)}
            className={cn("h-7 rounded-md border px-2.5 text-[13px] font-semibold", days === p.days ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted hover:bg-hover")}
          >
            {p.label}
          </button>
        ))}
        {usable.length > 0 && (
          <label className="ml-2 flex items-center gap-1.5 text-[13px] text-muted">
            {tr("Burndown sprint", "Sprint do burndown")}
            <select value={sprint ? String(sprint.id) : ""} onChange={(e) => setSprintId(e.target.value)} className="h-7 rounded-md border border-border-soft bg-surface px-1.5 text-[13px] text-fg">
              {usable.map((s) => (
                <option key={String(s.id)} value={String(s.id)}>
                  {s.name}
                  {s.state === "active" ? tr(" (active)", " (ativa)") : ""}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Tile label={tr("Completed in period", "Concluídos no período")} value={fmt(doneInPeriod, 0)} hint={tr(`since ${shortDate(from)}`, `desde ${shortDate(from)}`)} />
        <Tile
          label={tr("Cycle time (median)", "Tempo de ciclo (mediana)")}
          value={stats.cycle_p50 != null ? `${fmt(stats.cycle_p50)} d` : "—"}
          hint={stats.cycle_p85 != null ? tr(`85% within ${fmt(stats.cycle_p85)} d`, `85% em até ${fmt(stats.cycle_p85)} d`) : undefined}
        />
        <Tile
          label={tr("Lead time (median)", "Tempo total (mediana)")}
          value={stats.lead_p50 != null ? `${fmt(stats.lead_p50)} d` : "—"}
          hint={stats.lead_p85 != null ? tr(`85% within ${fmt(stats.lead_p85)} d`, `85% em até ${fmt(stats.lead_p85)} d`) : undefined}
        />
        <Tile
          label={tr("Average velocity", "Velocidade média")}
          value={avgVelocity !== null ? `${fmt(avgVelocity)} pts` : "—"}
          hint={
            lastThree.length
              ? lastThree.length === 1
                ? tr("last sprint", "última sprint")
                : tr(`last ${lastThree.length} sprints`, `últimas ${lastThree.length} sprints`)
              : tr("no completed sprints", "sem sprints concluídas")
          }
        />
      </div>

      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-2">
        <ChartCard
          title={sprint ? tr(`Sprint burndown · ${sprint.name}`, `Burndown da sprint · ${sprint.name}`) : tr("Sprint burndown", "Burndown da sprint")}
          subtitle={
            sprint
              ? tr(
                  `${unit === "pts" ? "Points" : "Items"} remaining per day until ${shortDate(sprint.end_date ?? "")}.`,
                  `${unit === "pts" ? "Pontos" : "Itens"} restantes por dia até ${shortDate(sprint.end_date ?? "")}.`,
                )
              : tr("Start a sprint in the Backlog to view the burndown.", "Comece uma sprint no Backlog para ver o burndown.")
          }
          legend={[
            { name: tr("Remaining", "Restante"), color: "--series-1", shape: "line" },
            { name: "Ideal", color: "--viz-gray", shape: "guide" },
          ]}
          stale={stateOf(burndown).stale}
          empty={
            !sprint
              ? tr("No sprint started.", "Nenhuma sprint iniciada.")
              : burndown.error
                ? isMissing(burndown.error)
                  ? tr("Burndown unavailable in this environment.", "Burndown indisponível neste ambiente.")
                  : <ErrorBox error={burndown.error} />
                : !pts.length
                  ? burndown.isLoading
                    ? t("common.loading")
                    : tr("No data yet.", "Sem dados ainda.")
                  : undefined
          }
          table={{
            caption: tr("Daily burndown", "Burndown por dia"),
            head: [tr("Day", "Dia"), tr("Remaining", "Restante"), "Ideal", tr("Scope", "Escopo")],
            rows: pts.map((p) => [shortDate(p.date), p.remaining ?? "—", p.ideal ?? "—", p.scope ?? "—"]),
          }}
        >
          <LineChart
            label={tr("Sprint burndown", "Burndown da sprint")}
            dates={pts.map((p) => p.date)}
            unit={unit}
            endLabel
            series={[
              { name: "Ideal", color: "--viz-gray", values: pts.map((p) => p.ideal ?? null), guide: true },
              { name: tr("Remaining", "Restante"), color: "--series-1", values: pts.map((p) => p.remaining) },
            ]}
          />
        </ChartCard>

        <ChartCard
          title={tr("Velocity", "Velocidade")}
          subtitle={tr("Committed vs. completed points per sprint.", "Pontos comprometidos × concluídos por sprint.")}
          legend={[
            { name: tr("Committed", "Comprometido"), color: "--viz-gray", shape: "rect" },
            { name: tr("Completed", "Concluído"), color: "--series-1", shape: "rect" },
          ]}
          stale={stateOf(velocity).stale}
          empty={
            velocity.error
              ? isMissing(velocity.error)
                ? tr("Velocity unavailable in this environment.", "Velocidade indisponível neste ambiente.")
                : <ErrorBox error={velocity.error} />
              : !vel.length
                ? velocity.isLoading
                  ? t("common.loading")
                  : tr("Complete the first sprint to measure velocity.", "Conclua a primeira sprint para medir a velocidade.")
                : undefined
          }
          table={{ caption: tr("Velocity per sprint", "Velocidade por sprint"), head: ["Sprint", tr("Committed", "Comprometido"), tr("Completed", "Concluído")], rows: vel.map((r) => [r.name, r.committed, r.completed]) }}
        >
          <ColumnChart
            label={tr("Velocity per sprint", "Velocidade por sprint")}
            categories={vel.map((r) => r.name)}
            unit="pts"
            series={[
              { name: tr("Committed", "Comprometido"), color: "--viz-gray", values: vel.map((r) => r.committed) },
              { name: tr("Completed", "Concluído"), color: "--series-1", values: vel.map((r) => r.completed) },
            ]}
          />
        </ChartCard>

        <ChartCard
          title={metric === "cycle" ? tr("Cycle time", "Tempo de ciclo") : tr("Lead time", "Tempo total")}
          subtitle={
            <span className="inline-flex flex-wrap items-center gap-2">
              {metric === "cycle" ? tr('Days from "in progress" to done.', "Dias de “em andamento” até concluir.") : tr("Days from creation to done.", "Dias da criação até concluir.")}
              <span className="inline-flex rounded-md border border-border-soft p-0.5">
                {(["cycle", "lead"] as const).map((m) => (
                  <button key={m} type="button" aria-pressed={metric === m} onClick={() => setMetric(m)} className={cn("h-5 rounded px-1.5 text-xs font-semibold", metric === m ? "bg-hover text-fg" : "text-muted")}>
                    {m === "cycle" ? tr("Cycle", "Ciclo") : tr("Lead", "Total")}
                  </button>
                ))}
              </span>
            </span>
          }
          stale={stateOf(cycle).stale}
          empty={
            cycle.error
              ? isMissing(cycle.error)
                ? tr("Cycle time unavailable in this environment.", "Tempo de ciclo indisponível neste ambiente.")
                : <ErrorBox error={cycle.error} />
              : !cycleItems.length
                ? cycle.isLoading
                  ? t("common.loading")
                  : tr("No items completed in this period.", "Nenhum item concluído no período.")
                : undefined
          }
          table={{
            caption: tr("Duration per completed item", "Duração por item concluído"),
            head: [tr("Item", "Item"), tr("Title", "Título"), tr("Completed", "Concluído"), tr("Cycle (days)", "Ciclo (dias)"), tr("Lead (days)", "Total (dias)")],
            rows: cycleItems.map((r) => [r.key, r.title, shortDate(r.resolved_at), r.cycle_days ?? "—", r.lead_days]),
          }}
        >
          <Scatter
            label={metric === "cycle" ? tr("Cycle time per item", "Tempo de ciclo por item") : tr("Lead time per item", "Tempo total por item")}
            unit="d"
            color="--series-1"
            points={cycleItems.flatMap((r) => {
              const value = metric === "cycle" ? r.cycle_days : r.lead_days;
              return value === null || value === undefined ? [] : [{ id: r.key, label: r.title, date: r.resolved_at, value }];
            })}
            guides={[
              { name: "50%", value: metric === "cycle" ? stats.cycle_p50 : stats.lead_p50 },
              { name: "85%", value: metric === "cycle" ? stats.cycle_p85 : stats.lead_p85 },
            ]}
          />
        </ChartCard>

        <ChartCard
          title={tr("Cumulative flow", "Fluxo acumulado")}
          subtitle={
            <>
              {tr("Items by status category each day.", "Itens por categoria de status a cada dia.")}{" "}
              <InfoTip>{tr("Widening bands show where work is piling up.", "Faixas que engordam mostram onde o trabalho acumula.")}</InfoTip>
            </>
          }
          legend={[...bands].reverse().map((b) => ({ name: b.name, color: b.color, shape: "rect" as const }))}
          stale={stateOf(cfd).stale}
          empty={
            cfd.error
              ? isMissing(cfd.error)
                ? tr("Cumulative flow unavailable in this environment.", "Fluxo acumulado indisponível neste ambiente.")
                : <ErrorBox error={cfd.error} />
              : !cfdDays.length
                ? cfd.isLoading
                  ? t("common.loading")
                  : tr("No history in this period.", "Sem histórico no período.")
                : undefined
          }
          table={{
            caption: tr("Items by category and day", "Itens por categoria e dia"),
            head: [tr("Day", "Dia"), ...cfdSeries.map((s) => s.name)],
            rows: cfdDays.map((d, i) => [shortDate(d), ...cfdSeries.map((s) => s.counts[i] ?? 0)]),
          }}
        >
          <StackedArea label={tr("Cumulative flow", "Fluxo cumulativo")} dates={cfdDays} bands={bands} />
        </ChartCard>

        <ChartCard
          title={tr("Throughput", "Vazão")}
          subtitle={tr("Items completed per week.", "Itens concluídos por semana.")}
          stale={stateOf(throughput).stale}
          empty={
            throughput.error
              ? isMissing(throughput.error)
                ? tr("Throughput unavailable in this environment.", "Vazão indisponível neste ambiente.")
                : <ErrorBox error={throughput.error} />
              : !weeks.length
                ? throughput.isLoading
                  ? t("common.loading")
                  : tr("Nothing completed in this period.", "Nada concluído no período.")
                : undefined
          }
          table={{ caption: tr("Items completed per week", "Itens concluídos por semana"), head: [tr("Week of", "Semana de"), tr("Items", "Itens")], rows: weeks.map((p) => [shortDate(p.start), p.count]) }}
        >
          <ColumnChart integer label={tr("Weekly throughput", "Vazão semanal")} categories={weeks.map((p) => shortDate(p.start))} unit={tr("items", "itens")} valueOnCap series={[{ name: tr("Completed", "Concluídos"), color: "--series-1", values: weeks.map((p) => p.count) }]} />
        </ChartCard>
      </div>
    </div>
  );
}
