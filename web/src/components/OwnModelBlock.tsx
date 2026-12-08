import { useQuery } from "@tanstack/react-query";
import { Bot, Link2, Plus } from "lucide-react";
import { useState } from "react";
import { authName, KIND_LABEL, models } from "../api/models";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { isMissing, messageOf } from "../lib/errors";
import { InfoTip } from "./InfoTip";
import { ProviderDialog } from "./ProviderDialog";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";

/** Onboarding (Keys): optional "use your own model", in the same provider dialog, without leaving the step. */
export function OwnModelBlock() {
  const { tr } = useI18n();
  const { me } = useSession();
  const providers = useQuery({ queryKey: ["models", "providers"], queryFn: ({ signal }) => models.providers(signal), retry: false });
  const policy = useQuery({ queryKey: ["models", "policy"], queryFn: ({ signal }) => models.policy(signal), retry: false, staleTime: 60_000 });
  const toast = useToast();
  const [adding, setAdding] = useState(false);
  const [connecting, setConnecting] = useState(false);
  // OpenRouter's own flow: the person creates a key for KubbiAI there, with their limit and expiry.
  const openrouter = policy.data?.auth_kinds?.personal?.includes("openrouter_oauth") ?? false;
  const connect = async () => {
    setConnecting(true);
    try {
      window.location.assign((await models.openrouterStart()).url);
    } catch (error) {
      toast.error(messageOf(error));
      setConnecting(false);
    }
  };
  if (isMissing(providers.error)) return null;
  const mine = (providers.data ?? []).filter((p) => p.scope === "personal" && (!p.owner || p.owner === me.subject));
  return (
    <section aria-label={tr("Use your own model", "Usar o seu próprio modelo")} className="rounded-card bg-surface p-4 shadow-card">
      <div className="flex items-start gap-3">
        <Bot className="mt-0.5 size-5 shrink-0 text-primary-fg" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="font-bold">
            {tr("Use your own model", "Usar o seu próprio modelo")} <span className="font-normal text-subtle">({tr("optional", "opcional")})</span>{" "}
            <InfoTip label={tr("About personal models", "Sobre o modelo próprio")}>
              {tr("Your API key stays encrypted on the platform and applies to runs you trigger, wherever policy permits.", "A chave fica cifrada na plataforma e vale nas execuções que você dispara, onde a política permitir.")}
            </InfoTip>
          </p>
          <p className="text-[13px] text-muted">{tr("OpenRouter, Anthropic, OpenAI, or any OpenAI-compatible endpoint.", "OpenRouter, Anthropic, OpenAI ou endpoint compatível com OpenAI.")}</p>
        </div>
      </div>
      {mine.length > 0 && (
        <ul className="mt-3 space-y-1">
          {mine.map((p) => (
            <li key={String(p.id)} className="flex items-center gap-2 text-[13px]">
              <span className="font-semibold">{p.name}</span>
              <span className="text-xs text-muted">{KIND_LABEL(p.kind, p.base_url)}</span>
              {p.auth === "openrouter_oauth" && <Badge tone="outline">{authName(p.auth)}</Badge>}
              {p.credential_old && <Badge tone="yellow">{tr("rotate key", "trocar chave")}</Badge>}
              {p.catalog_error ? <Badge tone="critical">{tr("catalog error", "catálogo com erro")}</Badge> : p.catalog_fetched_at ? <Badge tone="outline">{tr("catalog synced", "catálogo lido")}</Badge> : null}
              {p.has_credential ? <Badge tone="green">{tr("key saved", "chave salva")}</Badge> : <Badge tone="yellow">{tr("no key", "sem chave")}</Badge>}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        {openrouter && (
          <Button size="sm" variant="solid" busy={connecting} icon={<Link2 className="size-3.5" aria-hidden="true" />} onClick={() => void connect()}>
            {tr("Connect OpenRouter", "Conectar OpenRouter")}
          </Button>
        )}
        <Button size="sm" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setAdding(true)}>
          {tr("Paste a key", "Colar uma chave")}
        </Button>
      </div>
      {adding && <ProviderDialog fixedScope="personal" onClose={() => setAdding(false)} />}
    </section>
  );
}
