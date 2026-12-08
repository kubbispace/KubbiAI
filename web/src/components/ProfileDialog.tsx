import { useState } from "react";
import { api } from "../api/platform";
import type { Me } from "../api/types";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { tr as trStatic, useI18n } from "../i18n";
import { keys, queryClient } from "../lib/queries";
import { GoogleChatLogo, SlackLogo } from "./brand/logos";
import { InlineError } from "./QueryState";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, Input } from "./ui/field";

/** Slack member IDs start with U (or W in Enterprise Grid). */
export const SLACK_ID = /^[UW][A-Z0-9]{6,20}$/;
export const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export const slackError = (value: string) =>
  value.trim() && !SLACK_ID.test(value.trim())
    ? trStatic("Use the member ID, e.g., U01ABCD2EFG (not the @handle).", "Use o ID de membro, ex.: U01ABCD2EFG (não o @nome).")
    : null;
export const chatError = (value: string) =>
  value.trim() && !EMAIL.test(value.trim()) ? trStatic("Enter a full email address.", "Use um e-mail completo.") : null;

/**
 * Body of PUT /me/profile with the contact fields: a field goes only when filled or when it was set
 * before (so clearing works), which keeps older gateways that do not know the fields working.
 */
export function profileBody(me: Me, input: { name: string; email: string; slack: string; chat: string }) {
  const slack = input.slack.trim().toUpperCase();
  const chat = input.chat.trim();
  return {
    display_name: input.name.trim(),
    ...(input.email.trim() ? { email: input.email.trim() } : {}),
    ...(slack || me.slack_user_id ? { slack_user_id: slack || null } : {}),
    ...(chat || me.chat_email ? { chat_email: chat || null } : {}),
  };
}

/** Slack member ID and Google Chat email, with where to find them (onboarding and the profile dialog). */
export function ContactFields({
  slack,
  chat,
  onSlack,
  onChat,
  email,
  autoFocus,
}: {
  slack: string;
  chat: string;
  onSlack: (v: string) => void;
  onChat: (v: string) => void;
  /** The profile email, offered as the Chat email. */
  email?: string;
  autoFocus?: "slack" | "chat";
}) {
  const { tr } = useI18n();
  return (
    <fieldset className="space-y-3 rounded-lg border border-border-soft p-3">
      <legend className="px-1 text-[13px] font-bold">{tr("Contact", "Contato")}</legend>
      <p className="-mt-1 text-xs text-muted">{tr("So teammates can message you directly from KubbiAI.", "Para o time falar com você direto da plataforma.")}</p>
      <Field
        label={
          <span className="inline-flex items-center gap-1.5">
            <SlackLogo className="size-3.5" />
            {tr("Slack member ID", "ID de membro no Slack")}
          </span>
        }
        optional
        hint={tr("In Slack: open your profile → ⋮ (More) → Copy member ID.", "No Slack: abra o seu perfil → ⋮ (Mais) → Copiar ID de membro.")}
        error={slackError(slack)}
      >
        {(c) => <Input {...c} mono autoFocus={autoFocus === "slack"} data-autofocus={autoFocus === "slack" || undefined} value={slack} maxLength={24} placeholder="U01ABCD2EFG" spellCheck={false} autoComplete="off" onChange={(e) => onSlack(e.target.value.toUpperCase())} />}
      </Field>
      <Field
        label={
          <span className="inline-flex items-center gap-1.5">
            <GoogleChatLogo className="size-3.5" />
            {tr("Google Chat email", "E-mail no Google Chat")}
          </span>
        }
        optional
        hint={
          email && !chat ? (
            <>
              {tr("From your Google Workspace account.", "O da sua conta Google Workspace.")}{" "}
              <button type="button" className="font-bold text-primary-fg hover:underline" onClick={() => onChat(email)}>
                {tr(`Use ${email}`, `Usar ${email}`)}
              </button>
            </>
          ) : (
            tr("From your Google Workspace account.", "O da sua conta Google Workspace.")
          )
        }
        error={chatError(chat)}
      >
        {(c) => <Input {...c} type="email" autoFocus={autoFocus === "chat"} data-autofocus={autoFocus === "chat" || undefined} value={chat} maxLength={254} placeholder="name@example.com" onChange={(e) => onChat(e.target.value)} />}
      </Field>
    </fieldset>
  );
}

/** The person's own profile in a modal (name, email, contact), opened without leaving the page. */
export function ProfileDialog({ focus, onClose }: { focus?: "slack" | "chat"; onClose: () => void }) {
  const { t, tr } = useI18n();
  const { me, myName } = useSession();
  const toast = useToast();
  const [name, setName] = useState(myName);
  const [email, setEmail] = useState(me.email ?? "");
  const [slack, setSlack] = useState(me.slack_user_id ?? "");
  const [chat, setChat] = useState(me.chat_email ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const invalid = !name.trim() || Boolean(slackError(slack) || chatError(chat));

  const save = async () => {
    if (invalid) return;
    setBusy(true);
    setError(null);
    try {
      await api.putProfile(profileBody(me, { name, email, slack, chat }));
      await queryClient.invalidateQueries({ queryKey: keys.me });
      void queryClient.invalidateQueries({ queryKey: keys.teams });
      void queryClient.invalidateQueries({ queryKey: ["org"] });
      toast.success(tr("Profile saved.", "Perfil salvo."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={tr("Your profile", "Seu perfil")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={invalid}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label={tr("Display name", "Nome de exibição")} error={!name.trim() ? tr("Enter a name.", "Informe um nome.") : null}>
            {(c) => <Input {...c} autoFocus={!focus} data-autofocus={!focus || undefined} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />}
          </Field>
          <Field label={tr("Email", "E-mail")} optional>
            {(c) => <Input {...c} type="email" value={email} maxLength={254} onChange={(e) => setEmail(e.target.value)} />}
          </Field>
        </div>
        <ContactFields slack={slack} chat={chat} onSlack={setSlack} onChat={setChat} email={email.trim() || undefined} autoFocus={focus} />
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
