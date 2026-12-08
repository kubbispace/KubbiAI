import { useQuery } from "@tanstack/react-query";
import { Command } from "cmdk";
import { type ReactNode, useEffect, useState } from "react";
import type { Id } from "../../api/types";
import { type FilterTree, type ItemRef, type WorkItem, work } from "../../api/work";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { useI18n } from "../../i18n";
import { TypeIcon } from "./fields";
import type { SchemaIndex } from "./model";

function useDebounced<T>(value: T, ms = 250): T {
  const [current, setCurrent] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setCurrent(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return current;
}

/** Searchable item list (by key or title), for parent and links. */
export function ItemSearch({
  teamId,
  index,
  exclude = [],
  accept,
  onPick,
  placeholder,
}: {
  teamId?: Id | null;
  index: SchemaIndex;
  exclude?: string[];
  accept?: (item: WorkItem) => boolean;
  onPick: (item: WorkItem) => void;
  placeholder?: string;
}) {
  const { tr } = useI18n();
  const [q, setQ] = useState("");
  const query = useDebounced(q.trim());
  const filter: FilterTree = {
    op: "and",
    rules: [
      ...(teamId !== undefined && teamId !== null ? [{ field: "team_id", operator: "eq", value: Number(teamId) || teamId }] : []),
      ...(query ? [{ op: "or" as const, rules: [{ field: "text", operator: "contains", value: query }, { field: "key", operator: "eq", value: query.toUpperCase() }] }] : []),
    ],
  };
  const found = useQuery({ queryKey: ["work", "picker", filter], queryFn: ({ signal }) => work.search({ filter, sort: [{ field: "updated_at", dir: "desc" }], limit: 20 }, signal), retry: false });
  const items = (found.data?.data ?? []).filter((item) => !exclude.includes(item.key) && (!accept || accept(item)));
  return (
    <Command label={tr("Items", "Itens")} shouldFilter={false} loop>
      <Command.Input autoFocus value={q} onValueChange={setQ} placeholder={placeholder ?? tr("Search by key or title…", "Buscar por chave ou título…")} className="h-9 w-full border-b border-border-soft bg-transparent px-3 text-[13px] outline-none" />
      <Command.List className="max-h-72 overflow-y-auto p-1">
        {found.isFetching && !items.length ? (
          <Command.Loading>
            <p className="px-3 py-4 text-center text-[13px] text-muted">{tr("Searching…", "Buscando…")}</p>
          </Command.Loading>
        ) : (
          <Command.Empty className="px-3 py-4 text-center text-[13px] text-muted">{tr("No items found.", "Nenhum item encontrado.")}</Command.Empty>
        )}
        {items.map((item) => (
          <Command.Item key={item.key} value={item.key} onSelect={() => onPick(item)} className="flex h-8 items-center gap-2 rounded-md px-2 text-[13px]">
            <TypeIcon type={index.type(item.type)} />
            <span className="w-20 shrink-0 font-mono text-xs text-muted">{item.key}</span>
            <span className="min-w-0 flex-1 truncate">{item.title}</span>
          </Command.Item>
        ))}
      </Command.List>
    </Command>
  );
}

export function ItemPicker({
  value,
  onChange,
  teamId,
  index,
  label,
  exclude,
  accept,
  trigger,
}: {
  value: ItemRef | null | undefined;
  onChange: (item: WorkItem | null) => void;
  teamId?: Id | null;
  index: SchemaIndex;
  label: string;
  exclude?: string[];
  accept?: (item: WorkItem) => boolean;
  trigger?: ReactNode;
}) {
  const { t, tr } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger aria-label={label} className="inline-flex min-w-0 items-center gap-1.5 rounded px-1 py-0.5 text-left text-[13px] hover:bg-hover">
        {trigger ??
          (value ? (
            <>
              <span className="shrink-0 font-mono text-xs text-muted">{value.key}</span>
              <span className="truncate">{value.title}</span>
            </>
          ) : (
            <span className="text-subtle">{t("common.none")}</span>
          ))}
      </PopoverTrigger>
      <PopoverContent className="w-96 p-0">
        {value && (
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              onChange(null);
            }}
            className="flex h-8 w-full items-center border-b border-border-soft px-3 text-left text-xs font-semibold text-muted hover:bg-hover"
          >
            {tr(`Remove ${label.toLowerCase()}`, `Remover ${label.toLowerCase()}`)}
          </button>
        )}
        <ItemSearch
          teamId={teamId}
          index={index}
          exclude={exclude}
          accept={accept}
          onPick={(item) => {
            setOpen(false);
            onChange(item);
          }}
        />
      </PopoverContent>
    </Popover>
  );
}
