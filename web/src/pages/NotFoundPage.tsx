import { Compass } from "lucide-react";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { LinkButton } from "../components/ui/button";
import { useI18n } from "../i18n";
import { useTitle } from "../lib/useTitle";

export function NotFoundPage() {
  const { tr } = useI18n();
  useTitle(tr("Page not found", "Página não encontrada"));
  return (
    <>
      <PageHeader title={tr("Page not found", "Página não encontrada")} />
      <EmptyState
        icon={<Compass className="size-5" />}
        title={tr("This address does not exist", "Este endereço não existe")}
        message={tr("Return Home or press Ctrl+K to jump anywhere.", "Volte ao início ou use Ctrl+K para ir a qualquer tela.")}
        action={<LinkButton to="/" variant="solid">{tr("Go to Home", "Ir para o início")}</LinkButton>}
      />
    </>
  );
}
