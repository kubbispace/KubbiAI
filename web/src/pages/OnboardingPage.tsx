import { Check, GitFork, X } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, GITHUB_CONNECT_URL } from "../api/platform";
import { OwnModelBlock } from "../components/OwnModelBlock";
import { Avatar } from "../components/Person";
import { ContactFields, chatError, profileBody, slackError } from "../components/ProfileDialog";
import { InlineError } from "../components/QueryState";
import { Badge } from "../components/ui/badge";
import { Button, buttonClass } from "../components/ui/button";
import { Field, Input } from "../components/ui/field";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { isMissing, messageOf } from "../lib/errors";
import { roleLabel } from "../lib/labels";
import { keys, queryClient } from "../lib/queries";
import { useTitle } from "../lib/useTitle";
import { MyKeys } from "./IntegrationsPage";

const STEP_IDS = ["profile", "github", "teams", "keys", "done"] as const;
type StepId = (typeof STEP_IDS)[number];

/** Records a finished step; older gateways without the route are fine, the flow is local then. */
async function markStep(step: string): Promise<void> {
  try {
    await api.onboardingStep(step, true);
  } catch (error) {
    if (!isMissing(error)) throw error;
  }
}

function Shell({ step, children, footer }: { step: StepId; children: ReactNode; footer: ReactNode }) {
  const { tr } = useI18n();
  const steps: { id: StepId; label: string }[] = [
    { id: "profile", label: tr("Profile", "Perfil") },
    { id: "github", label: "GitHub" },
    { id: "teams", label: tr("Teams", "Times") },
    { id: "keys", label: tr("Keys", "Chaves") },
    { id: "done", label: tr("Done", "Pronto") },
  ];
  const index = steps.findIndex((s) => s.id === step);
  return (
    <div className="flex min-h-dvh flex-col bg-bg">
      <header className="flex h-14 items-center gap-4 border-b border-border-soft bg-surface px-5">
        <span className="text-[19px] font-black tracking-tight">
          Kubbi<span className="text-primary">AI</span>
        </span>
        <ol className="mx-auto hidden items-center gap-2 sm:flex" aria-label={tr("Setup steps", "Etapas da configuração")}>
          {steps.map((s, i) => (
            <li key={s.id} className="flex items-center gap-2" aria-current={s.id === step ? "step" : undefined}>
              <span className={cn("grid size-6 place-items-center rounded-full border text-xs font-extrabold", i < index ? "border-primary-fill bg-primary-fill text-white" : i === index ? "border-primary text-primary-fg" : "border-border text-subtle")}>
                {i < index ? <Check className="size-3.5" aria-hidden="true" /> : i + 1}
              </span>
              <span className={cn("text-[13px] font-bold", i === index ? "text-fg" : "text-subtle")}>{s.label}</span>
              {i < steps.length - 1 && <span className="h-px w-6 bg-border" aria-hidden="true" />}
            </li>
          ))}
        </ol>
        <Link to="/" className="ml-auto inline-flex items-center gap-1 text-[13px] font-semibold text-muted hover:text-fg">
          <X className="size-4" aria-hidden="true" /> {tr("Exit setup", "Sair da configuração")}
        </Link>
      </header>
      <main className="mx-auto w-full max-w-xl flex-1 px-5 pt-14 pb-32">{children}</main>
      <footer className="fixed inset-x-0 bottom-0 border-t border-border-soft bg-surface">
        <div className="mx-auto flex h-16 w-full max-w-xl items-center gap-2 px-5">{footer}</div>
      </footer>
    </div>
  );
}

function Title({ children, text }: { children: ReactNode; text: ReactNode }) {
  return (
    <div className="mb-8">
      <h1 className="text-3xl leading-tight font-black">{children}</h1>
      <p className="mt-2 text-base text-muted">{text}</p>
    </div>
  );
}

