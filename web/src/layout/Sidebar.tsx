import {
  Brain,
  Activity,
  Bot,
  Boxes,
  ChartColumnBig,
  CircleHelp,
  FilePlus2,
  Container,
  Globe,
  House,
  Inbox,
  Keyboard,
  Library,
  ListTodo,
  LogOut,
  type LucideIcon,
  MessageSquareText,
  MessagesSquare,
  Moon,
  Network,
  Plug,
  Plug2,
  Radar,
  Cpu,
  Search,
  SlidersHorizontal,
  Sun,
  WandSparkles,
  Workflow,
} from "lucide-react";
import { Link, matchPath, NavLink, useLocation } from "react-router-dom";
import { signOut } from "../api/client";
import { Avatar } from "../components/Person";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "../components/ui/dropdown-menu";
import { Kbd } from "../components/ui/field";
import { useSession } from "../context/session";
import { useShell } from "../context/shell";
import { useTheme } from "../context/theme";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { useNotifications } from "../lib/queries";
import { usePendingReviews } from "../pages/library/shared";
import { useMemoryProposals } from "../pages/memory/shared";
import { useChatDock } from "./ChatDock";

interface Item {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  count?: number;
}

/** Active item: AA text (primary-fg) plus a 3 px bar in the brand blue (colour is never the only signal). */
const navClass = (active: boolean, nested?: boolean) =>
  cn(
    "group relative flex h-8 items-center gap-2.5 rounded px-2.5 text-[13px] font-semibold text-fg transition-colors hover:bg-bg",
    nested && "h-7 pl-9 font-medium text-muted",
    active && "bg-bg font-extrabold text-primary-fg before:absolute before:inset-y-1 before:left-0 before:w-[3px] before:rounded-full before:bg-primary",
  );

function NavItem({ item, active }: { item: Item; active?: boolean }) {
  const Icon = item.icon;
  return (
    <NavLink to={item.to} end={item.end} className={({ isActive }) => navClass(active ?? isActive)}>
      {({ isActive }) => (
        <>
          <Icon className={cn("size-4 shrink-0", (active ?? isActive) ? "text-primary-fg" : "text-muted")} strokeWidth={1.75} aria-hidden="true" />
          <span className="flex-1 truncate">{item.label}</span>
          {item.count ? (
            <span className="min-w-5 rounded-full bg-critical px-1.5 text-center text-xs leading-[18px] font-bold text-white tabular-nums">
              {item.count > 99 ? "99+" : item.count}
            </span>
          ) : null}
        </>
      )}
    </NavLink>
  );
}

/** Work with its spaces (ADR 0007): one line per team space, the current one highlighted. */
function WorkSpaces() {
  const { t } = useI18n();
  const { myTeams, teams } = useSession();
  const { pathname } = useLocation();
  const spaces = myTeams.length ? myTeams : teams;
  const current = matchPath("/trabalho/:team/*", pathname)?.params.team ?? matchPath("/trabalho/:team", pathname)?.params.team;
  return (
    <>
      <NavItem item={{ to: "/trabalho", label: t("nav.work"), icon: ListTodo }} active={pathname.startsWith("/trabalho") || pathname.startsWith("/itens") || pathname.startsWith("/pedidos")} />
      {spaces.slice(0, 8).map((team) => (
        <Link key={String(team.id)} to={`/trabalho/${encodeURIComponent(String(team.id))}/quadro`} aria-current={current === String(team.id) ? "page" : undefined} className={navClass(current === String(team.id), true)}>
          <span className="truncate">{team.name}</span>
        </Link>
      ))}
    </>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mt-4">
      <p className="mb-1 px-2.5 text-xs font-extrabold tracking-[0.06em] text-subtle uppercase">{title}</p>
      <div className="space-y-px">{children}</div>
    </div>
  );
}

