import { useSyncExternalStore } from "react";
import { EN, type MessageKey } from "./en";
import { PT_BR } from "./pt-BR";

export type Locale = "en" | "pt-BR";
export type { MessageKey };

export const SUPPORTED_LOCALES: { code: Locale; label: string }[] = [
  { code: "en", label: "English" },
  { code: "pt-BR", label: "Português (BR)" },
];

const STORAGE_KEY = "kubbiai.locale";
const CATALOGS: Record<Locale, Record<MessageKey, string>> = {
  en: EN,
  "pt-BR": PT_BR,
};

function readInitialLocale(): Locale {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === "en" || saved === "pt-BR") return saved;
  } catch {
    // Storage unavailable (private mode or test harness).
  }
  return "en";
}

let currentLocale: Locale = typeof window === "undefined" ? "en" : readInitialLocale();
const listeners = new Set<() => void>();

export function applyLocale(locale: Locale): void {
  if (typeof document !== "undefined") {
    document.documentElement.lang = locale;
  }
}

export function getLocale(): Locale {
  return currentLocale;
}

export function setLocale(next: Locale): void {
  if (next === currentLocale) return;
  currentLocale = next;
  try {
    window.localStorage.setItem(STORAGE_KEY, next);
  } catch {
    // Ignore storage quota / privacy errors.
  }
  applyLocale(next);
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function interpolate(template: string, vars?: Record<string, string | number>): string {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (_, key: string) => (key in vars ? String(vars[key]) : `{${key}}`));
}

/** Translate a typed message key using the current locale (defaults to English). */
export function t(key: MessageKey, vars?: Record<string, string | number>, locale: Locale = currentLocale): string {
  const table = CATALOGS[locale] ?? EN;
  return interpolate(table[key] ?? EN[key], vars);
}

/** Inline bilingual helper for specialized page copy (English default, pt-BR when selected). */
export function tr(en: string, ptBr: string, locale: Locale = currentLocale): string {
  return locale === "pt-BR" ? ptBr : en;
}

/** Reactive i18n hook backed by useSyncExternalStore (no extra provider required). */
export function useI18n() {
  const locale = useSyncExternalStore(subscribe, getLocale, () => "en" as Locale);
  return {
    locale,
    setLocale,
    t: (key: MessageKey, vars?: Record<string, string | number>) => t(key, vars, locale),
    tr: (en: string, ptBr: string) => tr(en, ptBr, locale),
  };
}
