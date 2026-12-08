// Own SVG charts (no library: nothing injects <style>, colours come from CSS tokens in index.css).
// Rules from the dataviz method: one axis, hairline recessive grid, 2px lines, <=24px bars with a
// 4px rounded data end, legend for >=2 series, tooltips that never gate (every chart has a table).
import { type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject, useEffect, useId, useRef, useState } from "react";
import { getLocale, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";

export const MARGIN = { top: 12, right: 16, bottom: 28, left: 40 };

export function useWidth<T extends HTMLElement>(fallback = 640): [RefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) setWidth(Math.max(280, Math.round(w)));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** Clean ticks from 0 to ≥ max (1, 2, 2.5, 5 × 10^n steps). */
export function niceTicks(max: number, count = 4, integer = false): number[] {
  if (!Number.isFinite(max) || max <= 0) return [0, 1];
  const raw = max / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const steps = integer ? [1, 2, 5, 10] : [1, 2, 2.5, 5, 10];
  const step = Math.max(integer ? 1 : 0, (steps.find((m) => m * power >= raw) ?? 10) * power);
  const ticks: number[] = [];
  for (let v = 0; v <= max + step * 0.001; v += step) ticks.push(Number(v.toFixed(6)));
  if ((ticks[ticks.length - 1] ?? 0) < max) ticks.push(Number(((ticks[ticks.length - 1] ?? 0) + step).toFixed(6)));
  return ticks;
}

export const fmt = (n: number | null | undefined, digits = 1) =>
  n === null || n === undefined || !Number.isFinite(n) ? "—" : n.toLocaleString(getLocale(), { maximumFractionDigits: digits });

export const shortDate = (iso: string) => {
  const [, m, d] = iso.slice(0, 10).split("-");
  if (!d || !m) return iso;
  return getLocale() === "pt-BR" ? `${d}/${m}` : `${m}/${d}`;
};

/* ---------- Legend and keys ---------- */

export interface LegendItem {
  name: string;
  /** CSS colour token, e.g. "--series-1". */
  color: string;
  shape: "line" | "rect" | "dot" | "guide";
}

export function Key({ color, shape }: { color: string; shape: LegendItem["shape"] }) {
  if (shape === "rect") return <span className="inline-block size-2.5 shrink-0 rounded-[2px]" style={{ background: `var(${color})` }} />;
  if (shape === "dot") return <span className="inline-block size-2 shrink-0 rounded-full" style={{ background: `var(${color})` }} />;
  return <span className={cn("inline-block h-0.5 w-3.5 shrink-0 rounded-full", shape === "guide" && "opacity-70")} style={{ background: `var(${color})` }} />;
}

export function Legend({ items }: { items: LegendItem[] }) {
  const { tr } = useI18n();
  if (items.length < 2) return null;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted" aria-label={tr("Legend", "Legenda")}>
      {items.map((item) => (
        <li key={item.name} className="flex items-center gap-1.5">
          <Key color={item.color} shape={item.shape} />
          {item.name}
        </li>
      ))}
    </ul>
  );
}

/* ---------- Card with chart/table switch ---------- */

export interface TableSpec {
  caption: string;
  head: string[];
  rows: (string | number)[][];
}

