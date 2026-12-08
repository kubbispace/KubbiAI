import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { type ModelChoice, models } from "../api/models";
import { GoogleChatLogo, SlackLogo } from "../components/brand/logos";
import { ContactButtons } from "../components/ContactButtons";
import { InfoTip } from "../components/InfoTip";
import { ModelPicker } from "../components/ModelPicker";
import { PageBody, PageHeader, Panel } from "../components/PageHeader";
import { ProfileDialog } from "../components/ProfileDialog";
import { OwnModelBlock } from "../components/OwnModelBlock";
import { InlineError } from "../components/QueryState";
import { Button } from "../components/ui/button";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { isMissing } from "../lib/errors";
import { queryClient } from "../lib/queries";
import { useTitle } from "../lib/useTitle";
import { MyComputers } from "./integrations/CodeRunners";

/** Profile and contact: what the team sees and how they reach you (Slack, Google Chat). */
function ProfilePanel() {
  const { tr } = useI18n();
  const { me, myName } = useSession();
  const [editing, setEditing] = useState(false);
  return (
    <Panel title={tr("Profile & contact", "Perfil e contato")}>
      <div className="space-y-3 text-[13px]">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
          <dt className="text-muted">{tr("Name", "Nome")}</dt>
          <dd className="font-semibold">{myName}</dd>
          <dt className="text-muted">{tr("Email", "E-mail")}</dt>
          <dd>{me.email || <span className="text-subtle">—</span>}</dd>
          <dt className="flex items-center gap-1.5 text-muted">
            <SlackLogo className="size-3.5" /> Slack
          </dt>
          <dd className="font-mono text-[13px]">{me.slack_user_id || <span className="font-sans text-subtle">{tr("not set", "não informado")}</span>}</dd>
          <dt className="flex items-center gap-1.5 text-muted">
            <GoogleChatLogo className="size-3.5" /> Google Chat
          </dt>
          <dd>{me.chat_email || <span className="text-subtle">{tr("not set", "não informado")}</span>}</dd>
        </dl>
        <div className="flex flex-wrap items-center gap-3 border-t border-border-soft pt-3">
          <Button size="sm" onClick={() => setEditing(true)}>
            {tr("Edit profile", "Editar perfil")}
          </Button>
          <span className="text-xs text-muted">{tr("How others see your buttons:", "Assim os outros veem os seus botões:")}</span>
          <ContactButtons compact subject={me.subject} name={myName} />
        </div>
      </div>
      {editing && <ProfileDialog onClose={() => setEditing(false)} />}
    </Panel>
  );
}

/** Personal preferences: profile and contact, default model (the second step of the resolution, after an explicit choice). */
export function PreferencesPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.preferences"));
  const toast = useToast();
  const pref = useQuery({ queryKey: ["models", "preference"], queryFn: ({ signal }) => models.preference(signal), retry: false });
  const [choice, setChoice] = useState<ModelChoice | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // Back from OpenRouter's site: say how it went once, then clean the address.
  const [params, setParams] = useSearchParams();
  const openrouter = params.get("openrouter");
  useEffect(() => {
    if (!openrouter) return;
    if (openrouter === "connected") toast.success(tr("OpenRouter connected: your key is saved.", "OpenRouter conectado: sua chave foi salva."));
    else toast.error(tr(`OpenRouter was not connected (${openrouter}).`, `O OpenRouter não foi conectado (${openrouter}).`));
    void queryClient.invalidateQueries({ queryKey: ["models"] });
    setParams({}, { replace: true });
  }, [openrouter, setParams, toast, tr]);
  useEffect(() => {
    if (pref.data !== undefined) setChoice(pref.data?.provider_id != null && pref.data?.model ? pref.data : null);
  }, [pref.data]);
  const dirty = JSON.stringify(choice ?? null) !== JSON.stringify(pref.data?.provider_id != null && pref.data?.model ? pref.data : null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await models.putPreference(choice);
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      toast.success(
        choice
          ? tr(`Your default model is now ${choice.model}.`, `Seu modelo padrão agora é ${choice.model}.`)
          : tr("You are back to using the team or organization default.", "Você volta a usar o padrão do time ou da organização."),
      );
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <PageHeader title={t("nav.preferences")} />
      <PageBody className="max-w-3xl space-y-5">
        <ProfilePanel />
        <Panel
          title={
            <>
              {tr("Default model", "Modelo padrão")}{" "}
              <InfoTip label={tr("About default model", "Sobre o modelo padrão")}>
                {tr(
                  "Order: inline choice, this preference, team default, organization default. When policy disallows your provider, the allowed default applies.",
                  "Ordem: escolha na hora, esta preferência, padrão do time, padrão da organização. Onde a política não aceita o seu provedor, vale o padrão permitido.",
                )}
              </InfoTip>
            </>
          }
        >
          <div className="space-y-3 text-[13px]">
            <p className="text-muted">{tr("Used when you do not pick a model inline.", "Usado quando você não escolhe um modelo na hora.")}</p>
            {isMissing(pref.error) ? (
              <p className="text-subtle">{tr("Model preference is not yet available in this environment.", "A preferência de modelo ainda não está disponível neste ambiente.")}</p>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <ModelPicker area="personal" value={choice} onChange={setChoice} defaultLabel={tr("Team / organization default", "Padrão do time / organização")} />
                <Button variant="solid" size="sm" busy={busy} disabled={!dirty} onClick={() => void save()}>
                  {t("common.save")}
                </Button>
              </div>
            )}
            <InlineError error={error} />
          </div>
        </Panel>
        <OwnModelBlock />
        <Panel title={tr("My computer", "Meu computador")}>
          <MyComputers />
        </Panel>
      </PageBody>
    </>
  );
}
