// Models (docs/model-credentials.md): providers by scope, catalog, policy and, for admins, the keyless
// connections. Its own page so people find it; personal keys also live in Preferences › My model.
import { PageHeader } from "../../components/PageHeader";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { useTitle } from "../../lib/useTitle";
import { ModelsSection } from "../ModelsSection";
import { ConnectionsSection } from "./ConnectionsSection";

export function ModelsPage() {
  const { tr } = useI18n();
  const { me } = useSession();
  useTitle(tr("Models", "Modelos"));
  return (
    <>
      <PageHeader title={tr("Models", "Modelos")} />
      <div className="mx-4 my-4 space-y-6 md:mx-6">
        <div className="rounded-card bg-surface p-4 shadow-card">
          <ModelsSection />
        </div>
        {me.admin && (
          <div className="rounded-card bg-surface p-4 shadow-card">
            <ConnectionsSection />
          </div>
        )}
      </div>
    </>
  );
}
