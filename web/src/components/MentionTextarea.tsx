import { type KeyboardEvent, type TextareaHTMLAttributes, useId, useRef, useState } from "react";
import { cn } from "../lib/cn";
import { Avatar } from "./Person";
import { controlClass } from "./ui/field";

export interface MentionPerson {
  subject: string;
  name: string;
  avatar: string | null;
}

const fold = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
// "@" at the start or after a space, then up to 30 name characters, right before the caret.
const TRIGGER = /(^|\s)@([\p{L}\p{N}._-]{0,30})$/u;

/**
 * Textarea with "@" autocomplete of people (Avatar + name). Picking inserts the token
 * `@[Nome](subject)`, which the server turns into a mention and a notification.
 */
export function MentionTextarea({
  value,
  onChange,
  people,
  onSubmit,
  className,
  ...rest
}: Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "value" | "onChange" | "onSubmit"> & {
  value: string;
  onChange: (value: string) => void;
  people: MentionPerson[];
  /** Ctrl/Cmd+Enter. */
  onSubmit?: () => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const listId = useId();
  const [query, setQuery] = useState<{ start: number; text: string } | null>(null);
  const [active, setActive] = useState(0);
  const found = query ? people.filter((p) => fold(p.name).includes(fold(query.text)) || p.subject.toLowerCase().includes(query.text.toLowerCase())).slice(0, 8) : [];
  const open = Boolean(query) && found.length > 0;

  const detect = (el: HTMLTextAreaElement) => {
    const caret = el.selectionStart ?? el.value.length;
    const match = el.value.slice(0, caret).match(TRIGGER);
    const text = match?.[2] ?? "";
    setQuery(match ? { start: caret - text.length - 1, text } : null);
    setActive(0);
  };

  const pick = (person: MentionPerson) => {
    const el = ref.current;
    if (!el || !query) return;
    const caret = el.selectionStart ?? value.length;
    const token = `@[${person.name.replace(/[[\]]/g, "")}](${person.subject}) `;
    const next = value.slice(0, query.start) + token + value.slice(caret);
    const position = query.start + token.length;
    onChange(next);
    setQuery(null);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(position, position);
    });
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (open) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        setActive((i) => (i + (event.key === "ArrowDown" ? 1 : found.length - 1)) % found.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        const person = found[active];
        if (person) {
          event.preventDefault();
          pick(person);
          return;
        }
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setQuery(null);
        return;
      }
    }
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && onSubmit) {
      event.preventDefault();
      onSubmit();
    }
  };

  return (
    <div className="relative">
      <textarea
        ref={ref}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          detect(e.target);
        }}
        onKeyDown={onKeyDown}
        onClick={(e) => detect(e.currentTarget)}
        onBlur={() => window.setTimeout(() => setQuery(null), 120)}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open ? `${listId}-${active}` : undefined}
        className={cn(controlClass, "min-h-20 resize-y py-2 leading-relaxed", className)}
        {...rest}
      />
      {open && (
        <div id={listId} role="listbox" aria-label="Mencionar pessoa" className="absolute top-full left-2 z-30 mt-1 w-72 rounded-lg border border-border-soft bg-surface p-1 shadow-pop">
          {found.map((person, i) => (
            <div
              key={person.subject}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              tabIndex={-1}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(person);
              }}
              onMouseEnter={() => setActive(i)}
              onKeyDown={() => undefined}
              className={cn("flex h-8 cursor-pointer items-center gap-2 rounded-md px-2 text-[13px]", i === active && "bg-hover")}
            >
              <Avatar name={person.name} subject={person.subject} src={person.avatar} size={20} decorative />
              <span className="min-w-0 flex-1 truncate">{person.name}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
