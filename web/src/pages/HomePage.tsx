import { ArrowRight, Bell, ClipboardCheck, FilePlus2, Workflow } from "lucide-react";
import { Link } from "react-router-dom";
import { CardListRow } from "../components/CardListRow";
import { EmptyState } from "../components/EmptyState";
import { PageBody, PageHeader, Panel } from "../components/PageHeader";
import { Avatar } from "../components/Person";
import { QueryView } from "../components/QueryState";
import { RelativeTime } from "../components/RelativeTime";
import { RunningDots } from "../components/RunningDots";
import { StatusDot } from "../components/StatusDot";
import { StageGlyph } from "../components/StatusGlyph";
import { Button, LinkButton } from "../components/ui/button";
import { useSession } from "../context/session";
import { useShell } from "../context/shell";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { firstName } from "../lib/format";
import { AI_STAGES, HEARTBEAT_LABELS, HOME_STAGES, hasPendingAction } from "../lib/labels";
import { useCards, useNotifications, useStats } from "../lib/queries";
import { useTitle } from "../lib/useTitle";
import { SlaQueue } from "./work/SlaQueue";

/** "Analyst A" keeps the letter (demo people); "Ana Ribeiro" -> "Ana". */
const greetingName = (name: string) => (/^\S+\s+\S{1,2}$/.test(name.trim()) ? name.trim() : firstName(name));

const HB_TONES = { ok: "green", warn: "yellow", crit: "critical", error: "gray" } as const;

