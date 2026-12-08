import {
  type Announcements,
  closestCorners,
  DndContext,
  type DragEndEvent,
  type DragOverEvent,
  DragOverlay,
  type DragStartEvent,
  KeyboardSensor,
  PointerSensor,
  type UniqueIdentifier,
  useDroppable,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { ChevronDown, ChevronRight, Flag, GripVertical, ListChecks } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { Id } from "../../api/types";
import { type BoardColumn, type WorkItem, work } from "../../api/work";
import { Avatar } from "../../components/Person";
import { RunningDots } from "../../components/RunningDots";
import { StageGlyph } from "../../components/StatusGlyph";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { stageName } from "../../lib/labels";
import { EpicChip, PriorityIcon, TypeIcon } from "./fields";
import { formatDay, type GroupBy, groupItems, isOverdue, type SchemaIndex } from "./model";
import { invalidateWork, moveItem, refusalText } from "./save";
import { SlaBadge } from "./sla";

const SEP = "\u0001";
const cellId = (lane: string, column: string) => `${lane}${SEP}${column}`;
const splitCell = (id: string) => {
  const [lane = "", column = ""] = id.split(SEP);
  return { lane, column };
};
type Cells = Record<string, string[]>;


/* ---------- Card ---------- */

/** The one item card (board, AI pipeline board): title, epic, stage, type, key, priority, SLA, points, assignee. */
export function ItemCard({ item, index, overlay, handle }: { item: WorkItem; index: SchemaIndex; overlay?: boolean; handle?: ReactNode }) {
  const { tr } = useI18n();
  const { nameOf, avatarOf, stages } = useSession();
  const type = index.type(item.type);
  const status = index.status(item.status);
  const assignee = item.assignee ? (item.assignee_person?.display_name ?? nameOf(item.assignee)) : null;
  const overdue = isOverdue(item, status);
  const pipe = item.pipeline && item.stage ? { stage: item.stage, name: item.stage_name ?? stageName(item.stage, stages) } : null;
  return (
    <div
      className={cn(
        "group relative rounded-lg border border-border-soft bg-surface p-2.5 text-left shadow-[0_1px_0_rgba(0,0,0,0.04)] transition-colors hover:border-primary/50",
        overlay && "rotate-1 border-primary shadow-pop",
        item.flagged && "border-l-4 border-l-yellow",
      )}
    >
      <div className="flex items-start gap-1">
        <Link
          to={`/itens/${encodeURIComponent(item.key)}`}
          className="line-clamp-3 min-w-0 flex-1 text-[13px] leading-snug font-semibold after:absolute after:inset-0 after:content-[''] focus-visible:outline-none focus-visible:after:rounded-lg focus-visible:after:outline-2 focus-visible:after:outline-primary"
        >
          {item.title}
        </Link>
        {handle}
      </div>
      {(item.epic || pipe) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          {item.epic && <EpicChip epic={item.epic} />}
          {pipe && (
            <span className="inline-flex items-center gap-1 text-xs font-semibold text-muted">
              <StageGlyph stage={pipe.stage} size="sm" />
              {pipe.name}
              {(pipe.stage === "refinamento" || pipe.stage === "execucao") && <RunningDots label={tr("AI working", "IA trabalhando")} />}
            </span>
          )}
        </div>
      )}
      <div className="mt-2 flex items-center gap-1.5">
        <TypeIcon type={type} />
        <span className={cn("font-mono text-xs text-muted", status?.category === "done" && "line-through")}>{item.key}</span>
        {item.flagged && <Flag className="size-3.5 text-yellow-fg" role="img" aria-label={tr("Flagged", "Sinalizado")} />}
        <PriorityIcon value={item.priority} name={index.priorityName(item.priority)} />
        {item.subtasks && item.subtasks.total > 0 && (
          <span
            className="inline-flex items-center gap-0.5 font-mono text-xs text-muted"
            title={tr(`${item.subtasks.done} of ${item.subtasks.total} subtasks completed`, `${item.subtasks.done} de ${item.subtasks.total} subtarefas concluídas`)}
          >
            <ListChecks className="size-3.5" aria-hidden="true" />
            {item.subtasks.done}/{item.subtasks.total}
          </span>
        )}
        {item.sla && <SlaBadge sla={item.sla} compact />}
        {overdue && <span className="font-mono text-xs font-bold text-critical-fg">{formatDay(item.due_date)}</span>}
        <span className="ml-auto flex items-center gap-1.5">
          {item.estimate !== null && item.estimate !== undefined && (
            <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-gray-soft px-1.5 font-mono text-xs font-bold text-muted" title={tr("Points", "Pontos")}>
              {item.estimate}
            </span>
          )}
          {item.assignee ? (
            <Avatar name={assignee ?? ""} subject={item.assignee} src={item.assignee_person?.avatar_url ?? avatarOf(item.assignee)} size={24} />
          ) : (
            <span className="size-6 rounded-full border border-dashed border-border" title={tr("Unassigned", "Sem responsável")} />
          )}
        </span>
      </div>
    </div>
  );
}

