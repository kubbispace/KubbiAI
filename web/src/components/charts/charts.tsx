import type { ReactNode } from "react";
import { tr, useI18n } from "../../i18n";
import { columnPath, fmt, Frame, type LegendItem, shortDate, TipRow } from "./frame";

/* ---------- Line (burndown) ---------- */

export interface LineSeries {
  name: string;
  color: string;
  values: (number | null)[];
  /** Guide line (ideal): thinner, muted. */
  guide?: boolean;
}

export function LineChart({ label, dates, series, unit, endLabel }: { label: string; dates: string[]; series: LineSeries[]; unit: string; endLabel?: boolean }) {
  const max = Math.max(1, ...series.flatMap((s) => s.values.filter((v): v is number => v !== null)));
  return (
    <Frame
      label={label}
      count={dates.length}
      xOf={(i, { plot }) => plot.left + (dates.length < 2 ? (plot.right - plot.left) / 2 : (i / (dates.length - 1)) * (plot.right - plot.left))}
      yMax={max}
      xLabels={dates.map(shortDate)}
      tip={(i) => (
        <>
          <p className="pb-1 font-bold">{shortDate(dates[i] ?? "")}</p>
          {series.map((s) => (
            <TipRow key={s.name} color={s.color} shape={s.guide ? "guide" : "line"} value={`${fmt(s.values[i])} ${unit}`} name={s.name} />
          ))}
        </>
      )}
    >
      {({ plot, y, cursor }) => {
        const x = (i: number) => plot.left + (dates.length < 2 ? (plot.right - plot.left) / 2 : (i / (dates.length - 1)) * (plot.right - plot.left));
        return series.map((s) => {
          const points = s.values.map((v, i) => (v === null ? null : ([x(i), y(v)] as const)));
          const path = points.reduce((d, p, i) => (p ? `${d}${d && points[i - 1] ? "L" : "M"}${p[0]},${p[1]}` : d), "");
          const lastIndex = points.reduce((last, p, i) => (p ? i : last), -1);
          const last = lastIndex >= 0 ? points[lastIndex] : null;
          return (
            <g key={s.name}>
              <path d={path} fill="none" strokeWidth={s.guide ? 1.5 : 2} strokeLinejoin="round" strokeLinecap="round" style={{ stroke: `var(${s.color})` }} className={s.guide ? "opacity-70" : undefined} />
              {!s.guide && last && <circle cx={last[0]} cy={last[1]} r={4} strokeWidth={2} className="stroke-surface" style={{ fill: `var(${s.color})` }} />}
              {!s.guide && cursor !== null && points[cursor] && <circle cx={points[cursor]?.[0]} cy={points[cursor]?.[1]} r={4} strokeWidth={2} className="stroke-surface" style={{ fill: `var(${s.color})` }} />}
              {endLabel && !s.guide && last && (
                <text x={last[0] + 8} y={last[1]} dy="0.32em" className="fill-fg text-xs font-bold tabular-nums">
                  {fmt(s.values[lastIndex])}
                </text>
              )}
            </g>
          );
        });
      }}
    </Frame>
  );
}

/* ---------- Columns (velocity, throughput) ---------- */

export interface ColumnSeries {
  name: string;
  color: string;
  values: number[];
}

export function ColumnChart({ label, categories, series, unit, valueOnCap, integer }: { label: string; categories: string[]; series: ColumnSeries[]; unit: string; valueOnCap?: boolean; integer?: boolean }) {
  const max = Math.max(1, ...series.flatMap((s) => s.values));
  const n = series.length;
  return (
    <Frame
      label={label}
      count={categories.length}
      crosshair={false}
      integer={integer}
      xOf={(i, { plot }) => plot.left + ((i + 0.5) / Math.max(1, categories.length)) * (plot.right - plot.left)}
      yMax={max}
      xLabels={categories}
      tip={(i) => (
        <>
          <p className="pb-1 font-bold">{categories[i]}</p>
          {series.map((s) => (
            <TipRow key={s.name} color={s.color} shape="rect" value={`${fmt(s.values[i])} ${unit}`} name={s.name} />
          ))}
        </>
      )}
    >
      {({ plot, y, cursor }) => {
        const band = (plot.right - plot.left) / Math.max(1, categories.length);
        const bar = Math.min(24, (band * 0.7 - 2 * (n - 1)) / n);
        const group = bar * n + 2 * (n - 1);
        return categories.map((c, i) => {
          const start = plot.left + i * band + (band - group) / 2;
          return (
            <g key={`${c}-${start}`}>
              {cursor === i && <rect x={plot.left + i * band} y={plot.top} width={band} height={plot.bottom - plot.top} className="fill-hover" />}
              {series.map((s, k) => {
                const v = s.values[i] ?? 0;
                const x = start + k * (bar + 2);
                return (
                  <g key={s.name}>
                    <path d={columnPath(x, bar, y(0), y(v))} style={{ fill: `var(${s.color})` }} />
                    {valueOnCap && v > 0 && (
                      <text x={x + bar / 2} y={y(v) - 5} textAnchor="middle" className="fill-muted text-xs font-semibold tabular-nums">
                        {fmt(v)}
                      </text>
                    )}
                  </g>
                );
              })}
            </g>
          );
        });
      }}
    </Frame>
  );
}

/* ---------- Stacked areas (CFD) ---------- */

export interface Band {
  name: string;
  color: string;
  /** Token of the label ink inside the band (white or near-black by the fill's lightness). */
  ink: string;
  counts: number[];
}

