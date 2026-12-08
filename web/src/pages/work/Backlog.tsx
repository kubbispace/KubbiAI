import {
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
import { ChevronDown, ChevronRight, GripVertical, Pencil, Plus } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { Id } from "../../api/types";
import { type BacklogData, type Sprint, type WorkItem, work } from "../../api/work";
import { Avatar } from "../../components/Person";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { QuickCreate } from "./create";
import { EpicChip, PriorityIcon, TypeIcon } from "./fields";
import { byRank, isClosed, type SchemaIndex } from "./model";
import { SlaBadge } from "./sla";
import { CapacityMeter, CompleteSprintDialog, SprintDialog, sprintDates, sprintPoints, StartSprintDialog } from "./sprints";
import { invalidateWork, refusalText, saveItem } from "./save";
import { StatusMenu } from "./StatusMenu";

const BACKLOG = "backlog";
const sprintSection = (id: Id) => `sprint:${id}`;
type Sections = Record<string, string[]>;

function RowView({ item, index, handle, overlay }: { item: WorkItem; index: SchemaIndex; handle?: ReactNode; overlay?: boolean }) {
  const { tr } = useI18n();
  const { nameOf, avatarOf } = useSession();
  const closed = isClosed(index.status(item.status));
  return (
    <div className={cn("flex h-10 items-center gap-2.5 border-b border-border-soft/70 bg-surface px-2 text-[13px]", overlay && "rounded-md border shadow-pop")}>
      {handle}
      <TypeIcon type={index.type(item.type)} />
      <Link to={`/itens/${encodeURIComponent(item.key)}`} className={cn("w-24 shrink-0 font-mono text-xs text-muted hover:underline", closed && "line-through")}>
        {item.key}
      </Link>
      <Link to={`/itens/${encodeURIComponent(item.key)}`} className="min-w-0 flex-1 truncate font-semibold hover:text-primary-fg">
        {item.title}
      </Link>
      {item.sla && <SlaBadge sla={item.sla} compact />}
      {item.epic && <EpicChip epic={item.epic} className="hidden md:inline-flex" />}
      <StatusMenu item={item} index={index} />
      <PriorityIcon value={item.priority} name={index.priorityName(item.priority)} />
      <span className="inline-flex h-5 min-w-6 items-center justify-center rounded-full bg-gray-soft px-1.5 font-mono text-xs font-bold text-muted" title={tr("Points", "Pontos")}>
        {item.estimate ?? "–"}
      </span>
      {item.assignee ? (
        <Avatar name={item.assignee_person?.display_name ?? nameOf(item.assignee)} subject={item.assignee} src={item.assignee_person?.avatar_url ?? avatarOf(item.assignee)} size={24} />
      ) : (
        <span className="size-6 rounded-full border border-dashed border-border" title={tr("Unassigned", "Sem responsável")} />
      )}
    </div>
  );
}

function SortableRow({ item, index }: { item: WorkItem; index: SchemaIndex }) {
  const { tr } = useI18n();
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: item.key });
  return (
    <li ref={setNodeRef} style={{ transform: CSS.Transform.toString(transform), transition }} className={cn(isDragging && "opacity-40")}>
      <RowView
        item={item}
        index={index}
        handle={
          <button
            ref={setActivatorNodeRef}
            type="button"
            {...attributes}
            {...listeners}
            aria-label={tr(`Move ${item.key}`, `Mover ${item.key}`)}
            className="inline-flex size-6 shrink-0 cursor-grab items-center justify-center rounded text-subtle hover:bg-hover"
          >
            <GripVertical className="size-3.5" aria-hidden="true" />
          </button>
        }
      />
    </li>
  );
}

function Section({ id, keys, byKey, index, highlight, empty }: { id: string; keys: string[]; byKey: Map<string, WorkItem>; index: SchemaIndex; highlight: boolean; empty: string }) {
  const { setNodeRef } = useDroppable({ id });
  return (
    <SortableContext id={id} items={keys} strategy={verticalListSortingStrategy}>
      <ol ref={setNodeRef} className="relative min-h-11">
        {keys.map((key) => {
          const item = byKey.get(key);
          return item ? <SortableRow key={key} item={item} index={index} /> : null;
        })}
        {!keys.length && <li className="flex h-11 items-center justify-center border-b border-dashed border-border-soft text-xs text-subtle">{empty}</li>}
        {highlight && <li aria-hidden="true" className="pointer-events-none absolute inset-0 rounded-b-card bg-primary-soft/40 ring-2 ring-primary/60 ring-inset" />}
      </ol>
    </SortableContext>
  );
}

