import { LoaderCircle } from "lucide-react";
import { type ButtonHTMLAttributes, forwardRef, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { cn } from "../../lib/cn";
import { Tooltip } from "./tooltip";

export type ButtonVariant = "primary" | "solid" | "outline" | "ghost" | "danger" | "danger-ghost";
export type ButtonSize = "sm" | "md" | "lg";

const base =
  "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap font-semibold transition-colors disabled:pointer-events-none disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary";

// Design rule: every button with text is a pill. "primary" is the main action (filled,
// AA blue); "solid" is the same look (kept for call sites); "outline" is the secondary (dark border);
// "ghost" for low-weight actions. rounded-md stays for chips, Kbd and icon buttons.
const variants: Record<ButtonVariant, string> = {
  primary: "rounded-pill bg-primary-fill text-white hover:bg-primary-fill-hover",
  solid: "rounded-pill bg-primary-fill text-white hover:bg-primary-fill-hover",
  outline: "rounded-pill border border-fg/80 bg-surface text-fg hover:bg-hover",
  ghost: "rounded-pill text-muted hover:bg-hover hover:text-fg",
  danger: "rounded-pill border border-critical/70 bg-surface text-critical-fg hover:bg-critical-soft",
  "danger-ghost": "rounded-pill text-critical-fg hover:bg-critical-soft",
};

const sizes: Record<ButtonSize, string> = {
  sm: "h-7 px-3 text-[13px]",
  md: "h-8 px-3.5 text-[13px]",
  lg: "h-10 px-5 text-sm",
};

export function buttonClass(variant: ButtonVariant = "outline", size?: ButtonSize, className?: string): string {
  // The page's main action is 40 px unless a size is given (dialogs, bars and rows use md).
  return cn(base, variants[variant], sizes[size ?? (variant === "primary" ? "lg" : "md")], className);
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  busy?: boolean;
  icon?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "outline", size, busy, icon, className, type = "button", disabled, children, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={buttonClass(variant, size, className)}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {busy ? <LoaderCircle className="size-4 animate-spin" aria-hidden="true" /> : icon}
      {children}
    </button>
  );
});

export function LinkButton({
  to,
  variant = "outline",
  size,
  icon,
  className,
  children,
}: {
  to: string;
  variant?: ButtonVariant;
  size?: ButtonSize;
  icon?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Link to={to} className={buttonClass(variant, size, className)}>
      {icon}
      {children}
    </Link>
  );
}

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** Accessible name, also shown as the tooltip. */
  label: string;
  shortcut?: string;
  tone?: "default" | "danger";
}

/** 28 px icon button for rows and toolbars; the label doubles as tooltip. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, shortcut, tone = "default", className, type = "button", children, ...rest },
  ref,
) {
  return (
    <Tooltip content={label} shortcut={shortcut}>
      <button
        ref={ref}
        type={type}
        aria-label={label}
        className={cn(
          "inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted transition-colors hover:bg-hover hover:text-fg disabled:pointer-events-none disabled:opacity-40",
          tone === "danger" && "hover:bg-critical-soft hover:text-critical-fg",
          className,
        )}
        {...rest}
      >
        {children}
      </button>
    </Tooltip>
  );
});
