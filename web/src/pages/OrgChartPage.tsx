import { Network } from "lucide-react";
import type { ReactNode } from "react";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { ErrorBox, LoadingRows } from "../components/QueryState";
import { LinkButton } from "../components/ui/button";
import { useSession } from "../context/session";
import { useI18n } from "../i18n";
import { useTitle } from "../lib/useTitle";
import { OrgChart } from "./org-chart/OrgChart";
import { useOrgUnits } from "./org-chart/useOrg";

/** Chart body shared by /organograma and the "Org chart" view of Products & teams. */
export function OrgChartView({ toolbar }: { toolbar?: (controls: ReactNode) => ReactNode }) {
  const { tr } = useI18n();
  const { me } = useSession();
  const { units, error, refetch } = useOrgUnits();
  if (units === undefined) {
    return <div className="px-6 py-6">{error ? <ErrorBox error={error} onRetry={refetch} /> : <LoadingRows rows={8} />}</div>;
  }
  if (!units.some((unit) => unit.teams.length)) {
    return (
      <EmptyState
        icon={<Network className="size-5" />}
        title={tr("The org chart comes from GitHub", "O organograma vem do GitHub")}
        message={
          me.admin
            ? tr("Install the organization GitHub App in Integrations.", "Instale o GitHub App da organização em Integrações.")
            : tr("Connect your GitHub account and ask an admin to install the GitHub App.", "Conecte o seu GitHub e peça a um admin para instalar o GitHub App.")
        }
        action={
          <LinkButton to="/integracoes" variant="solid">
            {tr("Open Integrations", "Abrir Integrações")}
          </LinkButton>
        }
      />
    );
  }
  return <OrgChart units={units} toolbar={toolbar} />;
}

export function OrgChartPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.org_chart"));
  return (
    <div className="flex h-dvh min-h-0 flex-col">
      <PageHeader title={t("nav.org_chart")} />
      <OrgChartView
        toolbar={(controls) => (
          <div className="flex items-center justify-between gap-3 border-b border-border-soft bg-surface px-4 py-2 md:px-6">
            <p className="hidden text-xs text-muted sm:block">{tr("Click a person to see their teams and items.", "Clique numa pessoa para ver times e cards.")}</p>
            {controls}
          </div>
        )}
      />
    </div>
  );
}
