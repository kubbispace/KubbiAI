// ADR 0012: the platform draws every block with its own charts; no model-written script runs here.
import { CircleAlert, Lock } from "lucide-react";
import type { DashboardBlock, DashboardData } from "../../api/dashboards";
import { ColumnChart, LineChart } from "../../components/charts/charts";
import { ChartCard, fmt } from "../../components/charts/frame";
import { Markdown } from "../../components/Markdown";
import { StatusDot } from "../../components/StatusDot";
import { getLocale, tr, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { edgeLabel } from "./shared";

// The categorical slots in fixed order (the server caps a block at 8 series and sorts them by name,
// so a series keeps its color when a filter changes the others).
const COLORS = ["--series-1", "--series-2", "--series-3", "--series-4", "--series-5", "--series-6", "--series-7", "--series-8"];

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/;
const EDGE_KEY = /^(zone|edge)[-_]?\d+$/i;

function heading(field: string): string {
  switch (field) {
    case "@timestamp":
      return tr("When", "Quando");
    case "count":
      return tr("Count", "Quantidade");
    case "total":
      return "Total";
    case "_edge":
      return "Edge";
    case "host.name":
      return "Host";
    case "user.name":
      return tr("User", "Usuário");
    case "source.ip":
      return tr("Source IP", "IP de origem");
    case "destination.ip":
      return tr("Destination IP", "IP de destino");
    case "event.action":
      return tr("Action", "Ação");
    case "event.outcome":
      return tr("Outcome", "Resultado");
    case "message":
      return tr("Message", "Mensagem");
    default:
      return field.charAt(0).toUpperCase() + field.slice(1);
  }
}

function cellText(cell: string | number | null, field?: string, edgeKeys?: Set<string>): string {
  if (typeof cell === "string" && ISO.test(cell)) {
    const at = new Date(cell);
    if (!Number.isNaN(at.getTime())) return at.toLocaleString(getLocale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  if (cell === null || cell === undefined) return "—";
  const text = String(cell);
  return field === "_edge" || edgeKeys?.has(text) || EDGE_KEY.test(text) ? edgeLabel(text) : text;
}

/** A column chart whose category names would collide in half a row takes the whole row. */
function needsRow(block: DashboardBlock): boolean {
  const data = block.dados;
  if (block.tipo !== "colunas" || !data || !("series" in data) || data.tempo) return false;
  const longest = Math.max(0, ...data.x.map((x) => String(x).length));
  return data.x.length * Math.max(longest, 4) > 60;
}

function errorText(code?: string): string {
  switch (code) {
    case "sem_acesso":
      return tr("No access: you do not have a connection to the tool for this query.", "Sem acesso: você não tem conexão com a ferramenta desta consulta.");
    case "ocupado":
      return tr("The tool is busy right now. Try refreshing shortly.", "A ferramenta está ocupada agora. Tente atualizar em instantes.");
    case "sem_edges":
      return tr("None of the edges selected in the filter are in this query.", "Nenhum dos edges escolhidos no filtro está nesta consulta.");
    case "formato":
      return tr("The query response is missing the fields used by this block.", "A resposta da consulta não tem os campos que este bloco usa.");
    default:
      return tr("The query failed.", "A consulta falhou.");
  }
}

function hourLabel(seconds: number, multiDay: boolean, daily: boolean, locale: string): string {
  const at = new Date(seconds * 1000);
  const day = at.toLocaleDateString(locale, { day: "2-digit", month: "2-digit" });
  if (daily) return day;
  const hour =
    locale === "pt-BR"
      ? `${String(at.getHours()).padStart(2, "0")}h${at.getMinutes() ? String(at.getMinutes()).padStart(2, "0") : ""}`
      : `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;
  return multiDay ? `${day} ${hour}` : hour;
}

function BlockError({ block, query }: { block: DashboardBlock; query?: DashboardData["queries"][number] }) {
  useI18n();
  const Icon = block.erro === "sem_acesso" ? Lock : CircleAlert;
  const detail = block.erro === "erro" && query?.erro ? ` (${query.erro})` : "";
  return (
    <div className="grid min-h-32 place-items-center px-4 py-6 text-center text-[13px] text-muted">
      <p className="flex max-w-sm items-start gap-2">
        <Icon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{errorText(block.erro) + detail}</span>
      </p>
    </div>
  );
}

function Kpi({ block, query, stale }: { block: DashboardBlock; query?: DashboardData["queries"][number]; stale?: boolean }) {
  const { tr: t2 } = useI18n();
  const value = block.dados && "valor" in block.dados ? block.dados.valor : null;
  return (
    <section aria-label={block.titulo} className={cn("rounded-card border border-border-soft bg-surface px-4 py-3 transition-opacity", stale && "opacity-50")}>
      <p className="truncate text-xs font-semibold text-muted">{block.titulo}</p>
      {block.erro ? (
        <p className="pt-1 text-[13px] text-muted" title={errorText(block.erro)}>
          {block.erro === "sem_acesso" ? t2("No access", "Sem acesso") : t2("Unavailable", "Indisponível")}
        </p>
      ) : (
        <p className="truncate pt-1 text-2xl font-black tabular-nums">{fmt(value, 2)}</p>
      )}
      {block.subtitulo && <p className="truncate pt-0.5 text-xs text-muted">{block.subtitulo}</p>}
      {query?.status === "parcial" && !block.erro && <p className="pt-0.5 text-xs text-yellow-fg">{t2("Partial: an edge did not respond.", "Parcial: algum edge não respondeu.")}</p>}
    </section>
  );
}

function Table({ head, rows, edgeKeys }: { head: string[]; rows: (string | number | null)[][]; edgeKeys?: Set<string> }) {
  const { tr: t2 } = useI18n();
  return (
    <div className="max-h-96 overflow-auto">
      <table className="w-full text-[13px] tabular-nums">
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} scope="col" className="sticky top-0 border-b border-border-soft bg-surface px-2 py-1.5 text-left text-xs font-bold whitespace-nowrap text-muted">
                {heading(h)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, r) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: rows of a computed table have no id
            <tr key={r} className="border-b border-border-soft/70">
              {row.map((cell, i) => (
                <td key={head[i] ?? i} className={cn("px-2 py-1.5 whitespace-nowrap", typeof cell === "number" ? "text-right font-mono text-xs" : i === 0 && "font-mono text-xs")}>
                  {typeof cell === "number" ? fmt(cell, 2) : cellText(cell, head[i], edgeKeys)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <p className="py-6 text-center text-[13px] text-muted">{t2("Nothing in this window.", "Nada nesta janela.")}</p>}
    </div>
  );
}

function Chart({ block, stale, edgeKeys }: { block: DashboardBlock; stale?: boolean; edgeKeys?: Set<string> }) {
  const { locale, tr: t2 } = useI18n();
  const data = block.dados;
  if (!data || !("series" in data)) return null;
  const legend = data.series.length > 1 ? data.series.map((s, i) => ({ name: s.nome, color: COLORS[i % COLORS.length] as string, shape: (block.tipo === "linha" ? "line" : "rect") as "line" | "rect" })) : undefined;
  const xs = data.x as number[];
  const multiDay = data.tempo && xs.length > 1 && (xs[xs.length - 1] ?? 0) - (xs[0] ?? 0) >= 86_400;
  const daily = data.tempo && (data.intervalo ?? 0) >= 86_400;
  const labels = data.tempo ? xs.map((x) => hourLabel(x, multiDay, daily, locale)) : (data.x as string[]).map((x) => (edgeKeys?.has(x) || EDGE_KEY.test(x) ? edgeLabel(x) : x));
  const table = {
    caption: block.titulo,
    head: ["", ...data.series.map((s) => s.nome)],
    rows: labels.map((label, i) => [label, ...data.series.map((s) => s.valores[i] ?? 0)]),
  };
  const series = data.series.map((s, i) => ({ name: s.nome, color: COLORS[i % COLORS.length] as string, values: s.valores }));
  return (
    <ChartCard title={block.titulo} subtitle={block.subtitulo ?? undefined} legend={legend} stale={stale} table={table} empty={!labels.length ? t2("Nothing in this window.", "Nada nesta janela.") : undefined}>
      {block.tipo === "linha" ? <LineChart label={block.titulo} dates={labels} unit="" series={series} /> : <ColumnChart label={block.titulo} categories={labels} unit="" series={series} valueOnCap={data.series.length === 1 && labels.length <= 12} integer />}
    </ChartCard>
  );
}

function Panel({ block, query, stale }: { block: DashboardBlock; query?: DashboardData["queries"][number]; stale?: boolean }) {
  const edgeKeys = query?.edges ? new Set(Object.keys(query.edges)) : undefined;
  if (!block.erro && block.dados && "series" in block.dados) return <Chart block={block} stale={stale} edgeKeys={edgeKeys} />;
  return (
    <section aria-label={block.titulo} className={cn("rounded-card border border-border-soft bg-surface p-4 transition-opacity", stale && "opacity-50")}>
      {block.tipo !== "texto" && (
        <header className="pb-3">
          <h3 className="text-sm font-extrabold">{block.titulo}</h3>
          {block.subtitulo && <p className="text-xs text-muted">{block.subtitulo}</p>}
        </header>
      )}
      {block.erro ? (
        <BlockError block={block} query={query} />
      ) : block.dados && "texto" in block.dados ? (
        <Markdown source={block.dados.texto} className="text-[13px]" />
      ) : block.dados && "colunas" in block.dados ? (
        <Table head={block.dados.colunas} rows={block.dados.linhas} edgeKeys={edgeKeys} />
      ) : null}
    </section>
  );
}

/** The blocks in order: consecutive numbers share a row of tiles; the rest go in a two-column grid. */
export function Blocks({ data, stale, wide }: { data: DashboardData; stale?: boolean; wide?: boolean }) {
  const queries = new Map(data.queries.map((q) => [q.id, q]));
  const groups: { kind: "kpi" | "panel"; blocks: DashboardBlock[] }[] = [];
  for (const block of data.blocks) {
    const kind = block.tipo === "numero" ? "kpi" : "panel";
    const last = groups[groups.length - 1];
    if (last && last.kind === kind) last.blocks.push(block);
    else groups.push({ kind, blocks: [block] });
  }
  return (
    <div className="space-y-4">
      {groups.map((group, g) =>
        group.kind === "kpi" ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: groups follow the definition's order
          <div key={g} className="grid grid-cols-2 gap-3 xl:grid-cols-4">
            {group.blocks.map((block, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: blocks follow the definition's order
              <Kpi key={i} block={block} query={block.consulta ? queries.get(block.consulta) : undefined} stale={stale} />
            ))}
          </div>
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: groups follow the definition's order
          <div key={g} className={cn("grid grid-cols-[minmax(0,1fr)] gap-4", wide ? "xl:grid-cols-2" : "2xl:grid-cols-2")}>
            {group.blocks.map((block, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: blocks follow the definition's order
              <div key={i} className={cn("min-w-0", (block.largura === 2 || needsRow(block)) && (wide ? "xl:col-span-2" : "2xl:col-span-2"))}>
                <Panel block={block} query={block.consulta ? queries.get(block.consulta) : undefined} stale={stale} />
              </div>
            ))}
          </div>
        ),
      )}
    </div>
  );
}

/** How each edge answered, across the dashboard's queries (the worst status wins). */
export function EdgeStatus({ data, stale }: { data: DashboardData; stale?: boolean }) {
  const { tr: t2 } = useI18n();
  const order = ["failed", "skipped", "partial", "successful"];
  const edges = new Map<string, { status: string; took: number | null; error?: string | null }>();
  for (const query of data.queries) {
    for (const [edge, detail] of Object.entries(query.edges ?? {})) {
      const known = edges.get(edge);
      if (!known || order.indexOf(detail.status) < order.indexOf(known.status)) edges.set(edge, detail);
    }
  }
  if (!edges.size) return null;
  const tone = (s: string) => (s === "successful" ? "green" : s === "partial" ? "yellow" : s === "failed" ? "critical" : "gray") as "green" | "yellow" | "critical" | "gray";
  const label: Record<string, string> = { successful: "ok", partial: t2("partial", "parcial"), skipped: t2("skipped", "pulado"), failed: t2("failed", "falhou") };
  const reason: Record<string, string> = { executor_offline: t2("worker offline", "executor offline"), no_connection: t2("no connection", "sem conexão"), "tool_busy:backpressure": t2("busy", "ocupado") };
  return (
    <section aria-label={t2("Response per edge", "Resposta de cada edge")} className={cn("flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs transition-opacity", stale && "opacity-50")}>
      {[...edges.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([edge, d]) => (
          <span key={edge} className="inline-flex items-center gap-1.5 text-muted">
            <StatusDot tone={tone(d.status)} />
            <span className="font-mono font-semibold text-fg">{edgeLabel(edge)}</span>
            {label[d.status] ?? d.status}
            {d.took !== null && d.took !== undefined && d.status !== "skipped" && <span className="font-mono">{d.took} ms</span>}
            {d.error && <span>· {reason[d.error] ?? d.error}</span>}
          </span>
        ))}
    </section>
  );
}
