import { ArrowDown, ArrowUp, Check, ChevronDown, ChevronRight, Columns3, X } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { Id } from "../../api/types";
import { type FieldDefinition, type ItemPatch, type WorkItem, work } from "../../api/work";
import { Avatar } from "../../components/Person";
import { RelativeTime } from "../../components/RelativeTime";
import { Button } from "../../components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { describeCode } from "../../lib/errors";
import { shouldHandlePageShortcut } from "../../lib/keyboardShortcuts";
import { readStored, writeStored } from "../../lib/storage";
import { EpicChip, FieldEditor, PersonList, PersonPicker, PriorityIcon, PriorityPicker, StatusPill, TypeIcon, usePeople } from "./fields";
import { byRank, fieldText, type GroupBy, groupItems, isOverdue, type SchemaIndex } from "./model";
import { mainClock, SlaBadge } from "./sla";
import { StatusMenu } from "./StatusMenu";
import { invalidateWork, isVersionConflict, refusalText, saveItem } from "./save";

interface ColumnDef {
  id: string;
  label: string;
  width: number;
  sort?: (item: WorkItem) => string | number;
  cell: (item: WorkItem) => ReactNode;
}

const DEFAULT_COLUMNS = ["type", "key", "title", "status", "assignee", "priority", "estimate", "epic", "updated"];

function useColumnsPref(teamId: Id): [string[], (next: string[] | null) => void] {
  const key = `kubbiai.work.columns.${teamId}`;
  const [cols, setCols] = useState<string[]>(() => {
    try {
      const stored = readStored(key);
      const parsed = stored ? (JSON.parse(stored) as unknown) : null;
      return Array.isArray(parsed) && parsed.every((c) => typeof c === "string") ? parsed : DEFAULT_COLUMNS;
    } catch {
      return DEFAULT_COLUMNS;
    }
  });
  return [
    cols,
    (next) => {
      writeStored(key, next ? JSON.stringify(next) : null);
      setCols(next ?? DEFAULT_COLUMNS);
    },
  ];
}

const inlineNumber = "h-7 w-full rounded border border-transparent bg-transparent px-1 text-right font-mono text-[13px] hover:border-border-soft focus:border-primary focus:bg-surface focus:outline-none";

