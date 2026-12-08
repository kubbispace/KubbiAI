import { CircleAlert, CircleCheck, Info, X } from "lucide-react";
import { createContext, type ReactNode, useCallback, useContext, useMemo, useRef, useState } from "react";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";

type Tone = "success" | "error" | "info";
interface Item {
  id: number;
  tone: Tone;
  message: string;
}

interface ToastApi {
  success: (message: string) => void;
  error: (message: string) => void;
  info: (message: string) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

const ICON: Record<Tone, ReactNode> = {
  success: <CircleCheck className="size-4 text-green-fg" aria-hidden="true" />,
  error: <CircleAlert className="size-4 text-critical-fg" aria-hidden="true" />,
  info: <Info className="size-4 text-primary-fg" aria-hidden="true" />,
};

/** Own toasts (no sonner: it injects a <style> element that the CSP blocks). */
export function ToastProvider({ children }: { children: ReactNode }) {
  const { tr } = useI18n();
  const [items, setItems] = useState<Item[]>([]);
  const counter = useRef(0);
  const dismiss = useCallback((id: number) => setItems((list) => list.filter((item) => item.id !== id)), []);
  const push = useCallback(
    (tone: Tone, message: string) => {
      const id = ++counter.current;
      setItems((list) => [...list.slice(-3), { id, tone, message }]);
      window.setTimeout(() => dismiss(id), tone === "error" ? 7000 : 4000);
    },
    [dismiss],
  );
  const api = useMemo<ToastApi>(
    () => ({ success: (m) => push("success", m), error: (m) => push("error", m), info: (m) => push("info", m) }),
    [push],
  );
  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="pointer-events-none fixed right-4 bottom-4 z-[60] flex w-[min(380px,calc(100vw-32px))] flex-col gap-2" aria-live="polite">
        {items.map((item) => (
          <div
            key={item.id}
            role={item.tone === "error" ? "alert" : "status"}
            className={cn("pointer-events-auto flex items-start gap-2.5 rounded-lg border border-border-soft bg-surface px-3 py-2.5 text-[13px] font-semibold shadow-pop")}
          >
            <span className="mt-0.5">{ICON[item.tone]}</span>
            <span className="flex-1">{item.message}</span>
            <button type="button" onClick={() => dismiss(item.id)} className="text-subtle hover:text-fg" aria-label={tr("Dismiss notice", "Fechar aviso")}>
              <X className="size-3.5" aria-hidden="true" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const value = useContext(ToastContext);
  if (!value) throw new Error("useToast outside ToastProvider");
  return value;
}
