import { CircleAlert, CircleCheck, Clock3, Pause, TimerOff } from "lucide-react";
import { useEffect, useState } from "react";
import type { SlaClock } from "../../api/work";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";

/** "2 h 15 min", "3 d 4 h", "40 min". */
export function duration(seconds: number): string {
  const s = Math.abs(Math.round(seconds));
  const d = Math.floor(s / 86_400);
  const h = Math.floor((s % 86_400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d} d${h ? ` ${h} h` : ""}`;
  if (h) return `${h} h${m ? ` ${m} min` : ""}`;
  return `${Math.max(1, m)} min`;
}

/** Re-render every 30 s so a running SLA clock counts down on screen. */
function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, [running]);
  return now;
}

const TONE = {
  ok: "bg-green-soft text-green-fg",
  warning: "bg-yellow-soft text-yellow-fg",
  breached: "bg-critical text-white",
  paused: "bg-gray-soft text-muted",
  met: "bg-green-soft text-green-fg",
} as const;

const RANK = { breached: 0, running: 1, paused: 2, met: 3 } as const;

/** The clock to show: an open one (breached first, then the soonest), else the last met. */
export function mainClock(sla: SlaClock[] | SlaClock | null | undefined): SlaClock | null {
  const list = Array.isArray(sla) ? sla : sla ? [sla] : [];
  return [...list].sort((a, b) => (RANK[a.state] ?? 9) - (RANK[b.state] ?? 9) || (a.due_at ?? "~").localeCompare(b.due_at ?? "~"))[0] ?? null;
}

/** SLA clock: green/yellow/red with icon and words (never colour alone); paused in Pending/Blocked. */
export function SlaBadge({ sla, compact, className }: { sla: SlaClock[] | SlaClock | null | undefined; compact?: boolean; className?: string }) {
  const { locale, tr } = useI18n();
  const clock = mainClock(sla);
  const running = clock?.state === "running";
  const now = useNow(running);
  if (!clock) return null;
  // Running and breached clocks count from due_at; a paused one shows the frozen remainder.
  const live = (running || clock.state === "breached") && clock.due_at;
  const remaining = live ? (Date.parse(clock.due_at as string) - now) / 1000 : clock.remaining_minutes != null ? clock.remaining_minutes * 60 : null;
  const goal = (clock.goal_minutes ?? 0) * 60;
  const state =
    clock.state === "met"
      ? "met"
      : clock.state === "paused"
        ? "paused"
        : clock.state === "breached" || (remaining !== null && remaining < 0)
          ? "breached"
          : remaining !== null && remaining <= Math.max(1800, goal * 0.2)
            ? "warning"
            : "ok";
  const Icon = state === "paused" ? Pause : state === "breached" ? TimerOff : state === "warning" ? CircleAlert : state === "met" ? CircleCheck : Clock3;
  const metric = clock.metric === "first_response" ? tr("first response", "primeira resposta") : tr("resolution", "resolução");
  const text =
    state === "met"
      ? tr("met", "cumprido")
      : remaining === null
        ? tr("no target", "sem prazo")
        : state === "breached"
          ? tr(`breached ${duration(remaining)} ago`, `estourado há ${duration(remaining)}`)
          : state === "paused"
            ? tr(`paused · ${duration(remaining)}`, `pausado · ${duration(remaining)}`)
            : tr(`${duration(remaining)} left`, `${duration(remaining)} restantes`);
  const dueFormatted = clock.due_at && state !== "paused" ? new Date(clock.due_at).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) : null;
  const title = tr(
    `${metric} SLA: ${text}${dueFormatted ? ` · due ${dueFormatted}` : ""}${state === "paused" ? " · clock paused while waiting" : ""}`,
    `SLA de ${metric}: ${text}${dueFormatted ? ` · vence ${dueFormatted}` : ""}${state === "paused" ? " · relógio parado enquanto o item está em espera" : ""}`,
  );
  return (
    <span title={title} className={cn("inline-flex h-5 shrink-0 items-center gap-1 rounded px-1.5 text-xs font-bold whitespace-nowrap", TONE[state], className)}>
      <Icon className="size-3" aria-hidden="true" />
      {compact ? <span className="sr-only">{tr(`${metric} SLA: `, `SLA de ${metric}: `)}</span> : "SLA "}
      {compact && state !== "met" && remaining !== null ? (state === "breached" ? `-${duration(remaining)}` : duration(remaining)) : text}
    </span>
  );
}