export function HomePage() {
  const { t, tr } = useI18n();
  const { me, myName, roleIn, nameOf, avatarOf } = useSession();
  const { open } = useShell();
  useTitle(t("nav.home"));
  const stats = useStats();
  const cards = useCards({});
  const notifications = useNotifications();
  const pending = (cards.data ?? []).filter((card) => card.team && hasPendingAction(roleIn(card.team.id), card.stage));
  const working = (cards.data ?? []).filter((card) => AI_STAGES.has(card.stage));
  const onboarding = me.onboarding;

  return (
    <>
      <PageHeader
        title={tr(`Hi, ${greetingName(myName)}`, `Olá, ${greetingName(myName)}`)}
        actions={
          <Button variant="primary" onClick={() => open("create")} icon={<FilePlus2 className="size-4" aria-hidden="true" />}>
            {t("nav.create_item")}
          </Button>
        }
      />
      <PageBody className="space-y-5">
        <p className="text-sm text-muted">{tr("What needs your attention and what AI is working on now.", "O que precisa de você e o que a IA está fazendo agora.")}</p>

        {onboarding &&
          !onboarding.completed &&
          ![onboarding.profile, onboarding.github, onboarding.teams, onboarding.keys].every(Boolean) && (
          <Link to="/boas-vindas" className="flex items-center gap-3 rounded-card border border-primary/30 bg-primary-soft px-4 py-3 text-primary-fg">
            <Workflow className="size-5 shrink-0" aria-hidden="true" />
            <span className="flex-1 text-sm">
              <strong>{tr("Finish setup:", "Termine a configuração:")}</strong> {tr("GitHub, teams, and API keys.", "GitHub, times e chaves de API.")}
            </span>
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        )}

        {/* Stage indicators, one per stage, with the stage glyph. */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
          {HOME_STAGES.map((stage) => (
            <Link
              key={stage.id}
              to="/esteira"
              className="group rounded-card bg-surface px-4 py-3 shadow-card transition-shadow hover:shadow-pop"
            >
              <span className="flex items-center gap-1.5 text-[13px] font-bold">
                <StageGlyph stage={stage.id} size="sm" />
                {stage.label}
              </span>
              <span className="mt-1 block text-[28px] leading-none font-black tabular-nums">
                {stats.data ? (stats.data.by_stage[stage.id] ?? 0) : "—"}
              </span>
            </Link>
          ))}
        </div>

        <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
          <Panel
            title={tr("My pending items", "Minhas pendências")}
            actions={<span className="text-xs font-semibold text-muted tabular-nums">{cards.data === undefined ? "—" : (stats.data?.my_pending ?? pending.length)}</span>}
            bodyClassName="p-0"
          >
            <QueryView query={cards} rows={4}>
              {() =>
                pending.length ? (
                  <div>
                    {pending.slice(0, 12).map((card) => (
                      <CardListRow key={card.key} card={card} to={`/itens/${encodeURIComponent(card.key)}`} showStage />
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    placement="upper"
                    icon={<ClipboardCheck className="size-5" />}
                    title={tr("Nothing pending for you", "Nada pendente com você")}
                    message={
                      me.memberships.length
                        ? tr("Items needing your review, approval, or execution appear here.", "Itens que precisam da sua revisão, aprovação ou execução aparecem aqui.")
                        : tr("Connect GitHub in Integrations to join your teams.", "Conecte o GitHub em Integrações para entrar nos seus times.")
                    }
                    action={!me.memberships.length ? <LinkButton to="/integracoes" variant="primary">{tr("Open Integrations", "Abrir Integrações")}</LinkButton> : undefined}
                  />
                )
              }
            </QueryView>
          </Panel>

          <div className="space-y-5">
            <SlaQueue />
            <Panel title={tr("AI working now", "IA trabalhando agora")} bodyClassName="p-0">
              {/* Loading and errors never pass for "nothing running". */}
              <QueryView query={cards} rows={2}>
                {() =>
                  working.length ? (
                    working.slice(0, 6).map((card) => (
                      <Link key={card.key} to={`/itens/${encodeURIComponent(card.key)}`} className="flex h-9 items-center gap-2.5 border-b border-border-soft/70 px-4 text-[13px] last:border-b-0 hover:bg-hover">
                        <RunningDots />
                        <span className="font-mono text-xs text-muted">{card.key}</span>
                        <span className="min-w-0 flex-1 truncate font-semibold">{card.title}</span>
                      </Link>
                    ))
                  ) : (
                    <p className="px-4 py-4 text-[13px] text-muted">{tr("No refinement or execution in progress.", "Nenhum refinamento ou execução em andamento.")}</p>
                  )
                }
              </QueryView>
            </Panel>

            <Panel title={tr("Notifications", "Notificações")} actions={<Link to="/inbox" className="text-xs font-bold text-primary-fg">{tr("Open Inbox", "Abrir Inbox")}</Link>} bodyClassName="p-0">
              <QueryView query={notifications} rows={3}>
                {(data) =>
                  data.items.length ? (
                    data.items.slice(0, 5).map((item) => (
                      <Link
                        key={String(item.id)}
                        to={item.card_key ? `/itens/${encodeURIComponent(item.card_key)}` : "/inbox"}
                        className="flex h-9 items-center gap-2.5 border-b border-border-soft/70 px-4 text-[13px] last:border-b-0 hover:bg-hover"
                      >
                        <span className={cn("size-1.5 shrink-0 rounded-full", item.read ? "bg-transparent" : "bg-primary")} aria-hidden="true" />
                        {item.actor && <Avatar name={item.actor_person?.display_name ?? nameOf(item.actor)} subject={item.actor} src={item.actor_person?.avatar_url ?? avatarOf(item.actor)} size={20} decorative />}
                        <span className={cn("min-w-0 flex-1 truncate", !item.read && "font-bold")}>{item.title}</span>
                        <RelativeTime value={item.created_at} />
                      </Link>
                    ))
                  ) : (
                    <EmptyState placement="upper" icon={<Bell className="size-5" />} message={tr("No notifications yet.", "Sem notificações por enquanto.")} />
                  )
                }
              </QueryView>
            </Panel>

            <Panel title={t("nav.heartbeats")} actions={<Link to="/heartbeats" className="text-xs font-bold text-primary-fg">{tr("View all", "Ver todos")}</Link>}>
              <div className="grid grid-cols-4 gap-2">
                {(["ok", "warn", "crit", "error"] as const).map((status) => (
                  <Link key={status} to="/heartbeats" className="rounded-lg border border-border-soft px-2.5 py-2 hover:bg-hover">
                    <span className="flex items-center gap-1.5 text-xs font-bold text-muted">
                      <StatusDot tone={HB_TONES[status]} />
                      {HEARTBEAT_LABELS[status]}
                    </span>
                    <span className="mt-0.5 block text-xl font-black tabular-nums">{stats.data?.heartbeats?.[status] ?? "—"}</span>
                  </Link>
                ))}
              </div>
            </Panel>
          </div>
        </div>
      </PageBody>
    </>
  );
}
