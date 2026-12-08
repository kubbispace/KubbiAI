import { createContext, type ReactNode, useCallback, useContext, useMemo, useState } from "react";

import type { Id } from "../api/types";

type Panel = "palette" | "shortcuts" | "create" | null;

/** What "Create item" starts with (space, the AI pipeline switch, a parent). */
export interface CreateDefaults {
  teamId?: Id | null;
  pipeline?: boolean;
}

interface ShellValue {
  panel: Panel;
  open: (panel: Exclude<Panel, null>, defaults?: CreateDefaults) => void;
  close: () => void;
  createDefaults: CreateDefaults;
  /** Off-canvas menu (below 900 px). */
  sidebarOpen: boolean;
  setSidebarOpen: (open: boolean | ((current: boolean) => boolean)) => void;
  /** Desktop menu hidden with "[" (remembered in this browser). */
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (collapsed: boolean | ((current: boolean) => boolean)) => void;
  /** "[": collapses the desktop menu, or opens/closes the off-canvas one on small screens. */
  toggleSidebar: () => void;
}

const COLLAPSED_KEY = "kubbiai.menu-recolhido";
const readCollapsed = () => {
  try {
    return window.localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
};
const isDesktop = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(min-width: 900px)").matches;

const ShellContext = createContext<ShellValue | null>(null);

/** UI chrome state shared by the sidebar, shortcuts and pages (palette, cheatsheet, composer). */
export function ShellProvider({ children }: { children: ReactNode }) {
  const [panel, setPanel] = useState<Panel>(null);
  const [createDefaults, setCreateDefaults] = useState<CreateDefaults>({});
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setCollapsed] = useState(readCollapsed);
  const open = useCallback((next: Exclude<Panel, null>, defaults?: CreateDefaults) => {
    setCreateDefaults(defaults ?? {});
    setPanel(next);
  }, []);
  const close = useCallback(() => setPanel(null), []);
  const setSidebarCollapsed = useCallback((next: boolean | ((current: boolean) => boolean)) => {
    setCollapsed((current) => {
      const value = typeof next === "function" ? next(current) : next;
      try {
        window.localStorage.setItem(COLLAPSED_KEY, value ? "1" : "0");
      } catch {
        // per-browser convenience only
      }
      return value;
    });
  }, []);
  const toggleSidebar = useCallback(() => (isDesktop() ? setSidebarCollapsed((v) => !v) : setSidebarOpen((v) => !v)), [setSidebarCollapsed]);
  const value = useMemo(
    () => ({ panel, open, close, createDefaults, sidebarOpen, setSidebarOpen, sidebarCollapsed, setSidebarCollapsed, toggleSidebar }),
    [panel, open, close, createDefaults, sidebarOpen, sidebarCollapsed, setSidebarCollapsed, toggleSidebar],
  );
  return <ShellContext.Provider value={value}>{children}</ShellContext.Provider>;
}

export function useShell(): ShellValue {
  const value = useContext(ShellContext);
  if (!value) throw new Error("useShell outside ShellProvider");
  return value;
}