/** Opens the floating chat on its history: every item conversation the person sees (ADR 0008). */
function ConversationsButton() {
  const { t } = useI18n();
  const { dock, history, close } = useChatDock();
  const open = dock.view === "history" && !dock.minimized;
  return (
    <button type="button" aria-pressed={open} onClick={() => (open ? close() : history())} className={cn(navClass(open), "w-full")}>
      <MessagesSquare className="size-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      <span className="flex-1 truncate text-left">{t("nav.ai_conversations")}</span>
    </button>
  );
}

export function Sidebar() {
  const { t, tr, locale, setLocale } = useI18n();
  const { me, myName } = useSession();
  const { open, sidebarOpen, setSidebarOpen, sidebarCollapsed } = useShell();
  const [theme, toggleTheme] = useTheme();
  const toast = useToast();
  const notifications = useNotifications();
  const unread = notifications.data?.unread ?? 0;
  const reviews = usePendingReviews();
  const libraryReviews = reviews.data?.filter((r) => r.status === "pending" && r.kind !== "memory" && r.requested_by !== me.subject && r.can_decide !== false).length ?? 0;
  const memoryProposals = useMemoryProposals().data?.data.filter((m) => m.can_decide).length ?? 0;
  const onboarding = me.onboarding;
  const stepsDone = onboarding ? [onboarding.profile, onboarding.github, onboarding.teams, onboarding.keys].filter(Boolean).length : 0;

  return (
    <>
      <button
        type="button"
        aria-label={t("common.close_menu")}
        tabIndex={-1}
        onClick={() => setSidebarOpen(false)}
        className={cn("fixed inset-0 z-30 bg-black/35 min-[900px]:hidden", sidebarOpen ? "block" : "hidden")}
      />
      <nav
        id="menu-principal"
        aria-label={t("nav.main_menu")}
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-[250px] flex-col border-r border-border bg-surface transition-transform",
          "min-[900px]:sticky min-[900px]:top-0 min-[900px]:h-dvh min-[900px]:translate-x-0",
          sidebarCollapsed && "min-[900px]:hidden",
          sidebarOpen ? "translate-x-0 shadow-pop" : "-translate-x-full",
        )}
      >
        <div className="flex h-14 shrink-0 items-center justify-between px-4">
          <Link to="/" className="text-[19px] font-black tracking-tight" aria-label={tr("KubbiAI — Home", "KubbiAI — Início")}>
            Kubbi<span className="text-primary">AI</span>
          </Link>
        </div>
        <div className="space-y-px px-2">
          <button
            type="button"
            onClick={() => open("palette")}
            className="flex h-8 w-full items-center gap-2.5 rounded-md border border-border bg-surface-2 px-2.5 text-[13px] text-muted hover:bg-hover"
          >
            <Search className="size-4" strokeWidth={1.75} aria-hidden="true" />
            <span className="flex-1 text-left">{t("nav.search_or_jump")}</span>
            <Kbd>Ctrl K</Kbd>
          </button>
          <button
            type="button"
            onClick={() => open("create")}
            className="mt-1 flex h-8 w-full items-center gap-2.5 rounded px-2.5 text-[13px] font-semibold hover:bg-bg"
          >
            <FilePlus2 className="size-4 text-muted" strokeWidth={1.75} aria-hidden="true" />
            <span className="flex-1 text-left">{t("nav.create_item")}</span>
            <Kbd>C</Kbd>
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-2 pt-2 pb-3">
          <div className="space-y-px">
            <NavItem item={{ to: "/", label: t("nav.home"), icon: House, end: true }} />
            <NavItem item={{ to: "/inbox", label: t("nav.inbox"), icon: Inbox, count: unread }} />
            <ConversationsButton />
            <WorkSpaces />
            <NavItem item={{ to: "/chat", label: t("nav.chat"), icon: MessageSquareText }} />
            <NavItem item={{ to: "/skills", label: t("nav.my_skills"), icon: WandSparkles }} />
            <NavItem item={{ to: "/memoria", label: t("nav.memory"), icon: Brain, count: memoryProposals }} />
            <NavItem item={{ to: "/dashboards", label: t("nav.dashboards"), icon: ChartColumnBig }} />
          </div>
          <Section title={t("nav.section.operations")}>
            <NavItem item={{ to: "/superficie", label: t("nav.security_surface"), icon: Radar }} />
            <NavItem item={{ to: "/agentes", label: t("nav.agents"), icon: Bot }} />
            <NavItem item={{ to: "/heartbeats", label: t("nav.heartbeats"), icon: Activity }} />
            <NavItem item={{ to: "/conectores", label: t("nav.connectors"), icon: Plug }} />
          </Section>
          <Section title={t("nav.section.organization")}>
            <NavItem item={{ to: "/organograma", label: t("nav.org_chart"), icon: Network }} />
            <NavItem item={{ to: "/biblioteca", label: t("nav.library"), icon: Library, count: libraryReviews }} />
            <NavItem item={{ to: "/produtos", label: t("nav.people_teams"), icon: Boxes }} />
            <NavItem item={{ to: "/modelos", label: t("nav.models"), icon: Cpu }} />
            <NavItem item={{ to: "/rede", label: t("nav.network"), icon: Globe }} />
            <NavItem item={{ to: "/ambientes", label: t("nav.environments"), icon: Container }} />
            <NavItem item={{ to: "/integracoes", label: t("nav.integrations"), icon: Plug2 }} />
          </Section>
        </div>

        {onboarding && !onboarding.completed && stepsDone < 4 && (
          <Link
            to="/boas-vindas"
            className="mx-2 mb-2 flex items-center gap-2.5 rounded-lg border border-primary/30 bg-primary-soft px-2.5 py-2 text-[13px] font-semibold text-primary-fg"
          >
            <Workflow className="size-4 shrink-0" aria-hidden="true" />
            <span className="flex-1">{t("nav.finish_setup")}</span>
            <span className="text-xs tabular-nums">{t("nav.steps_done", { done: stepsDone, total: 4 })}</span>
          </Link>
        )}

        <div className="border-t border-border-soft p-2">
          <DropdownMenu>
            <DropdownMenuTrigger className="flex h-10 w-full items-center gap-2.5 rounded px-2 text-left hover:bg-bg">
              <Avatar name={myName} subject={me.subject} src={me.avatar_url} size={32} decorative />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] font-bold">{myName}</span>
                <span className="block truncate text-xs text-subtle">{me.admin ? t("nav.admin") : me.email || me.subject}</span>
              </span>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" side="top" className="w-56">
              <DropdownMenuItem onSelect={toggleTheme}>
                {theme === "dark" ? <Sun className="size-4" aria-hidden="true" /> : <Moon className="size-4" aria-hidden="true" />}
                {theme === "dark" ? t("nav.theme_light") : t("nav.theme_dark")}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setLocale(locale === "en" ? "pt-BR" : "en")}>
                <Globe className="size-4" aria-hidden="true" />
                {t("nav.language")}: {locale === "en" ? "English" : "Português (BR)"}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => open("shortcuts")}>
                <Keyboard className="size-4" aria-hidden="true" /> {t("nav.shortcuts")}
                <span className="ml-auto">
                  <Kbd>?</Kbd>
                </span>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <Link to="/preferencias">
                  <SlidersHorizontal className="size-4" aria-hidden="true" /> {t("nav.preferences")}
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <Link to="/boas-vindas">
                  <CircleHelp className="size-4" aria-hidden="true" /> {t("nav.initial_setup")}
                </Link>
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onSelect={() => {
                  void signOut().then((done) => {
                    if (!done) toast.error(t("nav.sign_out_failed"));
                  });
                }}
              >
                <LogOut className="size-4" aria-hidden="true" /> {t("nav.sign_out")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </nav>
    </>
  );
}
