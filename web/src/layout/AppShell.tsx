import { useEffect, useState } from "react";
import { matchPath, Outlet, useLocation, useNavigate } from "react-router-dom";
import { CommandPalette } from "../components/CommandPalette";
import { ChatDock, ChatDockProvider } from "./ChatDock";
import { KeyboardShortcutsCheatsheet } from "../components/KeyboardShortcutsCheatsheet";
import { useSession } from "../context/session";
import { useShell } from "../context/shell";
import { useKeyboardShortcuts } from "../hooks/useKeyboardShortcuts";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { CreateItemDialog } from "../pages/work/create";
import { Sidebar } from "./Sidebar";

const ONBOARDING_SEEN = "kubbiai.onboarding-offered";

/** "Create item" over any screen: the space of the current page (or the last one used) comes selected. */
function GlobalCreate() {
  const { close, createDefaults } = useShell();
  const location = useLocation();
  const team = matchPath("/trabalho/:team/*", location.pathname)?.params.team ?? matchPath("/trabalho/:team", location.pathname)?.params.team;
  return <CreateItemDialog teamId={createDefaults.teamId ?? team ?? null} pipeline={createDefaults.pipeline} onClose={close} />;
}

export function AppShell() {
  const { tr } = useI18n();
  const { me } = useSession();
  const { panel, open, close, setSidebarOpen, sidebarCollapsed, toggleSidebar } = useShell();
  const navigate = useNavigate();
  const location = useLocation();
  const [path, setPath] = useState(location.pathname);

  // Close the off-canvas menu after navigating.
  if (path !== location.pathname) {
    setPath(location.pathname);
    setSidebarOpen(false);
  }

  // First visit with onboarding pending: offer it once per browser session (it stays skippable).
  useEffect(() => {
    if (!me.onboarding || me.onboarding.completed || location.pathname !== "/") return;
    try {
      if (window.sessionStorage.getItem(ONBOARDING_SEEN)) return;
      window.sessionStorage.setItem(ONBOARDING_SEEN, "1");
    } catch {
      return;
    }
    navigate("/boas-vindas", { replace: true });
  }, [me.onboarding, location.pathname, navigate]);

  useKeyboardShortcuts({
    onCommandPalette: () => open("palette"),
    onCreateItem: () => open("create"),
    onShowShortcuts: () => open("shortcuts"),
    onToggleSidebar: toggleSidebar,
    onGo: (target) => navigate(target === "inbox" ? "/inbox" : target === "esteira" ? "/esteira" : "/"),
  });

  return (
    <ChatDockProvider>
    <div className={cn("min-h-dvh min-[900px]:grid", sidebarCollapsed ? "min-[900px]:grid-cols-[minmax(0,1fr)]" : "min-[900px]:grid-cols-[250px_minmax(0,1fr)]")}>
      <a href="#conteudo" className="sr-only z-50 rounded-pill bg-primary-fill px-4 py-2 font-bold text-white focus:not-sr-only focus:fixed focus:top-2 focus:left-2">
        {tr("Skip to content", "Ir para o conteúdo")}
      </a>
      <Sidebar />
      <main id="conteudo" tabIndex={-1} className="flex min-w-0 flex-col outline-none">
        <Outlet />
      </main>
      <CommandPalette />
      <KeyboardShortcutsCheatsheet open={panel === "shortcuts"} onClose={close} />
      {panel === "create" && <GlobalCreate />}
      {/* The chat that stays open across pages (ADR 0008). */}
      <ChatDock />
    </div>
    </ChatDockProvider>
  );
}
