import { getLocale, t } from "../i18n";

function parse(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parse(value);
  if (!date) return "—";
  return new Intl.DateTimeFormat(getLocale(), { dateStyle: "short", timeStyle: "short" }).format(date);
}

const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
];

export function formatRelative(value: string | null | undefined, now = Date.now()): string {
  const date = parse(value);
  if (!date) return "—";
  const seconds = Math.round((date.getTime() - now) / 1000);
  const relative = new Intl.RelativeTimeFormat(getLocale(), { numeric: "auto" });
  for (const [unit, size] of STEPS) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit);
  }
  return Math.abs(seconds) < 30 ? t("time.now") : relative.format(seconds, "second");
}

export function formatNumber(value: number | null | undefined): string {
  return typeof value === "number" ? new Intl.NumberFormat(getLocale()).format(value) : "—";
}

export function formatCents(value: number | null | undefined): string {
  if (typeof value !== "number") return "—";
  const locale = getLocale();
  const currency = locale === "pt-BR" ? "BRL" : "USD";
  return new Intl.NumberFormat(locale, { style: "currency", currency }).format(value / 100);
}

export function formatDuration(start: string | null | undefined, end: string | null | undefined): string {
  const a = parse(start);
  const b = parse(end);
  if (!a || !b) return "—";
  const seconds = Math.max(0, Math.round((b.getTime() - a.getTime()) / 1000));
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes} min ${seconds % 60} s` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

export function formatInterval(minutes: number): string {
  if (minutes < 60) return t("time.every_minutes", { minutes });
  if (minutes % 60 === 0) return minutes === 60 ? t("time.every_hour") : t("time.every_hours", { hours: minutes / 60 });
  return t("time.every_hours_minutes", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

export function firstName(name: string): string {
  return name.trim().split(/\s+/)[0] || name;
}

/** Only http(s) links are rendered as anchors; anything else stays text. */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url, window.location.origin);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

export function pretty(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") {
    try {
      return JSON.stringify(JSON.parse(value), null, 2);
    } catch {
      return value;
    }
  }
  return JSON.stringify(value, null, 2);
}