export function ChartCard({
  title,
  subtitle,
  legend,
  table,
  children,
  stale,
  empty,
}: {
  title: string;
  subtitle?: ReactNode;
  legend?: LegendItem[];
  table: TableSpec;
  children: ReactNode;
  /** Refetching: keep the frame, dim it. */
  stale?: boolean;
  empty?: ReactNode;
}) {
  const { tr } = useI18n();
  const [asTable, setAsTable] = useState(false);
  return (
    <section aria-label={title} className="rounded-card border border-border-soft bg-surface p-4">
      <header className="flex items-start gap-3 pb-1">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-extrabold">{title}</h3>
          {subtitle && <p className="text-xs text-muted">{subtitle}</p>}
        </div>
        <button
          type="button"
          aria-pressed={asTable}
          onClick={() => setAsTable(!asTable)}
          className="h-7 rounded-md border border-border-soft px-2 text-xs font-semibold text-muted hover:bg-hover"
        >
          {asTable ? tr("View chart", "Ver gráfico") : tr("View table", "Ver tabela")}
        </button>
      </header>
      <div className="min-h-5 pb-2">{legend && <Legend items={legend} />}</div>
      <div className={cn("transition-opacity", stale && "opacity-50")}>
        {empty ? (
          <div className="grid h-48 place-items-center text-[13px] text-muted">{empty}</div>
        ) : asTable ? (
          <div className="max-h-80 overflow-auto">
            <table className="w-full text-[13px] tabular-nums">
              <caption className="sr-only">{table.caption}</caption>
              <thead>
                <tr>
                  {table.head.map((h) => (
                    <th key={h} scope="col" className="sticky top-0 border-b border-border-soft bg-surface px-2 py-1.5 text-left text-xs font-bold text-muted">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {table.rows.map((row) => (
                  <tr key={row.join("|")} className="border-b border-border-soft/70">
                    {row.map((cell, i) => (
                      <td key={`${table.head[i]}-${String(cell)}`} className={cn("px-2 py-1", typeof cell === "number" && "text-right font-mono text-[13px]")}>
                        {typeof cell === "number" ? fmt(cell) : cell}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}

/* ---------- Plot frame: axis, grid, cursor, tooltip ---------- */

export interface FrameApi {
  width: number;
  height: number;
  plot: { left: number; right: number; top: number; bottom: number };
  y: (v: number) => number;
  cursor: number | null;
}

/**
 * Index-based plot: `count` positions on the x axis (`xOf(i)` in plot pixels), one y scale from 0.
 * The pointer snaps to the nearest index (crosshair); arrows move it by keyboard; the tooltip lists
 * every series at that index (`tip(i)`).
 */
export function Frame({
  label,
  count,
  xOf,
  yMax,
  xLabels,
  yFormat = (v) => fmt(v, 2),
  height = 240,
  crosshair = true,
  integer,
  tip,
  children,
}: {
  label: string;
  count: number;
  xOf: (i: number, api: Omit<FrameApi, "cursor">) => number;
  yMax: number;
  /** Labels shown under the axis (thinned to fit). */
  xLabels: string[];
  yFormat?: (v: number) => string;
  height?: number;
  crosshair?: boolean;
  /** Counts: ticks on whole numbers only. */
  integer?: boolean;
  tip: (i: number) => ReactNode;
  children: (api: FrameApi) => ReactNode;
}) {
  const { tr } = useI18n();
  const [ref, width] = useWidth<HTMLDivElement>();
  const [cursor, setCursor] = useState<number | null>(null);
  const tipId = useId();
  const ticks = niceTicks(yMax, 4, integer);
  const top = ticks[ticks.length - 1] ?? 1;
  const plot = { left: MARGIN.left, right: width - MARGIN.right, top: MARGIN.top, bottom: height - MARGIN.bottom };
  const y = (v: number) => plot.bottom - (v / top) * (plot.bottom - plot.top);
  const base = { width, height, plot, y };
  const xs = Array.from({ length: count }, (_, i) => xOf(i, base));
  const every = Math.max(1, Math.ceil(count / Math.max(2, Math.floor((plot.right - plot.left) / 64))));

  const nearest = (px: number) => {
    let best = 0;
    let gap = Number.POSITIVE_INFINITY;
    xs.forEach((x, i) => {
      if (Math.abs(x - px) < gap) {
        gap = Math.abs(x - px);
        best = i;
      }
    });
    return best;
  };
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    if (count) setCursor(nearest(e.clientX - box.left));
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!count) return;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      setCursor((c) => Math.min(count - 1, Math.max(0, (c ?? (e.key === "ArrowRight" ? -1 : count)) + (e.key === "ArrowRight" ? 1 : -1))));
    } else if (e.key === "Home") setCursor(0);
    else if (e.key === "End") setCursor(count - 1);
    else if (e.key === "Escape") setCursor(null);
  };
  const cx = cursor !== null ? xs[cursor] : undefined;
  const tipLeft = cx !== undefined ? Math.min(Math.max(cx + 12, 4), width - 196) : 0;

  return (
    <div ref={ref} className="relative">
      <div
        role="application"
        aria-label={tr(`${label}. Use arrow keys to browse values; the table has all numbers.`, `${label}. Use as setas para percorrer os valores; a tabela tem todos os números.`)}
        aria-describedby={cursor !== null ? tipId : undefined}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: role=application takes the arrow keys for the crosshair.
        tabIndex={0}
        onPointerMove={onMove}
        onPointerLeave={() => setCursor(null)}
        onFocus={() => setCursor((c) => c ?? (count ? count - 1 : null))}
        onBlur={() => setCursor(null)}
        onKeyDown={onKey}
        className="rounded-md outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
      >
        <svg width={width} height={height} aria-hidden="true" className="block overflow-visible">
          {ticks.map((t) => (
            <g key={t}>
              <line x1={plot.left} x2={plot.right} y1={y(t)} y2={y(t)} className={t === 0 ? "stroke-border" : "stroke-border-soft"} strokeWidth={1} />
              <text x={plot.left - 6} y={y(t)} dy="0.32em" textAnchor="end" className="fill-subtle text-xs tabular-nums">
                {yFormat(t)}
              </text>
            </g>
          ))}
          {xLabels.map((text, i) =>
            i % every === 0 || i === count - 1 ? (
              <text key={`${text}-${xs[i]}`} x={xs[i]} y={plot.bottom + 17} textAnchor="middle" className="fill-subtle text-xs tabular-nums">
                {text}
              </text>
            ) : null,
          )}
          {children({ ...base, cursor })}
          {crosshair && cx !== undefined && <line x1={cx} x2={cx} y1={plot.top} y2={plot.bottom} className="stroke-muted" strokeWidth={1} />}
        </svg>
      </div>
      {cursor !== null && cx !== undefined && (
        <div id={tipId} role="status" className="pointer-events-none absolute z-10 w-48 rounded-md border border-border-soft bg-surface px-2.5 py-2 text-xs shadow-pop" style={{ left: tipLeft, top: 4 }}>
          {tip(cursor)}
        </div>
      )}
    </div>
  );
}

/** Tooltip row: line key, value first (strong), name after. */
export function TipRow({ color, shape = "line", value, name }: { color: string; shape?: LegendItem["shape"]; value: string; name: string }) {
  return (
    <div className="flex items-center gap-1.5 py-0.5">
      <Key color={color} shape={shape === "rect" ? "line" : shape} />
      <span className="font-mono font-bold tabular-nums">{value}</span>
      <span className="truncate text-muted">{name}</span>
    </div>
  );
}

/** Column path with a 4px rounded data end and a square base. */
export function columnPath(x: number, w: number, y0: number, y1: number): string {
  const h = y0 - y1;
  if (h <= 0) return "";
  const r = Math.min(4, w / 2, h);
  return `M${x},${y0} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + w - r} Q${x + w},${y1} ${x + w},${y1 + r} V${y0} Z`;
}
