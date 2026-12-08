import { useEffect, useState } from "react";
import { api, type ContactConfig } from "../api/platform";
import { GoogleChatLogo, SlackLogo } from "../components/brand/logos";
import { InfoTip } from "../components/InfoTip";
import { ProfileDialog } from "../components/ProfileDialog";
import { InlineError, LoadingRows } from "../components/QueryState";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Field, Input, Switch } from "../components/ui/field";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { isMissing } from "../lib/errors";
import { unavailable } from "../lib/messages";
import { contactKey, keys, queryClient, useContactConfig } from "../lib/queries";

/** Slack workspace IDs start with T (E for an Enterprise Grid organization). */
const TEAM_ID = /^[TE][A-Z0-9]{2,30}$/;
const WORKSPACE_URL = /^https:\/\/([a-z0-9-]+\.)?slack\.com$/i;

/** Refresh the setting and every person view that carries `contact`. */
function refreshContact() {
  void queryClient.invalidateQueries({ queryKey: contactKey });
  void queryClient.invalidateQueries({ queryKey: keys.me });
  void queryClient.invalidateQueries({ queryKey: keys.teams });
  void queryClient.invalidateQueries({ queryKey: ["org"] });
}

/** Integrations → Slack & Google Chat: the organization's settings (admin) and your own contact. */
export function ChatIntegration() {
  const { t, tr } = useI18n();
  const { me } = useSession();
  const toast = useToast();
  const config = useContactConfig();
  const [team, setTeam] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [profile, setProfile] = useState(false);
  useEffect(() => {
    if (!config.data) return;
    setTeam(config.data.slack_team_id ?? "");
    setUrl(config.data.slack_workspace_url ?? "");
  }, [config.data]);
  const teamValue = team.trim().toUpperCase();
  const urlValue = url.trim().replace(/\/+$/, "");
  const teamInvalid = Boolean(teamValue) && !TEAM_ID.test(teamValue);
  const urlInvalid = Boolean(urlValue) && !WORKSPACE_URL.test(urlValue);
  // PATCH changes only the fields sent: send just what changed here.
  const changes: Partial<ContactConfig> = {};
  if (teamValue !== (config.data?.slack_team_id ?? "")) changes.slack_team_id = teamValue || null;
  if (urlValue !== (config.data?.slack_workspace_url ?? "")) changes.slack_workspace_url = urlValue || null;
  const dirty = Object.keys(changes).length > 0;

  const patch = async (body: Partial<ContactConfig>, done: string) => {
    setBusy(true);
    setError(null);
    try {
      queryClient.setQueryData(contactKey, await api.patchContactConfig(body));
      refreshContact();
      toast.success(done);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const body = isMissing(config.error) ? (
    <p className="text-muted">{unavailable()}</p>
  ) : config.data === undefined ? (
    config.error ? <InlineError error={config.error} /> : <LoadingRows rows={2} />
  ) : (
    <>
      <section aria-label="Slack" className="flex gap-3">
        <SlackLogo className="mt-0.5 size-6 shrink-0" />
        <div className="min-w-0 flex-1 space-y-3">
          <p className="flex flex-wrap items-center gap-2">
            <span className="font-bold">Slack</span>
            {config.data.slack_team_id ? <Badge tone="green">{tr("configured", "configurado")}</Badge> : <Badge tone="yellow">{tr("not configured", "não configurado")}</Badge>}
            <InfoTip label={tr("About Slack", "Sobre o Slack")}>
              {tr('"Chat on Slack" opens a direct message in the app. Each person enters their own member ID in their profile.', "“Conversar no Slack” abre a conversa direta no app. Cada pessoa informa o próprio ID de membro no perfil.")}
            </InfoTip>
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,16rem)_minmax(0,20rem)_auto] sm:items-start">
            <Field
              label={tr("Workspace ID", "ID do workspace")}
              hint={me.admin ? tr("In app.slack.com/client/, the segment starting with T.", "Em app.slack.com/client/, o trecho que começa com T.") : tr("Only admins can change this.", "Só o admin altera.")}
              error={teamInvalid ? tr("Use the ID starting with T (e.g. T01ABCDEF).", "Use o ID que começa com T (ex.: T01ABCDEF).") : null}
            >
              {(c) => <Input {...c} mono value={team} maxLength={32} placeholder="T01ABCDEF" disabled={!me.admin} spellCheck={false} autoComplete="off" onChange={(e) => setTeam(e.target.value.toUpperCase())} />}
            </Field>
            <Field label={tr("Workspace URL", "Endereço do workspace")} optional error={urlInvalid ? tr("Use https://company.slack.com", "Use https://empresa.slack.com") : null}>
              {(c) => <Input {...c} value={url} maxLength={200} placeholder={tr("https://company.slack.com", "https://empresa.slack.com")} disabled={!me.admin} spellCheck={false} autoComplete="off" onChange={(e) => setUrl(e.target.value)} />}
            </Field>
            {me.admin && (
              <Button variant="primary" size="md" busy={busy} disabled={!dirty || teamInvalid || urlInvalid} onClick={() => void patch(changes, tr("Slack settings saved.", "Configuração do Slack salva."))} className="sm:mt-6">
                {t("common.save")}
              </Button>
            )}
          </div>
        </div>
      </section>
      <section aria-label="Google Chat" className="flex gap-3 border-t border-border-soft pt-4">
        <GoogleChatLogo className="mt-0.5 size-6 shrink-0" />
        <div className="min-w-0 flex-1 space-y-2">
          <p className="flex flex-wrap items-center gap-2">
            <span className="font-bold">Google Chat</span>
            {config.data.google_chat_enabled ? <Badge tone="green">{tr("enabled", "ligado")}</Badge> : <Badge tone="gray">{tr("disabled", "desligado")}</Badge>}
            <InfoTip label={tr("About Google Chat", "Sobre o Google Chat")}>
              {tr('Uses each person’s email. The button opens Google Chat and copies the email to paste into "New chat".', "Usa o e-mail de cada pessoa. O botão abre o Google Chat e copia o e-mail para colar em “Nova conversa”.")}
            </InfoTip>
          </p>
          {me.admin && (
            <Switch
              checked={Boolean(config.data.google_chat_enabled)}
              disabled={busy}
              showLabel
              label={tr('Show "Chat on Google Chat"', "Mostrar “Conversar no Google Chat”")}
              onChange={(on) => void patch({ google_chat_enabled: on }, on ? tr("Google Chat enabled.", "Google Chat ligado.") : tr("Google Chat disabled.", "Google Chat desligado."))}
            />
          )}
        </div>
      </section>
      <InlineError error={error} />
    </>
  );

  return (
    <div className="space-y-4 text-[13px]">
      {body}
      <div className="flex flex-wrap items-center gap-2 border-t border-border-soft pt-3 text-xs text-muted">
        <span>
          {tr("Your contact", "Seu contato")}: Slack {me.slack_user_id ? <span className="font-mono text-fg">{me.slack_user_id}</span> : tr("not set", "não informado")} · Google Chat{" "}
          {me.chat_email || me.email ? <span className="text-fg">{me.chat_email || me.email}</span> : tr("not set", "não informado")}
        </span>
        <Button size="sm" variant="ghost" onClick={() => setProfile(true)}>
          {tr("Edit my contact", "Editar meu contato")}
        </Button>
      </div>
      {profile && <ProfileDialog focus={me.slack_user_id ? "chat" : "slack"} onClose={() => setProfile(false)} />}
    </div>
  );
}
