// ADR 0012: pieces shared by the dashboards list, the dashboard page and its dialogs.
import { Building2, Clock, Database, Flame, Lock, Shield, Users } from "lucide-react";
import type { DashboardSummary, Refresh } from "../../api/dashboards";
import { Badge } from "../../components/ui/badge";
import { tr, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";

export const REFRESH_LABEL: Record<Refresh, string> = {
  get manual() {
    return tr("Manual", "Manual");
  },
  get "5min"() {
    return tr("Every 5 min", "A cada 5 min");
  },
  get "15min"() {
    return tr("Every 15 min", "A cada 15 min");
  },
  get "1h"() {
    return tr("Every hour", "A cada hora");
  },
};

export const REFRESH_MS: Record<Refresh, number | false> = { manual: false, "5min": 300_000, "15min": 900_000, "1h": 3_600_000 };

export const edgeLabel = (key: string) => key.toUpperCase();

/** Days until a temporary dashboard expires (at least 1 while it exists). */
export function daysLeft(iso: string | null): number | null {
  if (!iso) return null;
  return Math.max(1, Math.ceil((Date.parse(iso) - Date.now()) / 86_400_000));
}

/** Saved for good, or temporary (made in a chat, gone after 7 days unless saved). */
export function LifeBadge({ dashboard }: { dashboard: Pick<DashboardSummary, "saved" | "expires_at"> }) {
  const { tr: t2 } = useI18n();
  return dashboard.saved ? (
    <Badge tone="green">{t2("Saved", "Salvo")}</Badge>
  ) : (
    <Badge tone="yellow" icon={<Clock className="size-3" aria-hidden="true" />}>
      {t2("Temporary", "Temporário")} · {daysLeft(dashboard.expires_at)} d
    </Badge>
  );
}

export function sharingText(dashboard: DashboardSummary): { icon: typeof Lock; short: string; long: string } {
  if (!dashboard.saved) return { icon: Lock, short: tr("Only you", "Só você"), long: tr("Only you (temporary)", "Só você (temporário)") };
  if (dashboard.org_view) return { icon: Building2, short: tr("Everyone in KubbiAI Cloud", "Toda a KubbiAI Cloud"), long: tr("Everyone in KubbiAI Cloud", "Toda a KubbiAI Cloud") };
  const team = dashboard.team_name ? tr(`Team ${dashboard.team_name}`, `Time ${dashboard.team_name}`) : tr("Team", "Time");
  if (!dashboard.shares.length) return { icon: Users, short: tr("Team", "Time"), long: team };
  return { icon: Users, short: tr("People & teams", "Pessoas e times"), long: `${team} + ${dashboard.shares.map((s) => s.name).join(", ")}` };
}

export function SharingLabel({ dashboard, compact }: { dashboard: DashboardSummary; compact?: boolean }) {
  const { tr: t2 } = useI18n();
  const { icon: Icon, short, long } = sharingText(dashboard);
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-xs text-muted" title={t2(`Visible to: ${long}`, `Quem vê: ${long}`)}>
      <Icon className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="truncate">{compact ? short : long}</span>
    </span>
  );
}

export function RunAsLabel() {
  const { tr: t2 } = useI18n();
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-muted" title={t2("Each person sees only what their own permissions allow", "Cada pessoa vê só o que as próprias permissões deixam")}>
      <Shield className="size-3.5" aria-hidden="true" /> {t2("Data runs with viewer's access", "Dados com o acesso de quem abre")}
    </span>
  );
}

export function SourceChip({ source }: { source: DashboardSummary["sources"][number] }) {
  const { tr: t2 } = useI18n();
  const Icon = source.conector === "elk" ? Database : Flame;
  const where =
    source.edges === "todos"
      ? t2("all edges", "todos os edges")
      : source.edges
        ? source.edges.length > 2
          ? `${source.edges.length} edges`
          : source.edges.map(edgeLabel).join(", ")
        : t2(`connection ${source.conexao}`, `conexão ${source.conexao}`);
  return (
    <span className="inline-flex max-w-full items-center gap-1.5 overflow-hidden rounded-md border border-border-soft px-1.5 py-0.5 text-xs text-muted">
      <Icon className="size-3 shrink-0" aria-hidden="true" />
      <span className="truncate">
        {source.conector.toUpperCase()} · {source.acao}
      </span>
      <span className="shrink-0 font-mono text-[11px] text-subtle">{where}</span>
    </span>
  );
}

export function TeamBadge({ team, className }: { team: string | null; className?: string }) {
  if (!team) return null;
  return (
    <Badge tone="outline" className={cn("shrink-0", className)}>
      {team}
    </Badge>
  );
}