/** Backlog with sprint sections (Jira-like): drag between sprints and the backlog, start and complete sprints. */
export function Backlog({ data, keep, index, teamId, sprintsAvailable }: { data: BacklogData; keep: Set<string> | null; index: SchemaIndex; teamId: Id; sprintsAvailable: boolean }) {
  const { tr } = useI18n();
  const toast = useToast();
  const sprints: Sprint[] = data.sprints;
  const open = sprints.filter((s) => s.state !== "closed").sort((a, b) => (a.state === "active" ? -1 : b.state === "active" ? 1 : (a.start_date ?? "~").localeCompare(b.start_date ?? "~")));
  const active = open.find((s) => s.state === "active");
  const items = useMemo<WorkItem[]>(() => [...data.sprints.flatMap((s) => s.items.map((i) => ({ ...i, sprint_id: s.id }))), ...data.backlog.items.map((i) => ({ ...i, sprint_id: null }))], [data]);
  const byKey = useMemo(() => new Map<string, WorkItem>(items.map((i) => [i.key, i])), [items]);

  // The server lists each section in rank order; the filters of the toolbar narrow what is shown.
  const build = (): Sections => {
    const next: Sections = { [BACKLOG]: [] };
    const shown = (i: WorkItem) => (!keep || keep.has(i.key)) && (index.type(i.type)?.level ?? 0) <= 0;
    for (const s of data.sprints) if (s.state !== "closed") next[sprintSection(s.id)] = [...s.items].sort(byRank).filter(shown).map((i) => i.key);
    next[BACKLOG] = [...data.backlog.items].sort(byRank).filter((i) => shown(i) && !isClosed(index.status(i.status))).map((i) => i.key);
    return next;
  };
  const [sections, setSections] = useState<Sections>(build);
  const [dragging, setDragging] = useState<string | null>(null);
  const [overSection, setOverSection] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [dialog, setDialog] = useState<{ kind: "create" | "edit" | "start" | "complete"; sprint?: Sprint } | null>(null);
  const origin = useRef<string | null>(null);
  const snapshot = useRef<Sections>({});
  const busy = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: rebuild when the data changes and nothing is moving.
  useEffect(() => {
    if (!dragging && !busy.current) setSections(build());
  }, [data, keep, index]);

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }));
  const sectionOf = (id: UniqueIdentifier): string | null => {
    const text = String(id);
    if (text in sections) return text;
    return Object.keys(sections).find((s) => sections[s]?.includes(text)) ?? null;
  };
  const nameOfSection = (id: string | null) => (!id ? "" : id === BACKLOG ? "Backlog" : (open.find((s) => sprintSection(s.id) === id)?.name ?? ""));

  const onDragStart = ({ active: a }: DragStartEvent) => {
    snapshot.current = sections;
    origin.current = sectionOf(a.id);
    setDragging(String(a.id));
  };
  const onDragOver = ({ over }: DragOverEvent) => {
    const target = over ? sectionOf(over.id) : null;
    setOverSection((current) => (current === target ? current : target));
  };
  const onDragEnd = async ({ active: a, over }: DragEndEvent) => {
    const key = String(a.id);
    const from = origin.current;
    const to = over ? sectionOf(over.id) : null;
    setDragging(null);
    setOverSection(null);
    origin.current = null;
    if (!from || !to || !over) return;
    const overKey = String(over.id);
    let list: string[];
    if (from === to) {
      const current = sections[from] ?? [];
      if (!current.includes(overKey) || overKey === key) return;
      list = arrayMove(current, current.indexOf(key), current.indexOf(overKey));
      setSections((s) => ({ ...s, [from]: list }));
    } else {
      list = (sections[to] ?? []).filter((k) => k !== key);
      const at = list.indexOf(overKey);
      list.splice(at < 0 ? list.length : at, 0, key);
      setSections((s) => ({ ...s, [from]: (s[from] ?? []).filter((k) => k !== key), [to]: list }));
    }
    const at = list.indexOf(key);
    const after_key = at > 0 ? (list[at - 1] ?? null) : null;
    const before_key = list[at + 1] ?? null;
    busy.current = true;
    const item = byKey.get(key);
    try {
      if (from !== to && item) {
        const target = to === BACKLOG ? null : (open.find((sp) => sprintSection(sp.id) === to)?.id ?? null);
        await saveItem(item, { sprint_id: target });
      }
      if (before_key || after_key) await work.rank(key, { before_key, after_key });
      if (from !== to) {
        toast.success(
          to === BACKLOG
            ? tr(`${key} moved back to the backlog.`, `${key} voltou para o backlog.`)
            : tr(`${key} added to ${nameOfSection(to)}.`, `${key} entrou em ${nameOfSection(to)}.`),
        );
      }
    } catch (error) {
      setSections(snapshot.current);
      toast.error(tr(`${key} returned to ${nameOfSection(from)}: ${refusalText(error)}`, `${key} voltou para ${nameOfSection(from)}: ${refusalText(error)}`));
    } finally {
      busy.current = false;
      invalidateWork();
    }
  };

  const itemsOf = (id: string) => (sections[id] ?? []).map((k) => byKey.get(k)).filter((i): i is WorkItem => Boolean(i));
  const toggle = (id: string) =>
    setCollapsed((c) => {
      const next = new Set(c);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const backlogItems = itemsOf(BACKLOG);
  const nextName = `Sprint ${data.sprints.length + 1}`;
  const countItems = (n: number) => (n === 1 ? tr("1 item", "1 item") : tr(`${n} items`, `${n} itens`));

  return (
    <div className="space-y-3 px-4 py-4 md:px-6">
      <DndContext
        sensors={sensors}
        collisionDetection={closestCorners}
        onDragStart={onDragStart}
        onDragOver={onDragOver}
        onDragEnd={(e) => void onDragEnd(e)}
        onDragCancel={() => {
          setDragging(null);
          setOverSection(null);
          setSections(snapshot.current);
        }}
        accessibility={{
          announcements: {
            onDragStart: ({ active: a }) => tr(`Picked up ${a.id}.`, `${a.id} pego.`),
            onDragOver: ({ active: a, over }) =>
              over
                ? tr(`${a.id} over ${nameOfSection(sectionOf(over.id))}.`, `${a.id} sobre ${nameOfSection(sectionOf(over.id))}.`)
                : tr(`${a.id} outside lists.`, `${a.id} fora das listas.`),
            onDragEnd: ({ active: a, over }) =>
              over
                ? tr(`${a.id} dropped in ${nameOfSection(sectionOf(over.id))}.`, `${a.id} solto em ${nameOfSection(sectionOf(over.id))}.`)
                : tr(`${a.id} dropped.`, `${a.id} solto.`),
            onDragCancel: ({ active: a }) => tr(`Move of ${a.id} cancelled.`, `Movimento de ${a.id} cancelado.`),
          },
          screenReaderInstructions: {
            draggable: tr(
              "To move between the backlog and sprints, press Space, use arrow keys, and press Space again to drop. Press Esc to cancel.",
              "Para mover entre o backlog e as sprints, pressione espaço, use as setas e pressione espaço de novo para soltar. Esc cancela.",
            ),
          },
        }}
      >
        {open.map((sprint) => {
          const id = sprintSection(sprint.id);
          const list = itemsOf(id);
          const doneItems = list.filter((i) => isClosed(index.status(i.status)));
          const isOpen = !collapsed.has(id);
          return (
            <section key={id} aria-label={sprint.name} className={cn("overflow-hidden rounded-card border bg-surface", sprint.state === "active" ? "border-primary/40" : "border-border-soft")}>
              <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-soft px-3 py-2">
                <button type="button" onClick={() => toggle(id)} aria-expanded={isOpen} className="inline-flex items-center gap-1 text-[13px] font-extrabold">
                  {isOpen ? <ChevronDown className="size-4" aria-hidden="true" /> : <ChevronRight className="size-4" aria-hidden="true" />}
                  {sprint.name}
                </button>
                {sprint.state === "active" ? <Badge tone="blue">{tr("active", "ativa")}</Badge> : <Badge tone="outline">{tr("planned", "planejada")}</Badge>}
                <span className="font-mono text-xs text-muted">{sprintDates(sprint)}</span>
                <span className="text-xs text-subtle">{countItems(list.length)}</span>
                <CapacityMeter points={sprintPoints(list)} capacity={sprint.capacity} done={sprint.state === "active" ? sprintPoints(doneItems) : undefined} />
                <span className="ml-auto flex items-center gap-1.5">
                  {sprint.state === "active" ? (
                    <Button size="sm" onClick={() => setDialog({ kind: "complete", sprint })}>
                      {tr("Complete sprint", "Concluir sprint")}
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="solid"
                      disabled={Boolean(active)}
                      title={active ? tr(`Complete ${active.name} first`, `Conclua ${active.name} antes`) : undefined}
                      onClick={() => setDialog({ kind: "start", sprint })}
                    >
                      {tr("Start sprint", "Iniciar sprint")}
                    </Button>
                  )}
                  <IconButton label={tr(`Edit ${sprint.name}`, `Editar ${sprint.name}`)} onClick={() => setDialog({ kind: "edit", sprint })}>
                    <Pencil className="size-3.5" aria-hidden="true" />
                  </IconButton>
                </span>
                {sprint.goal && (
                  <p className="w-full pl-5 text-[13px] text-muted">
                    {tr("Goal", "Meta")}: {sprint.goal}
                  </p>
                )}
              </header>
              {isOpen && (
                <Section
                  id={id}
                  keys={sections[id] ?? []}
                  byKey={byKey}
                  index={index}
                  highlight={overSection === id && origin.current !== id}
                  empty={tr("Drag items from the backlog to plan this sprint.", "Arraste itens do backlog para planejar esta sprint.")}
                />
              )}
            </section>
          );
        })}

        <section aria-label="Backlog" className="overflow-hidden rounded-card border border-border-soft bg-surface">
          <header className="flex flex-wrap items-center gap-3 border-b border-border-soft px-3 py-2">
            <h2 className="text-[13px] font-extrabold">Backlog</h2>
            <span className="text-xs text-subtle">{countItems(backlogItems.length)}</span>
            <CapacityMeter points={sprintPoints(backlogItems)} />
            {sprintsAvailable ? (
              <Button size="sm" className="ml-auto" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setDialog({ kind: "create" })}>
                {tr("Create sprint", "Criar sprint")}
              </Button>
            ) : (
              <span className="ml-auto text-xs text-subtle">{tr("Sprints are not available in this environment yet.", "Sprints ainda não disponíveis neste ambiente.")}</span>
            )}
          </header>
          <div className="border-b border-border-soft px-3 py-1.5">
            <QuickCreate teamId={teamId} index={index} />
          </div>
          <Section
            id={BACKLOG}
            keys={sections[BACKLOG] ?? []}
            byKey={byKey}
            index={index}
            highlight={overSection === BACKLOG && origin.current !== BACKLOG}
            empty={tr("Empty backlog: create the first item above.", "Backlog vazio: crie o primeiro item acima.")}
          />
        </section>
        <DragOverlay>{dragging && byKey.get(dragging) ? <RowView item={byKey.get(dragging) as WorkItem} index={index} overlay /> : null}</DragOverlay>
      </DndContext>

      {dialog?.kind === "create" && <SprintDialog teamId={teamId} suggestedName={nextName} onClose={() => setDialog(null)} />}
      {dialog?.kind === "edit" && dialog.sprint && <SprintDialog teamId={teamId} sprint={dialog.sprint} suggestedName={dialog.sprint.name} onClose={() => setDialog(null)} />}
      {dialog?.kind === "start" && dialog.sprint && <StartSprintDialog sprint={dialog.sprint} items={itemsOf(sprintSection(dialog.sprint.id))} onClose={() => setDialog(null)} />}
      {dialog?.kind === "complete" && dialog.sprint && (
        <CompleteSprintDialog
          sprint={dialog.sprint}
          items={itemsOf(sprintSection(dialog.sprint.id))}
          next={open.filter((s) => s.state === "planning")}
          index={index}
          onClose={() => setDialog(null)}
        />
      )}
    </div>
  );
}