export function ItemList({ items, index, teamId, groupBy }: { items: WorkItem[]; index: SchemaIndex; teamId: Id; groupBy: GroupBy }) {
  const { locale, tr } = useI18n();
  const navigate = useNavigate();
  const [cursor, setCursor] = useState<string | null>(null);
  // j / k move the cursor over the rows as shown (sorting and groups included); Enter opens the item.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!shouldHandlePageShortcut(event) || !["j", "k", "Enter"].includes(event.key)) return;
      if (event.key === "Enter") {
        if (!cursor || (event.target instanceof HTMLElement && event.target.closest("button, a, [role='button']"))) return;
        event.preventDefault();
        navigate(`/itens/${encodeURIComponent(cursor)}`);
        return;
      }
      const rows = Array.from(document.querySelectorAll<HTMLElement>("[data-card-row]"), (row) => row.dataset.cardRow ?? "").filter(Boolean);
      if (!rows.length) return;
      event.preventDefault();
      const at = cursor ? rows.indexOf(cursor) : -1;
      const next = rows[event.key === "j" ? Math.min(rows.length - 1, at + 1) : Math.max(0, at - 1)] ?? rows[0];
      setCursor(next ?? null);
      if (next) document.querySelector(`[data-card-row="${CSS.escape(next)}"]`)?.scrollIntoView({ block: "nearest" });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [cursor, navigate]);
  const toast = useToast();
  const { nameOf, avatarOf } = useSession();
  const people = usePeople(teamId);
  const [visible, setVisible] = useColumnsPref(teamId);
  const [sort, setSort] = useState<{ id: string; dir: 1 | -1 } | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const customFields = (index.schema.fields ?? []).filter((f) => !f.archived);

  const edit = async (item: WorkItem, patch: ItemPatch) => {
    try {
      await saveItem(item, patch, { onMerged: () => toast.info(tr(`${item.key}: merged with someone else's changes.`, `${item.key}: mesclado com mudanças de outra pessoa.`)) });
    } catch (error) {
      if (isVersionConflict(error)) toast.error(tr(`${item.key} changed while you were editing: reloaded the list. Please redo your edit.`, `${item.key} mudou enquanto você editava: recarreguei a lista. Refaça a edição.`));
      else toast.error(`${item.key}: ${refusalText(error)}`);
      invalidateWork();
    }
  };

  const native: ColumnDef[] = [
    { id: "type", label: tr("Type", "Tipo"), width: 44, sort: (i) => index.type(i.type)?.name ?? "", cell: (i) => <TypeIcon type={index.type(i.type)} /> },
    {
      id: "key",
      label: tr("Key", "Chave"),
      width: 104,
      sort: (i) => i.key.replace(/\d+/g, (n) => n.padStart(8, "0")),
      cell: (i) => (
        <Link to={`/itens/${encodeURIComponent(i.key)}`} className="font-mono text-xs text-muted hover:text-primary-fg hover:underline">
          {i.key}
        </Link>
      ),
    },
    {
      id: "title",
      label: tr("Title", "Título"),
      width: 360,
      sort: (i) => i.title.toLowerCase(),
      cell: (i) => (
        <Link to={`/itens/${encodeURIComponent(i.key)}`} className="block truncate font-semibold hover:text-primary-fg" title={i.title}>
          {i.title}
        </Link>
      ),
    },
    { id: "status", label: "Status", width: 170, sort: (i) => index.statuses.findIndex((s) => s.key === i.status), cell: (i) => <StatusMenu item={i} index={index} /> },
    {
      id: "assignee",
      label: tr("Assignee", "Responsável"),
      width: 180,
      sort: (i) => (i.assignee ? nameOf(i.assignee) : "~"),
      cell: (i) => <PersonPicker label={tr(`Assignee of ${i.key}`, `Responsável de ${i.key}`)} value={i.assignee} teamId={teamId} onChange={(assignee) => void edit(i, { assignee })} />,
    },
    {
      id: "sla",
      label: "SLA",
      width: 140,
      sort: (i) => {
        const due = mainClock(i.sla)?.due_at;
        return due ? Date.parse(due) : Number.MAX_SAFE_INTEGER;
      },
      cell: (i) => (i.sla ? <SlaBadge sla={i.sla} /> : null),
    },
    { id: "priority", label: tr("Priority", "Prioridade"), width: 140, sort: (i) => i.priority ?? 9, cell: (i) => <PriorityPicker value={i.priority} names={index.priorities} onChange={(priority) => void edit(i, { priority })} /> },
    {
      id: "estimate",
      label: tr("Points", "Pontos"),
      width: 72,
      sort: (i) => i.estimate ?? -1,
      cell: (i) => (
        <input
          key={`${i.key}-${i.version}`}
          type="number"
          inputMode="decimal"
          aria-label={tr(`Points of ${i.key}`, `Pontos de ${i.key}`)}
          defaultValue={i.estimate ?? ""}
          className={inlineNumber}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
          onBlur={(e) => {
            const raw = e.currentTarget.value.trim();
            const next = raw === "" ? null : Number(raw);
            if (next !== (i.estimate ?? null) && (next === null || Number.isFinite(next))) void edit(i, { estimate: next });
          }}
        />
      ),
    },
    { id: "epic", label: tr("Epic", "Épico"), width: 170, sort: (i) => i.epic?.title ?? "~", cell: (i) => (i.epic ? <EpicChip epic={i.epic} /> : null) },
    {
      id: "parent",
      label: tr("Parent", "Pai"),
      width: 110,
      sort: (i) => i.parent?.key ?? "~",
      cell: (i) =>
        i.parent ? (
          <Link to={`/itens/${encodeURIComponent(i.parent.key)}`} className="font-mono text-xs text-muted hover:underline" title={i.parent.title}>
            {i.parent.key}
          </Link>
        ) : null,
    },
    {
      id: "labels",
      label: tr("Labels", "Categorias"),
      width: 170,
      cell: (i) => (
        <span className="flex gap-1 overflow-hidden">
          {(i.labels ?? []).map((l) => (
            <span key={l} className="shrink-0 rounded border border-border-soft px-1.5 text-xs">
              {l}
            </span>
          ))}
        </span>
      ),
    },
    {
      id: "reporter",
      label: tr("Reporter", "Relator"),
      width: 160,
      sort: (i) => (i.reporter ? nameOf(i.reporter) : "~"),
      cell: (i) =>
        i.reporter ? (
          <span className="flex items-center gap-1.5 truncate">
            <Avatar name={i.reporter_person?.display_name ?? nameOf(i.reporter)} subject={i.reporter} src={i.reporter_person?.avatar_url ?? avatarOf(i.reporter)} size={20} decorative />
            {i.reporter_person?.display_name ?? nameOf(i.reporter)}
          </span>
        ) : null,
    },
    {
      id: "due_date",
      label: tr("Due date", "Entrega"),
      width: 130,
      sort: (i) => i.due_date ?? "~",
      cell: (i) => (
        <input
          key={`${i.key}-${i.version}`}
          type="date"
          aria-label={tr(`Due date of ${i.key}`, `Entrega de ${i.key}`)}
          defaultValue={i.due_date?.slice(0, 10) ?? ""}
          className={cn(inlineNumber, "text-left", isOverdue(i, index.status(i.status)) && "font-bold text-critical-fg")}
          onBlur={(e) => {
            const next = e.currentTarget.value || null;
            if (next !== (i.due_date?.slice(0, 10) ?? null)) void edit(i, { due_date: next });
          }}
        />
      ),
    },
    {
      id: "updated",
      label: tr("Updated", "Atualizado"),
      width: 110,
      sort: (i) => -(i.updated_at ? Date.parse(i.updated_at) : 0),
      cell: (i) => (
        <RelativeTime value={i.updated_at} />
      ),
    },
  ];
  const custom: ColumnDef[] = customFields.map((field: FieldDefinition) => ({
    id: `f:${field.key}`,
    label: field.label,
    width: field.kind === "longtext" ? 240 : field.kind === "number" || field.kind === "bool" ? 100 : 170,
    sort: (i) => fieldText(field, i.fields?.[field.key], nameOf) || "~",
    cell: (i) =>
      field.applies_to?.length && !field.applies_to.includes(i.type) ? null : (
        <FieldEditor field={field} value={i.fields?.[field.key]} teamId={teamId} onChange={(value) => void edit(i, { fields: { [field.key]: value } })} />
      ),
  }));
  const all = [...native, ...custom];
  const columns = all.filter((c) => visible.includes(c.id)).sort((a, b) => visible.indexOf(a.id) - visible.indexOf(b.id));

  const sortColumn = sort ? all.find((c) => c.id === sort.id) : undefined;
  const sortValue = sortColumn?.sort;
  const sorted = !sort || !sortValue
    ? [...items].sort(byRank)
    : [...items].sort((a, b) => {
        const x = sortValue(a);
        const y = sortValue(b);
        return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), locale)) * sort.dir;
      });
  const groups = groupItems(sorted, groupBy, index, nameOf, locale);
  const allSelected = items.length > 0 && items.every((i) => selected.has(i.key));
  const toggle = (key: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const bulk = async (input: { patch?: ItemPatch; to_status?: string }, what: string) => {
    const keys = [...selected];
    setBulkBusy(true);
    try {
      const results = await work.bulk({ keys, ...input });
      const failed = results.filter((r) => !r.ok);
      const ok = results.length - failed.length;
      if (failed.length) {
        const first = failed.slice(0, 2).map((r) => `${r.key}: ${r.error ? (describeCode(r.error) ?? r.error) : tr("rejected", "recusado")}`);
        toast.error(
          tr(
            `${what}: ${ok} updated, ${failed.length} rejected. ${first.join(" · ")}`,
            `${what}: ${ok} ${ok === 1 ? "atualizado" : "atualizados"}, ${failed.length} ${failed.length === 1 ? "recusado" : "recusados"}. ${first.join(" · ")}`,
          ),
        );
        setSelected(new Set(failed.map((r) => r.key)));
      } else {
        toast.success(tr(`${what}: ${ok} ${ok === 1 ? "item" : "items"} updated.`, `${what}: ${ok} ${ok === 1 ? "item atualizado" : "itens atualizados"}.`));
        setSelected(new Set());
      }
    } catch (error) {
      toast.error(`${what}: ${refusalText(error)}`);
    } finally {
      setBulkBusy(false);
      invalidateWork();
    }
  };

  const selectable = customFields.filter((f) => f.kind === "select");
  const tableWidth = 40 + columns.reduce((n, c) => n + c.width, 0);

  return (
    <div className="relative">
      <div className="flex items-center justify-end gap-2 px-4 pt-2 md:px-6">
        <Popover>
          <PopoverTrigger className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border-soft bg-surface px-2 text-[13px] font-semibold text-muted hover:bg-hover">
            <Columns3 className="size-3.5" aria-hidden="true" /> {tr("Columns", "Colunas")}
          </PopoverTrigger>
          <PopoverContent align="end" className="max-h-96 w-64 overflow-y-auto">
            <p className="px-2 pt-1 pb-1 text-sm font-extrabold text-fg">{tr("Built-in fields", "Campos nativos")}</p>
            {native.map((c) => (
              <ColumnToggle key={c.id} label={c.label} on={visible.includes(c.id)} locked={c.id === "title"} onToggle={() => setVisible(visible.includes(c.id) ? visible.filter((v) => v !== c.id) : [...visible, c.id])} />
            ))}
            {custom.length > 0 && <p className="px-2 pt-2 pb-1 text-sm font-extrabold text-fg">{tr("Team fields", "Campos do time")}</p>}
            {custom.map((c) => (
              <ColumnToggle key={c.id} label={c.label} on={visible.includes(c.id)} onToggle={() => setVisible(visible.includes(c.id) ? visible.filter((v) => v !== c.id) : [...visible, c.id])} />
            ))}
            <button type="button" onClick={() => setVisible(null)} className="mt-1 h-8 w-full rounded-md border-t border-border-soft px-2 text-left text-xs font-bold text-primary-fg hover:bg-hover">
              {tr("Reset to default", "Restaurar padrão")}
            </button>
          </PopoverContent>
        </Popover>
      </div>
      <div className="mx-4 mt-3 mb-20 overflow-x-auto rounded-card bg-surface shadow-card md:mx-6">
        <table className="w-full table-fixed border-separate border-spacing-0 text-[13px]" style={{ minWidth: tableWidth }}>
          <thead>
            <tr>
              <th className="sticky top-0 z-10 w-10 border-b border-border-soft bg-surface px-2 py-1.5 text-left" style={{ width: 40 }}>
                <input type="checkbox" aria-label={tr("Select all", "Selecionar todos")} checked={allSelected} onChange={() => setSelected(allSelected ? new Set() : new Set(items.map((i) => i.key)))} className="accent-primary" />
              </th>
              {columns.map((c) => (
                <th key={c.id} className="sticky top-0 z-10 border-b border-border-soft bg-surface px-2 py-1.5 text-left text-xs font-bold text-muted" style={{ width: c.width }} aria-sort={sort?.id === c.id ? (sort.dir === 1 ? "ascending" : "descending") : undefined}>
                  {c.sort ? (
                    <button type="button" className="inline-flex items-center gap-1 hover:text-fg" onClick={() => setSort(sort?.id === c.id ? (sort.dir === 1 ? { id: c.id, dir: -1 } : null) : { id: c.id, dir: 1 })}>
                      {c.label}
                      {sort?.id === c.id && (sort.dir === 1 ? <ArrowUp className="size-3" aria-hidden="true" /> : <ArrowDown className="size-3" aria-hidden="true" />)}
                    </button>
                  ) : (
                    c.label
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => {
              const open = !collapsed.has(group.id);
              return [
                groupBy !== "none" && (
                  <tr key={`g-${group.id}`}>
                    <td colSpan={columns.length + 1} className="border-b border-border-soft bg-surface-2 px-2 py-1">
                      <button
                        type="button"
                        aria-expanded={open}
                        onClick={() =>
                          setCollapsed((current) => {
                            const next = new Set(current);
                            if (next.has(group.id)) next.delete(group.id);
                            else next.add(group.id);
                            return next;
                          })
                        }
                        className="inline-flex items-center gap-1.5 text-[13px] font-extrabold"
                      >
                        {open ? <ChevronDown className="size-3.5" aria-hidden="true" /> : <ChevronRight className="size-3.5" aria-hidden="true" />}
                        {groupBy === "priority" && <PriorityIcon value={group.items[0]?.priority} />}
                        {groupBy === "status" && <StatusPill status={index.status(group.items[0]?.status)} />}
                        {groupBy !== "status" && group.label}
                        <span className="font-mono text-xs font-semibold text-subtle">{group.items.length}</span>
                      </button>
                    </td>
                  </tr>
                ),
                ...(open
                  ? group.items.map((item) => (
                      <tr
                        key={item.key}
                        data-card-row={item.key}
                        aria-current={cursor === item.key ? "true" : undefined}
                        className={cn("group h-9", selected.has(item.key) ? "bg-selected" : "hover:bg-hover", cursor === item.key && "bg-hover shadow-[inset_3px_0_0_var(--primary)]")}
                      >
                        <td className="border-b border-border-soft/70 px-2">
                          <input type="checkbox" aria-label={tr(`Select ${item.key}`, `Selecionar ${item.key}`)} checked={selected.has(item.key)} onChange={() => toggle(item.key)} className="accent-primary" />
                        </td>
                        {columns.map((c) => (
                          <td key={c.id} className="truncate border-b border-border-soft/70 px-1.5">
                            {c.cell(item)}
                          </td>
                        ))}
                      </tr>
                    ))
                  : []),
              ];
            })}
          </tbody>
        </table>
      </div>

      {selected.size > 0 && (
        <div role="toolbar" aria-label={tr("Bulk edit", "Edição em massa")} className="fixed inset-x-0 bottom-4 z-30 mx-auto flex w-fit max-w-[calc(100vw-32px)] flex-wrap items-center gap-2 rounded-full border border-border-soft bg-surface px-3 py-1.5 shadow-pop">
          <span className="px-1 text-[13px] font-extrabold">
            {tr(`${selected.size} selected`, `${selected.size} ${selected.size === 1 ? "selecionado" : "selecionados"}`)}
          </span>
          <BulkMenu label="Status" busy={bulkBusy}>
            {(close) =>
              index.statuses.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => {
                    close();
                    void bulk({ to_status: s.key }, `Status → ${s.name}`);
                  }}
                  className="flex h-8 w-full items-center rounded-md px-2 text-left hover:bg-hover"
                >
                  <StatusPill status={s} />
                </button>
              ))
            }
          </BulkMenu>
          <BulkMenu label={tr("Assignee", "Responsável")} busy={bulkBusy} wide>
            {(close) => (
              <PersonList
                people={people}
                selected={[]}
                allowNone
                onPick={(assignee) => {
                  close();
                  void bulk({ patch: { assignee } }, tr("Assignee", "Responsável"));
                }}
              />
            )}
          </BulkMenu>
          <BulkMenu label={tr("Priority", "Prioridade")} busy={bulkBusy}>
            {(close) =>
              index.priorities.map((p) => (
                <button
                  key={p.value}
                  type="button"
                  onClick={() => {
                    close();
                    void bulk({ patch: { priority: p.value } }, `${tr("Priority", "Prioridade")} → ${p.name}`);
                  }}
                  className="flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[13px] hover:bg-hover"
                >
                  <PriorityIcon value={p.value} name={p.name} /> {p.name}
                </button>
              ))
            }
          </BulkMenu>
          {selectable.length > 0 && (
            <BulkMenu label={tr("Field", "Campo")} busy={bulkBusy} wide>
              {(close) =>
                selectable.map((field) => (
                  <div key={field.key} className="py-1">
                    <p className="px-2 text-sm font-extrabold text-fg">{field.label}</p>
                    {(field.options ?? [])
                      .filter((o) => !o.archived)
                      .map((o) => (
                        <button
                          key={o.id}
                          type="button"
                          onClick={() => {
                            close();
                            void bulk({ patch: { fields: { [field.key]: o.id } } }, `${field.label} → ${o.label}`);
                          }}
                          className="flex h-7 w-full items-center rounded-md px-2 text-left text-[13px] hover:bg-hover"
                        >
                          {o.label}
                        </button>
                      ))}
                  </div>
                ))
              }
            </BulkMenu>
          )}
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())} aria-label={tr("Clear selection", "Limpar seleção")}>
            <X className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      )}
    </div>
  );
}

function ColumnToggle({ label, on, locked, onToggle }: { label: string; on: boolean; locked?: boolean; onToggle: () => void }) {
  return (
    <button type="button" disabled={locked} onClick={onToggle} className="flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[13px] hover:bg-hover disabled:opacity-60" aria-pressed={on}>
      <span className={cn("flex size-4 items-center justify-center rounded border", on ? "border-primary-fill bg-primary-fill text-white" : "border-border")}>{on && <Check className="size-3" aria-hidden="true" />}</span>
      {label}
    </button>
  );
}

function BulkMenu({ label, busy, wide, children }: { label: string; busy: boolean; wide?: boolean; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger disabled={busy} className="inline-flex h-7 items-center gap-1 rounded-full border border-border-soft px-2.5 text-[13px] font-semibold hover:bg-hover disabled:opacity-60">
        {label} <ChevronDown className="size-3" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent side="top" className={cn("max-h-80 overflow-y-auto", wide ? "w-72 p-0" : "w-56")}>
        {children(() => setOpen(false))}
      </PopoverContent>
    </Popover>
  );
}