/** Bands stacked bottom-up in the given order (put "done" first so it sits at the bottom). */
export function StackedArea({ label, dates, bands }: { label: string; dates: string[]; bands: Band[] }) {
  const { tr: localize } = useI18n();
  const totals = dates.map((_, i) => bands.reduce((sum, b) => sum + (b.counts[i] ?? 0), 0));
  const max = Math.max(1, ...totals);
  const xOf = (i: number, plot: { left: number; right: number }) => plot.left + (dates.length < 2 ? 0 : (i / (dates.length - 1)) * (plot.right - plot.left));
  return (
    <Frame
      label={label}
      count={dates.length}
      integer
      xOf={(i, { plot }) => xOf(i, plot)}
      yMax={max}
      xLabels={dates.map(shortDate)}
      tip={(i) => (
        <>
          <p className="pb-1 font-bold">
            {shortDate(dates[i] ?? "")} · {fmt(totals[i])} {localize("items", "itens")}
          </p>
          {[...bands].reverse().map((b) => (
            <TipRow key={b.name} color={b.color} shape="rect" value={fmt(b.counts[i])} name={b.name} />
          ))}
        </>
      )}
    >
      {({ plot, y }) => {
        const lower = dates.map(() => 0);
        const shapes: ReactNode[] = [];
        // Labels go on top of every band (a later band would paint over an earlier label).
        const labels: ReactNode[] = [];
        for (const b of bands) {
          const upper = lower.map((l, i) => l + (b.counts[i] ?? 0));
          const top = upper.map((v, i) => `${i ? "L" : "M"}${xOf(i, plot)},${y(v)}`).join("");
          const bottom = [...lower]
            .map((v, i) => [xOf(i, plot), y(v)] as const)
            .reverse()
            .map(([x, yy]) => `L${x},${yy}`)
            .join("");
          const last = dates.length - 1;
          const mid = ((upper[last] ?? 0) + (lower[last] ?? 0)) / 2;
          const tall = y(lower[last] ?? 0) - y(upper[last] ?? 0) >= 16;
          shapes.push(<path key={b.name} d={`${top}${bottom}Z`} style={{ fill: `var(${b.color})` }} className="stroke-surface" strokeWidth={1} />);
          if (tall)
            labels.push(
              <text key={`${b.name}-label`} x={plot.right - 6} y={y(mid)} dy="0.32em" textAnchor="end" className="text-xs font-bold" style={{ fill: `var(${b.ink})` }}>
                {b.name}
              </text>,
            );
          for (let i = 0; i < lower.length; i++) lower[i] = upper[i] ?? 0;
        }
        return [...shapes, ...labels];
      }}
    </Frame>
  );
}

/* ---------- Scatter (cycle time) ---------- */

export interface ScatterPoint {
  id: string;
  label: string;
  date: string;
  value: number;
}

export function Scatter({ label, points, unit, guides, color }: { label: string; points: ScatterPoint[]; unit: string; guides: { name: string; value: number | null | undefined }[]; color: string }) {
  const { tr: localize } = useI18n();
  const sorted = [...points].sort((a, b) => a.date.localeCompare(b.date));
  const times = sorted.map((p) => Date.parse(p.date));
  const min = Math.min(...times);
  const span = Math.max(1, Math.max(...times) - min);
  const max = Math.max(1, ...sorted.map((p) => p.value), ...guides.map((g) => g.value ?? 0));
  const xOf = (i: number, plot: { left: number; right: number }) => plot.left + 8 + (((times[i] ?? min) - min) / span) * (plot.right - plot.left - 16);
  return (
    <Frame
      label={label}
      count={sorted.length}
      crosshair={false}
      xOf={(i, { plot }) => xOf(i, plot)}
      yMax={max}
      xLabels={sorted.map((p, i) => (i > 0 && shortDate(sorted[i - 1]?.date ?? "") === shortDate(p.date) ? "" : shortDate(p.date)))}
      tip={(i) => {
        const p = sorted[i];
        return p ? (
          <>
            <p className="pb-1 font-bold">
              <span className="font-mono">{p.id}</span> · {shortDate(p.date)}
            </p>
            <p className="line-clamp-2 text-muted">{p.label}</p>
            <TipRow color={color} shape="dot" value={`${fmt(p.value)} ${unit}`} name={localize("duration", "duração")} />
          </>
        ) : null;
      }}
    >
      {({ plot, y, cursor }) => (
        <>
          {mergeGuides(guides).map((g) => (
            <g key={g.name}>
              <line x1={plot.left} x2={plot.right} y1={y(g.value)} y2={y(g.value)} className="stroke-muted" strokeWidth={1} />
              <text x={plot.right} y={y(g.value) - 4} textAnchor="end" className="fill-muted text-xs font-semibold tabular-nums">
                {g.name}: {fmt(g.value)} {unit}
              </text>
            </g>
          ))}
          {sorted.map((p, i) => (
            <circle key={p.id} cx={xOf(i, plot)} cy={y(p.value)} r={cursor === i ? 6 : 4} strokeWidth={2} className="stroke-surface" style={{ fill: `var(${color})` }} />
          ))}
        </>
      )}
    </Frame>
  );
}

/** Guides at the same value share one line and one label ("50% and 85%"). */
function mergeGuides(guides: { name: string; value: number | null | undefined }[]): { name: string; value: number }[] {
  const out: { name: string; value: number }[] = [];
  for (const g of guides) {
    if (g.value === null || g.value === undefined) continue;
    const same = out.find((o) => Math.abs(o.value - (g.value as number)) < 1e-9);
    if (same) same.name = `${same.name} ${tr("and", "e")} ${g.name}`;
    else out.push({ name: g.name, value: g.value });
  }
  return out;
}

export type { LegendItem };
