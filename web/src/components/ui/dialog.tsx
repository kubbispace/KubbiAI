import { X } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { IconButton } from "./button";
import { PortalContainer } from "./portal";

type Variant = "modal" | "drawer" | "peek";

interface DialogProps {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  /** Visually hidden title when the header is custom. */
  label?: string;
  variant?: Variant;
  size?: "sm" | "md" | "lg" | "xl";
  /** Renders the body inside a <form>; the footer submit button submits it. */
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void;
  footer?: ReactNode;
  /** Replaces the default header (title + close). */
  header?: ReactNode;
  bodyClassName?: string;
  /** Extra classes on the <dialog> (e.g. position of the command palette). */
  className?: string;
  children: ReactNode;
}

const SIZES = { sm: "w-[min(420px,calc(100vw-32px))]", md: "w-[min(560px,calc(100vw-32px))]", lg: "w-[min(760px,calc(100vw-32px))]", xl: "w-[min(960px,calc(100vw-32px))]" };

/** First field of the body: what a dialog is opened for (never the close button). */
const FIRST_FIELD = "[data-autofocus], input:not([type='hidden']):not([type='checkbox']):not([type='radio']):not([disabled]), textarea:not([disabled]), select:not([disabled]), [cmdk-input]";

/** A Radix popover, menu or listbox open above the dialog owns Esc; a tooltip does not. */
export function hasOpenLayer(): boolean {
  return Boolean(document.querySelector("[data-radix-popper-content-wrapper] :is([role='dialog'], [role='menu'], [role='listbox']), [data-radix-menu-content][data-state='open']"));
}

/**
 * Initial focus: the marked element, else the first field of the body, else the title (or the body),
 * never the close button. Headings get tabindex=-1 so they can take focus without entering the Tab order.
 */
export function focusInitial(dialog: HTMLElement) {
  const body = dialog.querySelector<HTMLElement>("[data-dialog-body]") ?? dialog;
  const target =
    dialog.querySelector<HTMLElement>("[data-autofocus]") ??
    body.querySelector<HTMLElement>(FIRST_FIELD) ??
    dialog.querySelector<HTMLElement>("h1, h2, [data-dialog-title]") ??
    body;
  if (!target.matches("input, textarea, select, button, a[href], [tabindex]")) target.tabIndex = -1;
  target.focus({ preventScroll: true });
}

/** Whether focus sits where it should not start (outside, on the dialog box itself, or on a close button). */
const misplaced = (dialog: HTMLElement) => {
  const active = document.activeElement as HTMLElement | null;
  return !active || !dialog.contains(active) || active === dialog || Boolean(active.closest("[data-dialog-close], [aria-label='Fechar'], [aria-label='Close']"));
};

const VARIANT_CLASS: Record<Variant, string> = {
  modal: "m-auto max-h-[calc(100vh-48px)] rounded-card shadow-pop",
  drawer: "my-0 mr-0 ml-auto h-dvh max-h-dvh w-[min(640px,100vw)] max-w-none rounded-l-card shadow-pop",
  // Non-modal side panel: the list behind stays usable; Esc closes it.
  peek: "fixed inset-y-0 right-0 left-auto z-40 m-0 h-dvh max-h-dvh w-[min(560px,100vw)] max-w-none border-l border-border-soft shadow-pop",
};

/**
 * Native <dialog>: modal and drawer use showModal() (focus trap, Esc, inert page from the browser);
 * peek uses show(). Popovers inside get this element as portal container to stay above it.
 */
export function Dialog({
  open,
  onClose,
  title,
  label,
  variant = "modal",
  size = "md",
  onSubmit,
  footer,
  header,
  bodyClassName,
  className,
  children,
}: DialogProps) {
  const { t } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  const [node, setNode] = useState<HTMLDialogElement | null>(null);
  const titleId = useId();
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      if (variant === "peek") dialog.show();
      else dialog.showModal();
      // showModal() focuses the first focusable: move it to the field the dialog is for (children may
      // still be mounting, so try now and on the next frame).
      focusInitial(dialog);
      const frame = requestAnimationFrame(() => {
        if (misplaced(dialog)) focusInitial(dialog);
      });
      return () => cancelAnimationFrame(frame);
    }
    if (!open && dialog.open) dialog.close();
  }, [open, variant]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const onCancel = (event: Event) => {
      event.preventDefault();
      onCloseRef.current();
    };
    dialog.addEventListener("cancel", onCancel);
    return () => dialog.removeEventListener("cancel", onCancel);
  }, []);

  // A non-modal dialog gets no "cancel" event: close the peek on Esc unless a modal or an open
  // popover/menu above it takes the key (a tooltip does not count: one Esc closes the peek).
  useEffect(() => {
    if (variant !== "peek" || !open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || hasOpenLayer()) return;
      if (document.querySelector("dialog[open][data-variant='modal'], dialog[open][data-variant='drawer']")) return;
      const active = document.activeElement;
      if (event.defaultPrevented && active && !ref.current?.contains(active) && active !== document.body) return;
      onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [variant, open]);

  const head =
    header ??
    (title ? (
      <header className="flex items-start justify-between gap-3 px-5 pt-4 pb-2 pr-14">
        <h2 id={titleId} className="text-lg font-black">
          {title}
        </h2>
      </header>
    ) : null);

  const inner = (
    <div className="relative flex h-full max-h-[inherit] flex-col">
      {head}
      <div data-dialog-body="" className={cn("min-h-0 flex-1 overflow-y-auto px-5 pb-5", bodyClassName)}>
        {open && children}
      </div>
      {footer && <footer className="flex flex-wrap justify-end gap-2 border-t border-border-soft px-5 py-3">{footer}</footer>}
      {/* After the body in the tab order (fields first), drawn at the top right. */}
      {title && !header && (
        <span data-dialog-close="" className="absolute top-3.5 right-3.5">
          <IconButton label={t("common.close")} onClick={onClose} shortcut="Esc">
            <X className="size-4" aria-hidden="true" />
          </IconButton>
        </span>
      )}
    </div>
  );

  return (
    <dialog
      ref={(element) => {
        ref.current = element;
        if (element !== node) setNode(element);
      }}
      data-variant={variant}
      onKeyDown={(event) => {
        // One Esc closes, even when a tooltip took the key first (Radix calls preventDefault on it).
        if (event.key !== "Escape" || variant === "peek" || hasOpenLayer()) return;
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
      }}
      aria-labelledby={title && !header ? titleId : undefined}
      aria-label={label}
      className={cn("bg-surface p-0 text-fg", VARIANT_CLASS[variant], variant === "modal" && SIZES[size], className)}
    >
      <PortalContainer.Provider value={node}>
        {onSubmit ? (
          <form
            className="contents"
            onSubmit={(event) => {
              event.preventDefault();
              onSubmit(event);
            }}
          >
            {inner}
          </form>
        ) : (
          inner
        )}
      </PortalContainer.Provider>
    </dialog>
  );
}
