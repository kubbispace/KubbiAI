import { Command } from "cmdk";
import { Check, ChevronDown, X } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";

export interface ChipOption {
  value: string;
  label: string;
  hint?: string;
  icon?: ReactNode;
}

interface ChipSelectProps {
  label: string;
  icon?: ReactNode;
  value: string | null;
  options: ChipOption[];
  onChange: (value: string | null) => void;
  /** Text when nothing is chosen (e.g. "Deixe a IA sugerir"). */
  placeholder?: string;
  /** Applied filters render as removable chips. */
  removable?: boolean;
  className?: string;
}

/** Property/filter chip with a searchable popover (non-modal, CSP-safe). */
export function ChipSelect({ label, icon, value, options, onChange, placeholder, removable, className }: ChipSelectProps) {
  const { t, tr } = useI18n();
  const [open, setOpen] = useState(false);
  const resolvedPlaceholder = placeholder ?? tr("All", "Todos");
  const current = options.find((option) => option.value === value);
  const active = Boolean(current);
  return (
    <span className={cn("inline-flex h-7 items-stretch overflow-hidden rounded-md border text-[13px]", active ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted", className)}>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger className="inline-flex items-center gap-1.5 px-2 font-semibold hover:bg-hover/60">
          {icon}
          <span className={active ? "text-primary-fg/80" : ""}>{label}:</span>
          <span className={cn("max-w-40 truncate", active ? "font-extrabold" : "font-semibold text-subtle")}>{current?.label ?? resolvedPlaceholder}</span>
          {!(removable && active) && <ChevronDown className="size-3 opacity-70" aria-hidden="true" />}
        </PopoverTrigger>
        <PopoverContent className="w-72 p-0">
          <Command label={label} loop>
            {options.length > 7 && (
              <Command.Input autoFocus placeholder={tr(`Search ${label.toLowerCase()}…`, `Buscar ${label.toLowerCase()}…`)} className="h-9 w-full border-b border-border-soft bg-transparent px-3 text-[13px] outline-none" />
            )}
            <Command.List className="max-h-72 overflow-y-auto p-1">
              <Command.Empty className="px-3 py-4 text-center text-[13px] text-muted">{t("palette.empty")}</Command.Empty>
              <Command.Item
                value={`__none ${resolvedPlaceholder}`}
                onSelect={() => {
                  onChange(null);
                  setOpen(false);
                }}
                className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px] text-muted"
              >
                <span className="w-4">{value === null && <Check className="size-3.5" aria-hidden="true" />}</span>
                {resolvedPlaceholder}
              </Command.Item>
              {options.map((option) => (
                <Command.Item
                  key={option.value}
                  value={`${option.label} ${option.hint ?? ""} ${option.value}`}
                  onSelect={() => {
                    onChange(option.value);
                    setOpen(false);
                  }}
                  className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px]"
                >
                  <span className="w-4">{option.value === value && <Check className="size-3.5 text-primary" aria-hidden="true" />}</span>
                  {option.icon}
                  <span className="flex-1 truncate">{option.label}</span>
                  {option.hint && <span className="font-mono text-xs text-subtle">{option.hint}</span>}
                </Command.Item>
              ))}
            </Command.List>
          </Command>
        </PopoverContent>
      </Popover>
      {removable && active && (
        <button type="button" onClick={() => onChange(null)} aria-label={tr(`Remove ${label} filter`, `Remover filtro ${label}`)} className="border-l border-primary/30 px-1.5 hover:bg-primary/10">
          <X className="size-3" aria-hidden="true" />
        </button>
      )}
    </span>
  );
}
