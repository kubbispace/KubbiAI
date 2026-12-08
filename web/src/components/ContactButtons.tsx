import { type ReactElement, useEffect, useRef, useState } from "react";
import type { PersonContact } from "../api/types";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { useContactConfig } from "../lib/queries";
import { GoogleChatLogo, SlackLogo } from "./brand/logos";
import { Avatar } from "./Person";
import { ProfileDialog } from "./ProfileDialog";
import { buttonClass } from "./ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";
import { Tooltip } from "./ui/tooltip";

/** Slack opens the DM in the app (documented deep link); a second click within this window opens the web client. */
const SLACK_RETRY_MS = 15_000;
/** Google documents no link that opens a DM by e-mail: the button opens Chat and copies the e-mail. */
const GOOGLE_CHAT_URL = "https://chat.google.com";

const firstName = (name: string) => name.trim().split(/\s+/)[0] || name;

const slackApp = (s: { team_id: string; user_id: string }) => `slack://user?team=${encodeURIComponent(s.team_id)}&id=${encodeURIComponent(s.user_id)}`;
/** Web fallback: the member's profile on the workspace address (Slack help), else the web client of the workspace. */
const slackWeb = (s: { team_id: string; user_id: string }, workspace?: string | null) =>
  workspace ? `${workspace.replace(/\/+$/, "")}/team/${encodeURIComponent(s.user_id)}` : `https://app.slack.com/client/${encodeURIComponent(s.team_id)}`;

async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * "Message on Slack" and "Message on Google Chat" for a person: secondary buttons with each
 * brand's own mark. Missing IDs show the button disabled with the reason; for yourself, a link adds
 * them in the profile dialog without leaving the page. `compact` = icon buttons (lists, rows).
 */
export function ContactButtons({
  subject,
  name,
  contact,
  invited,
  compact,
  className,
  onEditProfile,
}: {
  subject?: string | null;
  name: string;
  /** From the person view; falls back to what the session knows (team members, me). */
  contact?: PersonContact | null;
  invited?: boolean;
  compact?: boolean;
  className?: string;
  /** Opens your own profile outside this subtree (a hover card closes when the dialog takes focus). */
  onEditProfile?: (focus: "slack" | "chat") => void;
}) {
  const { tr } = useI18n();
  const { me, contactOf } = useSession();
  const toast = useToast();
  const org = useContactConfig();
  const [slackTried, setSlackTried] = useState(false);
  const [ownProfile, setOwnProfile] = useState<"slack" | "chat" | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  if (subject?.startsWith("agent:")) return null;
  const setProfile = (focus: "slack" | "chat") => (onEditProfile ? onEditProfile(focus) : setOwnProfile(focus));

  const info = contact ?? contactOf(subject);
  const slack = info?.slack?.team_id && info.slack.user_id ? info.slack : null;
  const chat = info?.google_chat?.email ? info.google_chat : null;
  const isMe = Boolean(subject && subject === me.subject);
  const who = firstName(name);
  const missing = (service: string) =>
    isMe
      ? tr(`You have not added your ${service} yet.`, `Você ainda não informou o seu ${service}.`)
      : invited
        ? tr(`${who} has not signed in yet.`, `${who} ainda não entrou na plataforma.`)
        : tr(`${who} has not added ${service} to their profile yet.`, `${who} ainda não informou o ${service} no perfil.`);
  // A service the organization has not set up does not show at all (no grey buttons nobody can fix).
  const slackOn = Boolean(slack || org.data?.slack_team_id);
  const chatOn = Boolean(chat || org.data?.google_chat_enabled);
  if (!slackOn && !chatOn) return null;
  const size = compact ? "sm" : "md";
  const shape = compact ? "w-7 px-0" : "";

  const disabled = (service: "slack" | "chat") => {
    const serviceName = service === "slack" ? "Slack" : "Google Chat";
    const label = missing(serviceName);
    const Logo = service === "slack" ? SlackLogo : GoogleChatLogo;
    const text = service === "slack" ? tr("Message on Slack", "Conversar no Slack") : tr("Message on Google Chat", "Conversar no Google Chat");
    // Yourself in compact rows: the icon itself opens the profile to add it.
    if (isMe && compact)
      return (
        <Tooltip content={`${label} ${tr("Click to add.", "Clique para adicionar.")}`}>
          <button type="button" aria-label={tr(`Add my ${serviceName}`, `Adicionar meu ${serviceName}`)} onClick={() => setProfile(service)} className={cn(buttonClass("outline", size, shape), "border-dashed opacity-70 hover:opacity-100")}>
            <Logo className="size-4 grayscale" />
          </button>
        </Tooltip>
      );
    return (
      <Tooltip content={label} side="bottom">
        {/* aria-disabled (not disabled): stays focusable and hoverable, so the reason reaches everyone. */}
        <button
          type="button"
          aria-disabled="true"
          aria-label={`${text}: ${label}`}
          onClick={(e) => e.preventDefault()}
          className={cn(buttonClass("outline", size, shape), "cursor-not-allowed text-muted opacity-55 hover:bg-surface")}
        >
          <Logo className="size-4 grayscale" />
          {!compact && text}
        </button>
      </Tooltip>
    );
  };

  return (
    <div className={cn("flex flex-wrap items-center gap-1.5", className)}>
      {!slackOn ? null : slack ? (
        <Tooltip
          side="bottom"
          content={
            slackTried
              ? tr("App didn't open? Click again to open Slack in the browser.", "O app não abriu? Este clique abre o Slack no navegador.")
              : tr(`Opens a DM with ${who} in the Slack app.`, `Abre a conversa com ${who} no app do Slack.`)
          }
        >
          <a
            href={slackTried ? slackWeb(slack, org.data?.slack_workspace_url) : slackApp(slack)}
            target={slackTried ? "_blank" : undefined}
            rel="noopener noreferrer"
            aria-label={slackTried ? tr("Open Slack in browser", "Abrir o Slack no navegador") : tr(`Message ${name} on Slack`, `Conversar com ${name} no Slack`)}
            onClick={() => {
              window.clearTimeout(timer.current);
              if (slackTried) {
                setSlackTried(false);
                return;
              }
              setSlackTried(true);
              timer.current = window.setTimeout(() => setSlackTried(false), SLACK_RETRY_MS);
            }}
            className={buttonClass("outline", size, shape)}
          >
            <SlackLogo className="size-4" />
            {!compact && (slackTried ? tr("Open in browser", "Abrir no navegador") : tr("Message on Slack", "Conversar no Slack"))}
          </a>
        </Tooltip>
      ) : (
        disabled("slack")
      )}
      {!chatOn ? null : chat ? (
        <Tooltip side="bottom" content={tr(`Opens Google Chat and copies ${chat.email}.`, `Abre o Google Chat e copia ${chat.email}.`)}>
          <a
            href={GOOGLE_CHAT_URL}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={tr(`Message ${name} on Google Chat (copies email)`, `Conversar com ${name} no Google Chat (copia o e-mail)`)}
            onClick={() => {
              void copy(chat.email).then((ok) =>
                ok
                  ? toast.success(tr(`${who}'s email copied. In Google Chat, click New chat and paste.`, `E-mail de ${who} copiado. No Google Chat, clique em Nova conversa e cole.`))
                  : toast.info(tr(`In Google Chat, click New chat and enter ${chat.email}.`, `No Google Chat, clique em Nova conversa e use ${chat.email}.`)),
              );
            }}
            className={buttonClass("outline", size, shape)}
          >
            <GoogleChatLogo className="size-4" />
            {!compact && tr("Message on Google Chat", "Conversar no Google Chat")}
          </a>
        </Tooltip>
      ) : (
        disabled("chat")
      )}
      {isMe && !compact && ((slackOn && !slack) || (chatOn && !chat)) && (
        <span className="flex basis-full gap-3 text-xs">
          {slackOn && !slack && (
            <button type="button" className="font-bold text-primary-fg hover:underline" onClick={() => setProfile("slack")}>
              {tr("Add my Slack", "Adicionar meu Slack")}
            </button>
          )}
          {chatOn && !chat && (
            <button type="button" className="font-bold text-primary-fg hover:underline" onClick={() => setProfile("chat")}>
              {tr("Add my Google Chat", "Adicionar meu Google Chat")}
            </button>
          )}
        </span>
      )}
      {ownProfile && <ProfileDialog focus={ownProfile} onClose={() => setOwnProfile(null)} />}
    </div>
  );
}

