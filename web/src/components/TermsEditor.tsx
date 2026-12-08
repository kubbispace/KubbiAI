// A team's categories (or components) on an item, with suggestions while typing: the terms the team
// already uses come first (most used on top), and a new one can be created on the spot, as in Jira's
// labels field. What is created is kept in the team's catalog by the server when the item is saved.
// Keyboard: ↑/↓ choose, Enter adds, Esc closes, Backspace on an empty field removes the last one.
import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useId, useMemo, useRef, useState } from "react";
import { type TermKind, work } from "../api/work";
import type { Id } from "../api/types";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { queryClient } from "../lib/queries";

const MAX = 50;
const SHOWN = 8;

export const termsKey = (teamId: Id | null | undefined, kind: TermKind) => ["work", "terms", String(teamId ?? ""), kind] as const;

export function TermsEditor({ value, onChange, label, teamId, kind }: { value: string[]; onChange: (next: string[]) => void; label: string; teamId: Id | null | undefined; kind: TermKind }) {
  const { t, tr } = useI18n();
  const [draft, setDraft] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  const terms = useQuery({ queryKey: termsKey(teamId, kind), queryFn: ({ signal }) => work.terms(teamId as Id, kind, signal), enabled: open && teamId != null, staleTime: 30_000 });
  const typed = draft.trim().slice(0, MAX);
  const chosen = new Set(value.map((v) => v.toLocaleLowerCase()));
  const options = useMemo(() => {
    const query = typed.toLocaleLowerCase();
    const found = (terms.data?.data ?? []).filter((t) => !chosen.has(t.name.toLocaleLowerCase()) && (!query || t.name.toLocaleLowerCase().includes(query)));
    // Prefix matches first, then the rest, keeping the server's order (most used) inside each group.
    found.sort((a, b) => Number(!a.name.toLocaleLowerCase().startsWith(query)) - Number(!b.name.toLocaleLowerCase().startsWith(query)));
    const list: { name: string; uses: number | null }[] = found.slice(0, SHOWN);
    const exists = (terms.data?.data ?? []).some((t) => t.name.toLocaleLowerCase() === query) || chosen.has(query);
    if (typed && !exists) list.push({ name: typed, uses: null });
    return list;
  }, [terms.data, typed, chosen]);

  const add = (name: string) => {
    const clean = name.trim().slice(0, MAX);
    if (!clean || chosen.has(clean.toLocaleLowerCase())) return;
    onChange([...value, clean]);
    setDraft("");
    setActive(0);
    // The server keeps the new term for the team; ask again next time the list opens.
    void queryClient.invalidateQueries({ queryKey: termsKey(teamId, kind) });
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((i) => Math.min(i + 1, Math.max(0, options.length - 1)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(0, i - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const pick = open ? options[active] : null;
      add(pick ? pick.name : typed);
    } else if (e.key === "Escape") {
      setOpen(false);
    } else if (e.key === "Backspace" && !draft && value.length) {
      onChange(value.slice(0, -1));
    }
  };

  const showList = open && (options.length > 0 || terms.isLoading);
  return (
    <span className="relative flex min-w-0 flex-wrap items-center gap-1">
      {value.map((v) => (
        <span key={v} className="inline-flex items-center gap-0.5 rounded border border-border-soft py-px pr-0.5 pl-1.5 text-xs">
          {v}
          <button type="button" onClick={() => onChange(value.filter((x) => x !== v))} aria-label={tr(`Remove ${v}`, `Remover ${v}`)} className="rounded p-0.5 hover:bg-hover">
            <X className="size-3" aria-hidden="true" />
          </button>
        </span>
      ))}
      <input
        ref={input}
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && options[active] ? `${listId}-${active}` : undefined}
        value={draft}
        maxLength={MAX}
        onChange={(e) => {
          setDraft(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
        placeholder={tr("+ add", "+ adicionar")}
        aria-label={tr(`Add to ${label}`, `Adicionar em ${label}`)}
        className="h-6 w-28 min-w-0 rounded border border-transparent bg-transparent px-1 text-xs hover:border-border-soft focus:border-primary focus:outline-none"
      />
      {showList && (
        <div id={listId} role="listbox" aria-label={tr(`Suggestions for ${label}`, `Sugestões de ${label}`)} className="absolute top-full right-0 z-30 mt-1 max-h-64 w-64 max-w-[calc(100vw-2rem)] overflow-y-auto rounded-lg border border-border bg-surface py-1 text-xs shadow-lg">
          {terms.isLoading && !options.length ? (
            <p className="px-3 py-1.5 text-muted">{t("common.loading")}</p>
          ) : (
            options.map((o, i) => (
              <div
                key={`${o.name}-${o.uses ?? "new"}`}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === active}
                tabIndex={-1}
                // mousedown, not click: the input keeps the focus, so the list does not close first.
                onMouseDown={(e) => {
                  e.preventDefault();
                  add(o.name);
                }}
                onMouseEnter={() => setActive(i)}
                onKeyDown={() => undefined}
                className={cn("flex cursor-pointer items-center gap-2 px-3 py-1.5", i === active && "bg-hover")}
              >
                {o.uses === null ? (
                  <>
                    <Plus className="size-3.5 text-primary-fg" aria-hidden="true" />
                    <span>
                      {tr("Create ", "Criar ")}<span className="font-bold">“{o.name}”</span>{tr(" for the team", " para o time")}
                    </span>
                  </>
                ) : (
                  <>
                    <span className="min-w-0 flex-1 truncate">{o.name}</span>
                    <span className="shrink-0 text-[11px] text-subtle">{o.uses === 1 ? tr("1 item", "1 item") : tr(`${o.uses} items`, `${o.uses} itens`)}</span>
                  </>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </span>
  );
}
