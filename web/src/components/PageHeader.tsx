import { Menu } from "lucide-react";
import type { ReactNode } from "react";
import { useShell } from "../context/shell";
import { cn } from "../lib/cn";

interface PageHeaderProps {
  title: ReactNode;
  /** Small trail before the title (e.g. "Esteira ›"). */
  crumbs?: ReactNode;
  actions?: ReactNode;
  className?: string;
  /** "p" when the page renders its own <h1> below (card detail). */
  titleTag?: "h1" | "p";
}

/** Sticky 56 px bar at the top of each page. */
export function PageHeader({ title, crumbs, actions, className, titleTag: TitleTag = "h1" }: PageHeaderProps) {
  const { setSidebarOpen, sidebarCollapsed, setSidebarCollapsed } = useShell();
  return (
    <header
      className={cn(
        "sticky top-0 z-20 flex h-14 shrink-0 items-center gap-3 border-b border-border-soft bg-bg/95 px-4 backdrop-blur md:px-6",
        className,
      )}
    >
      <button
        type="button"
        className={cn("-ml-1 inline-flex size-8 items-center justify-center rounded-md text-muted hover:bg-hover", !sidebarCollapsed && "min-[900px]:hidden")}
        aria-label="Abrir menu"
        title="Abrir menu ( [ )"
        onClick={() => (window.matchMedia("(min-width: 900px)").matches ? setSidebarCollapsed(false) : setSidebarOpen(true))}
      >
        <Menu className="size-5" aria-hidden="true" />
      </button>
      <div className="flex min-w-0 flex-1 items-center gap-2">
        {crumbs}
        <TitleTag className="truncate text-lg font-black">{title}</TitleTag>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  );
}

/** Page body with the standard gutter. */
export function PageBody({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("mx-auto w-full max-w-[1400px] px-4 py-5 md:px-6", className)}>{children}</div>;
}

/** White page card (radius 16, soft shadow, 16 px padding). */
export function Panel({ title, actions, children, className, bodyClassName }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClassName?: string }) {
  return (
    <section className={cn("rounded-card bg-surface shadow-card", className)}>
      {(title || actions) && (
        <header className="flex min-h-11 items-center justify-between gap-3 border-b border-border-soft px-4 py-2">
          {title && <h2 className="text-base font-black">{title}</h2>}
          {actions && <div className="flex items-center gap-1">{actions}</div>}
        </header>
      )}
      <div className={cn("p-4", bodyClassName)}>{children}</div>
    </section>
  );
}

/**
 * The one list surface (T4): a white card with radius 16 over the page background, for every list
 * (Inbox, Agentes, Heartbeats, Conectores, Biblioteca, Pessoas e times). A filter bar goes inside it.
 */
export function ListSurface({ children, className }: { children: ReactNode; className?: string }) {
  return <section className={cn("mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6", className)}>{children}</section>;
}
