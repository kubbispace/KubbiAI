// Adaptado de Paperclip — ui/src/components/EmptyState.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. Licença MIT: veja web/THIRD_PARTY_NOTICES.md.
// Alterações: ícone lucide no lugar da arte, ação como nó React (link ou botão), textos em pt-BR.
import type { ReactNode } from "react";
import { cn } from "../lib/cn";

interface EmptyStateProps {
  icon?: ReactNode;
  /** Bold heading above the message. */
  title?: string;
  /** What to do first; empty states always say the first step. */
  message: ReactNode;
  action?: ReactNode;
  placement?: "center" | "upper";
  className?: string;
}

export function EmptyState({ icon, title, message, action, placement = "center", className }: EmptyStateProps) {
  return (
    <div className={cn("grid w-full justify-items-center text-center", placement === "center" ? "py-10" : "pt-6 pb-8", className)}>
      <div className="flex max-w-md flex-col items-center gap-3">
        {icon && (
          <div className="grid size-11 place-items-center rounded-full bg-primary-soft text-primary-fg" aria-hidden="true">
            {icon}
          </div>
        )}
        <div className="space-y-1">
          {title && <p className="text-base font-extrabold text-fg">{title}</p>}
          <p className="text-sm whitespace-pre-line text-muted">{message}</p>
        </div>
        {action}
      </div>
    </div>
  );
}