export function OnboardingPage() {
  const { tr } = useI18n();
  useTitle(tr("Welcome", "Boas-vindas"));
  const { me, myName, myTeams, teams, roleIn } = useSession();
  const navigate = useNavigate();
  const toast = useToast();
  const state = me.onboarding;
  const [params, setParams] = useSearchParams();
  // The gateway returns here with ?github=connected (or an error code) after the GitHub authorization.
  const githubResult = params.get("github");
  const firstOpen = STEP_IDS.find((id) => id !== "done" && !state?.[id as "profile"]) ?? "done";
  const [step, setStep] = useState<StepId>(githubResult === "connected" ? "teams" : githubResult ? "github" : state?.completed ? "profile" : firstOpen);
  // biome-ignore lint/correctness/useExhaustiveDependencies: react only when the OAuth redirect param changes.
  useEffect(() => {
    if (!githubResult) return;
    if (githubResult === "connected") {
      toast.success(tr("GitHub connected. Your teams will arrive via sync.", "GitHub conectado. Seus times chegam pela sincronização."));
      void markStep("github").then(() => queryClient.invalidateQueries({ queryKey: keys.me }));
      void queryClient.invalidateQueries({ queryKey: keys.teams });
    } else {
      toast.error(
        githubResult === "already_linked"
          ? tr("This GitHub account is already linked to another user.", "Essa conta do GitHub já está ligada a outra pessoa.")
          : tr(`Could not connect GitHub (${githubResult}).`, `Não foi possível conectar o GitHub (${githubResult}).`),
      );
    }
    setParams({}, { replace: true });
  }, [githubResult, setParams, toast]);
  const [name, setName] = useState(me.display_name || me.name);
  const [email, setEmail] = useState(me.email ?? "");
  const [slack, setSlack] = useState(me.slack_user_id ?? "");
  const [chat, setChat] = useState(me.chat_email ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const index = STEP_IDS.indexOf(step);
  const go = (offset: number) => {
    setError(null);
    setStep(STEP_IDS[Math.max(0, Math.min(STEP_IDS.length - 1, index + offset))] ?? "done");
  };

  const next = async () => {
    setBusy(true);
    setError(null);
    try {
      if (step === "profile") {
        try {
          await api.putProfile(profileBody(me, { name, email, slack, chat }));
        } catch (err) {
          if (!isMissing(err)) throw err;
        }
      }
      if (step === "done") {
        try {
          await api.onboardingComplete();
        } catch (err) {
          if (!isMissing(err)) throw err;
        }
        await queryClient.invalidateQueries({ queryKey: keys.me });
        navigate("/");
        return;
      }
      await markStep(step);
      void queryClient.invalidateQueries({ queryKey: keys.me });
      go(1);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const requestJoin = async (teamId: string | number, teamName: string) => {
    try {
      await api.requestJoin(teamId);
      toast.success(tr(`Request sent to the tech lead of ${teamName}.`, `Pedido enviado ao tech lead de ${teamName}.`));
    } catch (err) {
      toast.error(isMissing(err) ? tr("Join requests are not yet available in this environment.", "Pedidos de entrada ainda não disponíveis neste ambiente.") : messageOf(err));
    }
  };

  const footer = (
    <>
      {index > 0 && step !== "done" && (
        <Button variant="ghost" onClick={() => go(-1)}>
          {tr("Back", "Voltar")}
        </Button>
      )}
      {step !== "done" && (
        <Button variant="ghost" onClick={() => go(1)}>
          {tr("Skip", "Pular")}
        </Button>
      )}
      <span className="flex-1" />
      {step === "github" && !me.github?.connected && me.github ? (
        <a href={GITHUB_CONNECT_URL} className={buttonClass("primary")}>
          <GitFork className="size-4" aria-hidden="true" /> {tr("Connect GitHub", "Conectar GitHub")}
        </a>
      ) : (
        <Button variant="primary" busy={busy} disabled={step === "profile" && (!name.trim() || Boolean(slackError(slack) || chatError(chat)))} onClick={() => void next()}>
          {step === "done" ? tr("Go to Home", "Ir para o início") : tr("Continue", "Continuar")}
        </Button>
      )}
    </>
  );

  return (
    <Shell step={step} footer={footer}>
      {step === "profile" && (
        <>
          <Title text={tr("How you appear to your team.", "Como você aparece para o time.")}>{tr("Welcome to KubbiAI", "Boas-vindas à Plataforma KubbiAI")}</Title>
          <div className="space-y-4">
            <Field label={tr("Display name", "Nome de exibição")}>{(c) => <Input {...c} autoFocus className="h-10 text-base" value={name} onChange={(e) => setName(e.target.value)} />}</Field>
            <Field label={tr("Email", "E-mail")} optional>{(c) => <Input {...c} type="email" className="h-10 text-base" value={email} onChange={(e) => setEmail(e.target.value)} />}</Field>
            <ContactFields slack={slack} chat={chat} onSlack={setSlack} onChat={setChat} email={email.trim() || undefined} />
          </div>
        </>
      )}
      {step === "github" && (
        <>
          <Title text={tr("To join teams and sign PRs. Optional.", "Para entrar nos times e assinar os PRs. É opcional.")}>{tr("Connect GitHub", "Conecte o GitHub")}</Title>
          {!me.github ? (
            <p className="rounded-card bg-surface p-4 text-sm text-muted shadow-card">{tr("Unavailable in this environment. Skip this step.", "Indisponível neste ambiente. Pule esta etapa.")}</p>
          ) : me.github.connected ? (
            <div className="flex items-center gap-3 rounded-card bg-surface p-4 shadow-card">
              <Check className="size-5 text-green-fg" aria-hidden="true" />
              <span className="text-base">
                {tr("Connected as", "Conectado como")} <span className="font-mono font-medium">@{me.github.login}</span>
              </span>
            </div>
          ) : (
            <p className="rounded-card bg-surface p-4 text-sm text-muted shadow-card">{tr("You authorize on GitHub and return here.", "Você autoriza no GitHub e volta para cá.")}</p>
          )}
        </>
      )}
      {step === "teams" && (
        <>
          <Title text={tr("Teams sync from GitHub.", "Os times vêm do GitHub.")}>{tr("Your teams", "Seus times")}</Title>
          <div className="space-y-2">
            {myTeams.map((team) => (
              <div key={String(team.id)} className="flex items-center gap-3 rounded-lg bg-surface px-4 py-3 shadow-card">
                <span className="flex-1 font-bold">{team.name}</span>
                <span className="flex -space-x-2">
                  {(team.members ?? []).slice(0, 6).map((member) => (
                    <Avatar key={member.subject} name={member.display_name} subject={member.subject} src={member.avatar_url} invited={member.status === "convidado"} size={32} className="rounded-full ring-2 ring-surface" />
                  ))}
                </span>
                {team.github_org && <span className="font-mono text-xs text-subtle">{team.github_org}/{team.github_slug}</span>}
                <Badge tone="blue">{roleLabel(roleIn(team.id) ?? "")}</Badge>
              </div>
            ))}
            {myTeams.length === 0 && <p className="rounded-lg bg-surface px-4 py-3 text-sm text-muted shadow-card">{tr("No teams yet. Request to join below.", "Nenhum time ainda. Peça entrada abaixo.")}</p>}
            {teams.filter((team) => roleIn(team.id) === null).length > 0 && <p className="pt-4 text-sm font-extrabold text-fg">{tr("Other teams", "Outros times")}</p>}
            {teams
              .filter((team) => roleIn(team.id) === null)
              .slice(0, 12)
              .map((team) => (
                <div key={String(team.id)} className="flex items-center gap-3 rounded-lg border border-border-soft bg-surface px-4 py-2">
                  <span className="flex-1 text-sm">{team.name}</span>
                  <Button size="sm" onClick={() => void requestJoin(team.id, team.name)}>
                    {tr("Request to join", "Pedir para entrar")}
                  </Button>
                </div>
              ))}
          </div>
        </>
      )}
      {step === "keys" && (
        <>
          <Title text={tr("Add your keys for your teams' connectors.", "Adicione a sua chave nos conectores dos seus times.")}>{tr("Your API keys", "Suas chaves de API")}</Title>
          <div className="space-y-4">
            <div className="rounded-card bg-surface p-4 shadow-card">
              <MyKeys inFlow />
            </div>
            <OwnModelBlock />
          </div>
        </>
      )}
      {step === "done" && (
        <Title text={tr("See what's waiting for you on Home.", "Veja o que espera por você no Início.")}>
          {tr(`All set, ${myName.split(" ")[0]}`, `Tudo pronto, ${myName.split(" ")[0]}`)}
        </Title>
      )}
      {error ? <InlineError error={error} /> : null}
    </Shell>
  );
}