/**
 * Person card on hover (or focus/click) of an avatar or name: photo, name, login and the contact
 * buttons. Non-modal popover; the trigger must be a single focusable element.
 */
export function PersonHoverCard({
  subject,
  name,
  avatarUrl,
  login,
  contact,
  invited,
  children,
}: {
  subject: string;
  name: string;
  avatarUrl?: string | null;
  login?: string | null;
  contact?: PersonContact | null;
  invited?: boolean;
  children: ReactElement;
}) {
  const [open, setOpen] = useState(false);
  const [profile, setProfile] = useState<"slack" | "chat" | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const later = (value: boolean, ms: number) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen(value), ms);
  };
  if (subject.startsWith("agent:")) return children;
  return (
    <>
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild onPointerEnter={() => later(true, 350)} onPointerLeave={() => later(false, 200)}>
        {children}
      </PopoverTrigger>
      <PopoverContent
        className="w-auto max-w-[calc(100vw-24px)] min-w-64 p-3"
        onOpenAutoFocus={(e) => e.preventDefault()}
        onPointerEnter={() => window.clearTimeout(timer.current)}
        onPointerLeave={() => later(false, 200)}
      >
        <div className="flex items-center gap-3">
          <Avatar name={name} subject={subject} src={avatarUrl} size={40} invited={invited} decorative />
          <div className="min-w-0">
            <p className="truncate font-bold">{name}</p>
            {login && <p className="truncate font-mono text-xs text-muted">@{login}</p>}
          </div>
        </div>
        <ContactButtons
          className="mt-3"
          subject={subject}
          name={name}
          contact={contact}
          invited={invited}
          onEditProfile={(focus) => {
            setOpen(false);
            setProfile(focus);
          }}
        />
      </PopoverContent>
    </Popover>
    {profile && <ProfileDialog focus={profile} onClose={() => setProfile(null)} />}
    </>
  );
}