function SortableCard({ item, index }: { item: WorkItem; index: SchemaIndex }) {
  const { tr } = useI18n();
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: item.key });
  return (
    <div ref={setNodeRef} data-card-row={item.key} style={{ transform: CSS.Transform.toString(transform), transition }} className={cn(isDragging && "opacity-40")} {...listeners}>
      <ItemCard
        item={item}
        index={index}
        handle={
          <button
            ref={setActivatorNodeRef}
            type="button"
            {...attributes}
            aria-label={tr(`Move ${item.key}`, `Mover ${item.key}`)}
            className="relative z-10 -mt-0.5 -mr-1 inline-flex size-6 shrink-0 cursor-grab items-center justify-center rounded text-subtle opacity-0 group-hover:opacity-100 hover:bg-hover focus-visible:opacity-100"
          >
            <GripVertical className="size-3.5" aria-hidden="true" />
          </button>
        }
      />
    </div>
  );
}

/* ---------- Cell (lane × column) ---------- */

function Cell({ id, keys, byKey, index, blocked, highlight }: { id: string; keys: string[]; byKey: Map<string, WorkItem>; index: SchemaIndex; blocked: boolean; highlight: boolean }) {
  const { setNodeRef, isOver } = useDroppable({ id, disabled: blocked });
  return (
    <SortableContext id={id} items={keys} strategy={verticalListSortingStrategy}>
      <div
        ref={setNodeRef}
        data-board-cell={id}
        className={cn(
          "flex min-h-20 w-[272px] shrink-0 flex-col gap-1.5 rounded-lg bg-surface-2 p-1.5 transition-colors",
          blocked && "opacity-45",
          (highlight || isOver) && !blocked && "bg-primary-soft/70 ring-2 ring-primary/50",
        )}
      >
        {keys.map((key) => {
          const item = byKey.get(key);
          return item ? <SortableCard key={key} item={item} index={index} /> : null;
        })}
      </div>
    </SortableContext>
  );
}

/* ---------- Board ---------- */

function LaneHeader({ by, label, laneId, count, open, onToggle, sample }: { by: GroupBy; label: string; laneId: string; count: number; open: boolean; onToggle: () => void; sample?: WorkItem }) {
  const { avatarOf } = useSession();
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} className="flex h-8 items-center gap-2 rounded px-1 text-left text-[13px] font-extrabold hover:bg-hover">
      {open ? <ChevronDown className="size-4" aria-hidden="true" /> : <ChevronRight className="size-4" aria-hidden="true" />}
      {by === "assignee" && laneId && <Avatar name={label} subject={laneId} src={sample?.assignee_person?.avatar_url ?? avatarOf(laneId)} size={20} decorative />}
      {by === "epic" && sample?.epic ? <EpicChip epic={sample.epic} /> : by === "priority" && sample?.priority ? <PriorityIcon value={sample.priority} /> : null}
      <span className="truncate">{by === "epic" && sample?.epic ? sample.epic.key : label}</span>
      <span className="font-mono text-xs font-semibold text-subtle">{count}</span>
    </button>
  );
}

