import { ExternalLink } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../lib/cn";

/**
 * A reference to another screen from inside a flow (dialog, drawer, wizard step): it opens in a
 * new tab so the person never loses what they were doing.
 */
export function RefLink({ to, children, className, title }: { to: string; children: ReactNode; className?: string; title?: string }) {
  return (
    <a href={`/kubbi/app${to}`} target="_blank" rel="noopener noreferrer" title={title} className={cn("inline-flex items-center gap-1 hover:underline", className)}>
      {children}
      <ExternalLink className="size-3 shrink-0 opacity-70" aria-hidden="true" />
      <span className="sr-only"> (abre em nova aba)</span>
    </a>
  );
}
