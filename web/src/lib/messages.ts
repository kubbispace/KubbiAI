// Texts for people, not for the implementation (no "gateway", "runtime", config names).
import { getLocale, tr } from "../i18n";

/** A feature the server of this environment does not have yet (dynamic for live locale switching). */
export function unavailable(): string {
  return tr(
    "Not yet available in this environment. Contact your administrator.",
    "Ainda não disponível neste ambiente. Fale com o administrador.",
  );
}

/** A feature the server of this environment does not have yet. */
export const UNAVAILABLE = "Not yet available in this environment. Contact your administrator.";

/** "1 item" / "3 items": `plural(n, "item", "items")`. */
export function plural(count: number, one: string, other: string): string {
  const locale = getLocale();
  const rule = new Intl.PluralRules(locale).select(count);
  return `${count.toLocaleString(locale)} ${rule === "one" ? one : other}`;
}