export function Board({ items, columns, index, lanesBy, boardId }: { items: WorkItem[]; columns: BoardColumn[]; index: SchemaIndex; lanesBy: GroupBy; boardId?: Id }) {
  const { locale, tr } = useI18n();
  const toast = useToast();
  const { nameOf } = useSession();
  const byKey = useMemo(() => new Map(items.map((item) => [item.key, item])), [items]);
  const lanes = useMemo(() => groupItems(items, lanesBy === "status" ? "none" : lanesBy, index, nameOf, locale), [items, lanesBy, index, nameOf, locale]);
  const columnOf = (status: string) => columns.find((c) => c.statuses.includes(status));
  const outside = items.filter((item) => !columnOf(item.status)).length;

  const build = (): Cells => {
    const next: Cells = {};
    for (const lane of lanes) {
      for (const column of columns) next[cellId(lane.id, column.id)] = [];
      for (const item of lane.items) {
        const column = columnOf(item.status);
        if (column) next[cellId(lane.id, column.id)]?.push(item.key);
      }
    }
    return next;
  };
  const [cells, setCells] = useState<Cells>(build);
  const [active, setActive] = useState<string | null>(null);
  const [overCell, setOverCell] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const snapshot = useRef<Cells>({});
  const origin = useRef<{ lane: string; column: string } | null>(null);
  const busy = useRef(false);

  // Server data wins whenever nothing is being dragged or saved.
  // biome-ignore lint/correctness/useExhaustiveDependencies: rebuild only when the data or the layout changes.
  useEffect(() => {
    if (!active && !busy.current) setCells(build());
  }, [items, columns, lanes]);

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }));

  const cellOf = (id: UniqueIdentifier, from: Cells = cells): string | undefined => {
    const text = String(id);
    if (text in from) return text;
    return Object.keys(from).find((cell) => from[cell]?.includes(text));
  };
  const activeItem = active ? byKey.get(active) : undefined;
  const allowedColumn = (column: BoardColumn) =>
    !activeItem || column.statuses.some((s) => index.canMove(activeItem.status, s));
  const columnName = (id: UniqueIdentifier) => {
    const cell = cellOf(id);
    return cell ? (columns.find((c) => c.id === splitCell(cell).column)?.name ?? "") : "";
  };

  const onDragStart = ({ active: a }: DragStartEvent) => {
    snapshot.current = cells;
    const cell = cellOf(a.id);
    origin.current = cell ? splitCell(cell) : null;
    setActive(String(a.id));
  };

  // The card only moves between columns on drop: live cross-column moves make dnd-kit re-measure in a loop.
  // While dragging, the target cell is highlighted instead.
  const targetOf = (overId: UniqueIdentifier): string | null => {
    const start = origin.current;
    const target = cellOf(overId);
    if (!start || !target) return null;
    const dest = cellId(start.lane, splitCell(target).column);
    const column = columns.find((c) => c.id === splitCell(dest).column);
    return column && allowedColumn(column) ? dest : null;
  };

  const onDragOver = ({ over }: DragOverEvent) => {
    const dest = over ? targetOf(over.id) : null;
    setOverCell((current) => (current === dest ? current : dest));
  };

  const revert = (message: string) => {
    setCells(snapshot.current);
    toast.error(message);
  };

  const onDragEnd = async ({ active: a, over }: DragEndEvent) => {
    const key = String(a.id);
    setActive(null);
    setOverCell(null);
    const item = byKey.get(key);
    const start = origin.current;
    const from = start ? cellId(start.lane, start.column) : null;
    const cell = over ? targetOf(over.id) : null;
    origin.current = null;
    if (!item || !start || !from || !cell || !over) return;
    const overKey = String(over.id);
    let list: string[];
    if (cell === from) {
      const current = cells[from] ?? [];
      list = current.includes(overKey) && overKey !== key ? arrayMove(current, current.indexOf(key), current.indexOf(overKey)) : current;
      setCells((state) => ({ ...state, [from]: list }));
    } else {
      list = (cells[cell] ?? []).filter((k) => k !== key);
      const at = list.indexOf(overKey);
      list.splice(at < 0 ? list.length : at, 0, key);
      setCells((state) => ({ ...state, [from]: (state[from] ?? []).filter((k) => k !== key), [cell]: list }));
    }
    const { column: columnId } = splitCell(cell);
    const column = columns.find((c) => c.id === columnId);
    const position = list.indexOf(key);
    const before = list[position + 1] ?? null;
    const after = position > 0 ? (list[position - 1] ?? null) : null;
    const moved = columnId !== start.column;
    const reordered = moved || (snapshot.current[cell] ?? []).indexOf(key) !== position;
    if (!column || !reordered) return;

    busy.current = true;
    const originName = columns.find((c) => c.id === start.column)?.name ?? tr("its previous column", "a coluna de origem");
    try {
      if (boardId !== undefined && boardId !== null) {
        // Saved board: the server picks the first status of the column the flow allows, checks gates and ranks.
        try {
          await work.move(boardId, { key, column_id: column.id, before_key: before, after_key: after });
        } catch (error) {
          return revert(tr(`${item.key} returned to ${originName}: ${refusalText(error)}`, `${item.key} voltou para ${originName}: ${refusalText(error)}`));
        }
        if (moved) toast.success(tr(`${item.key} moved to ${column.name}.`, `${item.key} foi para ${column.name}.`));
        return;
      }
      if (moved) {
        // Prefer the status of the column that holds in the item's current stage (pipeline items).
        const candidates = column.statuses.filter((s) => index.canMove(item.status, s));
        const holds = (statusKey: string) => {
          const stages = index.status(statusKey)?.stages;
          return !item.pipeline || !item.stage || stages === null || stages === undefined || stages.includes(item.stage);
        };
        const to = candidates.find(holds) ?? candidates[0];
        if (to === undefined) return revert(tr(`${item.key}: the team workflow does not allow moving to ${column.name}.`, `${item.key}: o fluxo do time não permite ir para ${column.name}.`));
        try {
          await moveItem(item, to);
        } catch (error) {
          return revert(tr(`${item.key} returned to ${originName}: ${refusalText(error)}`, `${item.key} voltou para ${originName}: ${refusalText(error)}`));
        }
      }
      if (before || after) {
        try {
          await work.rank(key, { before_key: before, after_key: after });
        } catch (error) {
          if (!moved) return revert(tr(`Could not reorder ${item.key}: ${refusalText(error)}`, `Não foi possível reordenar ${item.key}: ${refusalText(error)}`));
        }
      }
      if (moved) toast.success(tr(`${item.key} moved to ${column.name}.`, `${item.key} foi para ${column.name}.`));
    } finally {
      busy.current = false;
      invalidateWork();
    }
  };

  const announcements: Announcements = {
    onDragStart: ({ active: a }) => tr(`Picked up ${a.id}. Use arrow keys to move and Space to drop.`, `${a.id} pego. Use as setas para mover e espaço para soltar.`),
    onDragOver: ({ active: a, over }) =>
      over
        ? tr(`${a.id} over column ${columnName(over.id)}.`, `${a.id} sobre a coluna ${columnName(over.id)}.`)
        : tr(`${a.id} outside columns.`, `${a.id} fora das colunas.`),
    onDragEnd: ({ active: a, over }) =>
      over
        ? tr(`${a.id} dropped in ${columnName(over.id)}.`, `${a.id} solto em ${columnName(over.id)}.`)
        : tr(`${a.id} dropped outside the board.`, `${a.id} solto fora do quadro.`),
    onDragCancel: ({ active: a }) => tr(`Move of ${a.id} cancelled.`, `Movimento de ${a.id} cancelado.`),
  };

  const counts = new Map(columns.map((c) => [c.id, Object.entries(cells).reduce((n, [id, keys]) => (splitCell(id).column === c.id ? n + keys.length : n), 0)]));

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCorners}
      onDragStart={onDragStart}
      onDragOver={onDragOver}
      onDragEnd={(e) => void onDragEnd(e)}
      onDragCancel={() => {
        setActive(null);
        setOverCell(null);
        origin.current = null;
        setCells(snapshot.current);
      }}
      accessibility={{
        announcements,
        screenReaderInstructions: {
          draggable: tr(
            "To move an item, press Space or Enter, use arrow keys, and press Space again to drop. Press Esc to cancel.",
            "Para mover um item, pressione espaço ou Enter, use as setas e pressione espaço de novo para soltar. Esc cancela.",
          ),
        },
      }}
    >
      <div className="overflow-x-auto px-4 pt-3 pb-6 md:px-6">
        <div className="flex w-max gap-3">
          {columns.map((column) => {
            const n = counts.get(column.id) ?? 0;
            const over = column.wip_max !== null && column.wip_max !== undefined && n > column.wip_max;
            const under = column.wip_min !== null && column.wip_min !== undefined && n < column.wip_min;
            return (
              <header
                key={column.id}
                className={cn(
                  "flex h-9 w-[272px] shrink-0 items-center gap-2 rounded-lg border px-2.5",
                  over ? "border-critical/60 bg-critical-soft text-critical-fg" : under ? "border-yellow/60 bg-yellow-soft text-yellow-fg" : "border-transparent bg-surface-2",
                  activeItem && !allowedColumn(column) && "opacity-45",
                )}
              >
                <h2 className="truncate text-sm font-extrabold text-fg">{column.name}</h2>
                <span
                  className={cn("ml-auto font-mono text-xs font-bold", !over && !under && "text-subtle")}
                  title={column.wip_max ? tr(`WIP: ${n} of max ${column.wip_max}`, `WIP: ${n} de no máximo ${column.wip_max}`) : tr(`${n} ${n === 1 ? "item" : "items"}`, `${n} ${n === 1 ? "item" : "itens"}`)}
                >
                  {column.wip_max ? `${n}/${column.wip_max}` : n}
                </span>
                {over && <span className="sr-only">{tr("over WIP limit", "acima do limite de WIP")}</span>}
              </header>
            );
          })}
        </div>
        {lanes.map((lane) => {
          const open = !collapsed.has(lane.id);
          const laneCount = columns.reduce((n, c) => n + (cells[cellId(lane.id, c.id)]?.length ?? 0), 0);
          return (
            <section key={lane.id} aria-label={lanesBy === "none" ? tr("Board", "Quadro") : lane.label} className="mt-2">
              {lanesBy !== "none" && lanesBy !== "status" && (
                <LaneHeader
                  by={lanesBy}
                  label={lane.label}
                  laneId={lane.id}
                  count={laneCount}
                  open={open}
                  sample={lane.items[0]}
                  onToggle={() =>
                    setCollapsed((current) => {
                      const next = new Set(current);
                      if (next.has(lane.id)) next.delete(lane.id);
                      else next.add(lane.id);
                      return next;
                    })
                  }
                />
              )}
              {open && (
                <div className="flex w-max gap-3">
                  {columns.map((column) => {
                    const id = cellId(lane.id, column.id);
                    return (
                      <Cell
                        key={id}
                        id={id}
                        keys={cells[id] ?? []}
                        byKey={byKey}
                        index={index}
                        blocked={Boolean(activeItem) && !allowedColumn(column)}
                        highlight={overCell === id}
                      />
                    );
                  })}
                </div>
              )}
            </section>
          );
        })}
        {outside > 0 && (
          <p className="mt-3 text-xs text-muted">
            {tr(
              `${outside} ${outside === 1 ? "item is" : "items are"} in a status with no column on this board.`,
              `${outside} ${outside === 1 ? "item" : "itens"} em status sem coluna neste quadro.`,
            )}
          </p>
        )}
      </div>
      <DragOverlay>{activeItem ? <ItemCard item={activeItem} index={index} overlay /> : null}</DragOverlay>
    </DndContext>
  );
}
