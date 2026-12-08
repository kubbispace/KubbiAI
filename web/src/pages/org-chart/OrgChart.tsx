// Canvas, pan/zoom, touch, and fit-to-screen adapted from Paperclip — ui/src/pages/OrgChart.tsx
// (commit fb66325). Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: organization/team/person/agent nodes with avatars, search that centers the node, keyboard
// shortcuts (arrows, +, -, 0, C), non-passive wheel listener, person peek instead of navigation,
// no tasks layer; transforms applied via CSSOM (CSP disallows <style>).
import { Command } from "cmdk";
import { Bot, GitFork, Search, Users } from "lucide-react";
import { type KeyboardEvent, type PointerEvent, type TouchEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { OrgAgent, OrgPerson, OrgTeam, OrgUnit } from "../../api/types";
import { OrgChartControls } from "../../components/OrgChartControls";
import { Avatar } from "../../components/Person";
import { Badge } from "../../components/ui/badge";
import { Kbd } from "../../components/ui/field";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { formatRelative } from "../../lib/format";
import { roleLabel } from "../../lib/labels";
import { indexOrg, isInvited, peopleOf, teamSlug, unitLabel } from "./data";
import { flattenLayout, GEOMETRY, type LayoutNode, layoutOrganization, routeTreeEdges } from "./layout";
import { PersonPeek } from "./PersonPeek";

const MIN_ZOOM = 0.1;
const MAX_ZOOM = 2;
const FIT_PADDING = 40;
const TOUCH_MOVE_THRESHOLD = 6;
const KEY_PAN = 80;

interface Point {
  x: number;
  y: number;
}

const clampZoom = (value: number) => Math.min(Math.max(value, MIN_ZOOM), MAX_ZOOM);

function fitChart(width: number, height: number, bounds: { width: number; height: number; maxFitZoom: number }): { zoom: number; pan: Point } | null {
  if (width <= FIT_PADDING || height <= FIT_PADDING || bounds.width <= 0 || bounds.height <= 0) return null;
  const zoom = clampZoom(Math.min((width - FIT_PADDING) / bounds.width, (height - FIT_PADDING) / bounds.height, bounds.maxFitZoom));
  return { zoom, pan: { x: (width - bounds.width * zoom) / 2, y: (height - bounds.height * zoom) / 2 } };
}

/* ---------- Node cards ---------- */

function AgentStatus({ agent }: { agent: OrgAgent }) {
  const { tr } = useI18n();
  if (agent.running) return <span className="font-bold text-green-fg">{tr("running now", "rodando agora")}</span>;
  if (!agent.enabled) return <span>{tr("paused", "pausado")}</span>;
  const last = agent.last_run?.started_at ?? agent.last_run_at;
  return <span>{last ? tr(`last run ${formatRelative(last)}`, `último run ${formatRelative(last)}`) : tr("never ran", "nunca rodou")}</span>;
}

interface NodeViewProps {
  node: LayoutNode;
  unit?: OrgUnit;
  team?: OrgTeam;
  person?: OrgPerson;
  agent?: OrgAgent;
  selected: boolean;
  onOpen: () => void;
  onFocusNode: (node: LayoutNode) => void;
}

function NodeCard({ node, unit, team, person, agent, selected, onOpen, onFocusNode }: NodeViewProps) {
  const { tr } = useI18n();
  const invited = person ? isInvited(person) : false;
  const base = cn(
    "absolute flex rounded-xl border bg-surface text-left shadow-card outline-none transition-[border-color,box-shadow] select-none focus-visible:ring-2 focus-visible:ring-primary",
    selected ? "border-primary ring-2 ring-primary/50" : "border-border-soft hover:border-primary/60",
  );
  const common = {
    "data-org-card": node.id,
    onClick: onOpen,
    onFocus: () => onFocusNode(node),
    style: { left: node.x, top: node.y, width: node.width, height: node.height },
  };
  if (node.kind === "org" && unit) {
    const people = unit.teams.reduce((sum, t) => sum + (t.member_count ?? peopleOf(t).length), 0);
    const github = unit.type !== "manual" && Boolean(unit.org);
    const label = unitLabel(unit);
    return (
      <button
        type="button"
        {...common}
        aria-label={tr(
          `${github ? "GitHub organization" : "Group"} ${label}: ${unit.teams.length} ${unit.teams.length === 1 ? "team" : "teams"}`,
          `${github ? "Organização do GitHub" : "Grupo"} ${label}: ${unit.teams.length} ${unit.teams.length === 1 ? "time" : "times"}`,
        )}
        className={cn(base, "items-center gap-3 px-4", github ? "border-primary/40 bg-primary-soft" : "bg-surface-2")}
      >
        <Avatar name={label} subject={unit.org ?? "manual"} src={unit.avatar_url} size={40} decorative />
        <span className="min-w-0">
          <span className="flex items-center gap-1.5 text-base font-black text-fg">
            {github && <GitFork className="size-4 text-primary-fg" aria-hidden="true" />}
            <span className="truncate">{label}</span>
          </span>
          <span className="block truncate font-mono text-xs text-muted">
            {github ? `${unit.org} · ` : tr("no GitHub · ", "sem GitHub · ")}
            {unit.teams.length} {unit.teams.length === 1 ? tr("team", "time") : tr("teams", "times")} · {people} {people === 1 ? tr("person", "pessoa") : tr("people", "pessoas")}
            {unit.status && unit.status !== "active" ? ` · ${unit.status}` : ""}
          </span>
        </span>
      </button>
    );
  }
  if (node.kind === "team" && team) {
    const people = team.member_count ?? peopleOf(team).length;
    const slug = teamSlug(team);
    const hidden = team.details_visible === false;
    return (
      <button type="button" {...common} aria-label={tr(`Team ${team.name}`, `Time ${team.name}`)} className={cn(base, "items-center gap-3 px-4")}>
        <span className="grid size-10 shrink-0 place-items-center rounded-lg bg-gray-soft text-muted" aria-hidden="true">
          <Users className="size-5" />
        </span>
        <span className="min-w-0">
          <span className="block truncate text-sm font-extrabold">{team.name}</span>
          <span className="block truncate font-mono text-xs text-subtle">
            {slug ? `@${slug}` : team.source === "manual" ? "manual" : tr("team", "time")} · {people} {people === 1 ? tr("person", "pessoa") : tr("people", "pessoas")}
            {team.agents?.length ? ` · ${team.agents.length} ${team.agents.length === 1 ? tr("agent", "agente") : tr("agents", "agentes")}` : ""}
            {hidden ? tr(" · members only", " · só membros veem") : ""}
          </span>
        </span>
      </button>
    );
  }
  if (node.kind === "agent" && agent) {
    return (
      <button type="button" {...common} aria-label={tr(`Agent ${agent.name}${agent.running ? ", running now" : ""}`, `Agente ${agent.name}${agent.running ? ", rodando agora" : ""}`)} className={cn(base, "items-center gap-2.5 border-dashed px-3")}>
        <Avatar name={agent.name} agent size={40} status={agent.running ? "green" : agent.enabled ? "blue" : "gray"} live={agent.running} decorative />
        <span className="min-w-0 text-xs text-muted">
          <span className="block truncate text-[13px] font-bold text-fg">{agent.name}</span>
          <span className="block truncate">
            {agent.stage === "refinamento" ? tr("Refinement · ", "Refinamento · ") : agent.stage === "execucao" ? tr("Execution · ", "Execução · ") : ""}
            <AgentStatus agent={agent} />
          </span>
        </span>
      </button>
    );
  }
  if (person) {
    const login = person.github_login ?? person.login;
    if (node.kind === "leader") {
      return (
        <button type="button" {...common} aria-label={`${person.display_name}, ${roleLabel(person.role)}${invited ? tr(", invited", ", convidado") : ""}`} className={cn(base, "flex-col items-center justify-center gap-1.5 px-3 text-center")}>
          <Avatar name={person.display_name} subject={person.subject} src={person.avatar_url} size={64} invited={invited} decorative />
          <span className="w-full truncate text-sm font-extrabold">{person.display_name}</span>
          <span className="flex items-center gap-1">
            <Badge tone="yellow">{roleLabel(person.role)}</Badge>
            {invited && <Badge tone="outline">{tr("invited", "convidado")}</Badge>}
          </span>
          {login && <span className="w-full truncate font-mono text-xs text-subtle">@{login}</span>}
        </button>
      );
    }
    return (
      <button type="button" {...common} aria-label={`${person.display_name}, ${roleLabel(person.role)}${invited ? tr(", invited", ", convidado") : ""}`} className={cn(base, "items-center gap-2.5 px-3")}>
        <Avatar name={person.display_name} subject={person.subject} src={person.avatar_url} size={40} invited={invited} decorative />
        <span className="min-w-0">
          <span className={cn("block truncate text-[13px] font-bold", invited && "text-muted")}>{person.display_name}</span>
          <span className="flex items-center gap-1 text-xs text-muted">
            {roleLabel(person.role)}
            {invited && <Badge tone="outline">{tr("invited", "convidado")}</Badge>}
          </span>
        </span>
      </button>
    );
  }
  return null;
}

/* ---------- Chart ---------- */

export function OrgChart({ units, className, toolbar }: { units: OrgUnit[]; className?: string; toolbar?: (controls: React.ReactNode) => React.ReactNode }) {
  const { locale, tr } = useI18n();
  const navigate = useNavigate();
  const { roleIn } = useSession();
  const index = useMemo(() => indexOrg(units), [units]);
  const containerRef = useRef<HTMLDivElement>(null);
  const [viewport, setViewport] = useState({ width: 1000, height: 700 });
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 });
  const [zoom, setZoom] = useState(1);
  const [dragging, setDragging] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [peek, setPeek] = useState<string | null>(null);
  const dragStart = useRef({ x: 0, y: 0, panX: 0, panY: 0, moved: false });
  const touch = useRef<{ mode: "pan" | "pinch" | null; start: Point; startPan: Point; startZoom: number; startDistance: number; startCenter: Point; moved: boolean }>({
    mode: null,
    start: { x: 0, y: 0 },
    startPan: { x: 0, y: 0 },
    startZoom: 1,
    startDistance: 0,
    startCenter: { x: 0, y: 0 },
    moved: false,
  });
  const suppressClick = useRef(false);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const measure = () =>
      setViewport((previous) => {
        const width = container.clientWidth;
        const height = container.clientHeight;
        return width === previous.width && height === previous.height ? previous : { width, height };
      });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  const arrangement = useMemo(() => layoutOrganization(index.tree, viewport), [index.tree, viewport]);
  const nodes = useMemo(() => flattenLayout(arrangement.roots), [arrangement]);
  const edges = useMemo(() => routeTreeEdges(arrangement.roots, GEOMETRY.gap), [arrangement]);
  const bounds = useMemo(() => ({ width: arrangement.width, height: arrangement.height, maxFitZoom: arrangement.maxFitZoom }), [arrangement]);

  const fitToScreen = useCallback(() => {
    const fitted = fitChart(viewport.width, viewport.height, bounds);
    if (!fitted) return;
    setZoom(fitted.zoom);
    setPan(fitted.pan);
  }, [viewport, bounds]);

  // First view: the whole chart when it fits legibly; otherwise 100 % on my team (text never ~8 px).
  // "Fit to screen" stays on the button and the 0 key.
  const fitted = useRef("");
  useEffect(() => {
    const signature = `${bounds.width}x${bounds.height}@${viewport.width}x${viewport.height}`;
    if (!nodes.length || fitted.current === signature) return;
    fitted.current = signature;
    const whole = fitChart(viewport.width, viewport.height, bounds);
    if (whole && whole.zoom >= 0.9) {
      setZoom(whole.zoom);
      setPan(whole.pan);
      return;
    }
    const mine = nodes.find((node) => node.kind === "team" && roleIn(index.teams.get(node.id)?.id) !== null) ?? nodes.find((node) => node.kind === "team") ?? nodes[0];
    if (!mine) return;
    setZoom(1);
    setPan({ x: viewport.width / 2 - (mine.x + mine.width / 2), y: Math.min(32, viewport.height / 3 - mine.y) });
  }, [nodes, bounds, viewport, index, roleIn]);

  const zoomToward = useCallback(
    (next: number, point: Point) => {
      const clamped = clampZoom(next);
      const scale = clamped / zoom;
      setPan({ x: point.x - scale * (point.x - pan.x), y: point.y - scale * (point.y - pan.y) });
      setZoom(clamped);
    },
    [zoom, pan],
  );

  /** Puts a node in the middle of the viewport (search, keyboard focus). */
  const centerOn = useCallback(
    (node: LayoutNode, minZoom = zoom) => {
      const z = clampZoom(Math.max(zoom, minZoom));
      setZoom(z);
      setPan({ x: viewport.width / 2 - (node.x + node.width / 2) * z, y: viewport.height / 2 - (node.y + node.height / 2) * z });
    },
    [zoom, viewport],
  );

  const center = useCallback(() => {
    const target = nodes.find((node) => node.id === selected) ?? nodes[0];
    if (target) centerOn(target);
  }, [nodes, selected, centerOn]);

  // React's wheel listener is passive; zooming needs preventDefault, so attach a native one.
  const wheelState = useRef({ zoom, pan });
  wheelState.current = { zoom, pan };
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = container.getBoundingClientRect();
      const point = { x: event.clientX - rect.left, y: event.clientY - rect.top };
      const { zoom: z, pan: p } = wheelState.current;
      const next = clampZoom(z * (event.deltaY < 0 ? 1.1 : 0.9));
      const scale = next / z;
      setPan({ x: point.x - scale * (point.x - p.x), y: point.y - scale * (point.y - p.y) });
      setZoom(next);
    };
    container.addEventListener("wheel", onWheel, { passive: false });
    return () => container.removeEventListener("wheel", onWheel);
  }, []);

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || event.pointerType === "touch") return;
    dragStart.current = { x: event.clientX, y: event.clientY, panX: pan.x, panY: pan.y, moved: false };
    setDragging(true);
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    const dx = event.clientX - dragStart.current.x;
    const dy = event.clientY - dragStart.current.y;
    if (Math.hypot(dx, dy) > 3) dragStart.current.moved = true;
    setPan({ x: dragStart.current.panX + dx, y: dragStart.current.panY + dy });
  };
  const onPointerUp = () => {
    if (dragStart.current.moved) {
      // A drag that ends on a card is not a click on it.
      suppressClick.current = true;
      window.setTimeout(() => {
        suppressClick.current = false;
      }, 0);
    }
    setDragging(false);
  };

  const onTouchStart = (event: TouchEvent<HTMLDivElement>) => {
    const [a, b] = [event.touches[0], event.touches[1]];
    const rect = containerRef.current?.getBoundingClientRect();
    if (a && b && rect) {
      touch.current = {
        mode: "pinch",
        start: { x: 0, y: 0 },
        startPan: pan,
        startZoom: zoom,
        startDistance: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY),
        startCenter: { x: (a.clientX + b.clientX) / 2 - rect.left, y: (a.clientY + b.clientY) / 2 - rect.top },
        moved: false,
      };
    } else if (a) {
      touch.current = { mode: "pan", start: { x: a.clientX, y: a.clientY }, startPan: pan, startZoom: zoom, startDistance: 0, startCenter: { x: 0, y: 0 }, moved: false };
    }
  };
  const onTouchMove = (event: TouchEvent<HTMLDivElement>) => {
    const gesture = touch.current;
    const [a, b] = [event.touches[0], event.touches[1]];
    const rect = containerRef.current?.getBoundingClientRect();
    if (gesture.mode === "pinch" && a && b && rect && gesture.startDistance) {
      const distance = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
      const centerPoint = { x: (a.clientX + b.clientX) / 2 - rect.left, y: (a.clientY + b.clientY) / 2 - rect.top };
      const next = clampZoom(gesture.startZoom * (distance / gesture.startDistance));
      const scale = next / gesture.startZoom;
      gesture.moved = true;
      setZoom(next);
      setPan({ x: centerPoint.x - scale * (gesture.startCenter.x - gesture.startPan.x), y: centerPoint.y - scale * (gesture.startCenter.y - gesture.startPan.y) });
    } else if (gesture.mode === "pan" && a) {
      const dx = a.clientX - gesture.start.x;
      const dy = a.clientY - gesture.start.y;
      gesture.moved = gesture.moved || Math.hypot(dx, dy) > TOUCH_MOVE_THRESHOLD;
      setPan({ x: gesture.startPan.x + dx, y: gesture.startPan.y + dy });
    }
  };
  const onTouchEnd = () => {
    if (touch.current.moved) {
      suppressClick.current = true;
      window.setTimeout(() => {
        suppressClick.current = false;
      }, 400);
    }
    touch.current.mode = null;
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const middle = { x: viewport.width / 2, y: viewport.height / 2 };
    const moves: Record<string, Point> = { ArrowLeft: { x: KEY_PAN, y: 0 }, ArrowRight: { x: -KEY_PAN, y: 0 }, ArrowUp: { x: 0, y: KEY_PAN }, ArrowDown: { x: 0, y: -KEY_PAN } };
    const move = moves[event.key];
    if (move) {
      setPan((p) => ({ x: p.x + move.x, y: p.y + move.y }));
    } else if (event.key === "+" || event.key === "=") {
      zoomToward(zoom * 1.2, middle);
    } else if (event.key === "-" || event.key === "_") {
      zoomToward(zoom * 0.8, middle);
    } else if (event.key === "0") {
      fitToScreen();
    } else if (event.key === "c" || event.key === "C") {
      center();
    } else {
      return;
    }
    event.preventDefault();
  };

  /** Keyboard focus on a card that is off screen brings it into view. */
  const onFocusNode = useCallback(
    (node: LayoutNode) => {
      const left = pan.x + node.x * zoom;
      const top = pan.y + node.y * zoom;
      const outside = left < 0 || top < 0 || left + node.width * zoom > viewport.width || top + node.height * zoom > viewport.height;
      if (outside) centerOn(node);
    },
    [pan, zoom, viewport, centerOn],
  );

  const openNode = (node: LayoutNode) => {
    if (suppressClick.current) return;
    setSelected(node.id);
    if (index.people.has(node.id)) setPeek(node.id);
    else if (node.kind === "agent") {
      const agent = index.agents.get(node.id)?.agent;
      if (agent) navigate(`/agentes?agente=${agent.id}`);
    } else if (node.kind === "team") {
      const team = index.teams.get(node.id);
      if (team) navigate(`/trabalho/${encodeURIComponent(String(team.id))}/quadro`);
    }
  };

  const searchItems = useMemo(
    () =>
      [...index.people.entries()].map(([id, { person, team }]) => ({ id, person, team })).sort((a, b) => a.person.display_name.localeCompare(b.person.display_name, locale)),
    [index, locale],
  );
  const [searchOpen, setSearchOpen] = useState(false);
  const findPerson = (id: string) => {
    setSearchOpen(false);
    const node = nodes.find((n) => n.id === id);
    if (!node) return;
    setSelected(id);
    centerOn(node, 0.9);
    window.setTimeout(() => (document.querySelector(`[data-org-card="${CSS.escape(id)}"]`) as HTMLElement | null)?.focus({ preventScroll: true }), 50);
  };

  const controls = (
    <OrgChartControls zoom={zoom} zoomIn={() => zoomToward(zoom * 1.2, { x: viewport.width / 2, y: viewport.height / 2 })} zoomOut={() => zoomToward(zoom * 0.8, { x: viewport.width / 2, y: viewport.height / 2 })} fit={fitToScreen} center={center}>
      <Popover open={searchOpen} onOpenChange={setSearchOpen}>
        <PopoverTrigger data-page-search-target="true" className="inline-flex h-8 items-center gap-2 rounded-md border border-border bg-surface px-2.5 text-[13px] text-muted hover:bg-hover">
          <Search className="size-3.5" aria-hidden="true" /> {tr("Find person", "Buscar pessoa")}
          <Kbd>/</Kbd>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-80 p-0">
          <Command label={tr("Find person in org chart", "Buscar pessoa no organograma")} loop>
            <Command.Input autoFocus placeholder={tr("Name, login, or team…", "Nome, login ou time…")} className="h-9 w-full border-b border-border-soft bg-transparent px-3 text-[13px] outline-none" />
            <Command.List className="max-h-80 overflow-y-auto p-1">
              <Command.Empty className="px-3 py-4 text-center text-[13px] text-muted">{tr("No one with that name.", "Ninguém com esse nome.")}</Command.Empty>
              {searchItems.map(({ id, person, team }) => (
                <Command.Item key={id} value={`${person.display_name} ${person.github_login ?? person.login ?? ""} ${team.name} ${id}`} onSelect={() => findPerson(id)} className="flex h-10 items-center gap-2.5 rounded-md px-2 text-[13px]">
                  <Avatar name={person.display_name} subject={person.subject} src={person.avatar_url} invited={person.status === "convidado"} size={24} decorative />
                  <span className="min-w-0 flex-1 truncate">{person.display_name}</span>
                  <span className="truncate text-xs text-subtle">
                    {roleLabel(person.role)} · {team.name}
                  </span>
                </Command.Item>
              ))}
            </Command.List>
          </Command>
        </PopoverContent>
      </Popover>
    </OrgChartControls>
  );

  const peekEntry = peek ? index.people.get(peek) : undefined;

  return (
    <div className={cn("flex min-h-0 flex-1 flex-col", className)}>
      {toolbar ? toolbar(controls) : <div className="flex justify-end border-b border-border-soft bg-surface px-4 py-2">{controls}</div>}
      {/* Arrow keys, +/- and 0 act while any card has focus (Tab walks the cards). */}
      <div
        ref={containerRef}
        role="application"
        aria-roledescription={tr("org chart", "organograma")}
        aria-label={tr(
          "Org chart. Tab moves between cards; with a card focused, arrow keys pan, + and - zoom, 0 fits to screen, and C centers.",
          "Organograma. Tab percorre os cartões; com um cartão em foco, setas movem, + e - mudam o zoom, 0 ajusta à tela e C centraliza.",
        )}
        onKeyDown={onKeyDown}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={onPointerUp}
        onTouchStart={onTouchStart}
        onTouchMove={onTouchMove}
        onTouchEnd={onTouchEnd}
        onTouchCancel={onTouchEnd}
        className={cn(
          "relative min-h-[420px] flex-1 touch-none overflow-hidden overscroll-contain bg-bg bg-[radial-gradient(var(--border-soft)_1px,transparent_1px)] bg-[length:22px_22px] outline-none",
          dragging ? "cursor-grabbing" : "cursor-grab",
        )}
      >
        <svg className="pointer-events-none absolute inset-0 size-full" aria-hidden="true">
          <g transform={`translate(${pan.x}, ${pan.y}) scale(${zoom})`}>
            {edges.map((edge) => (
              <path key={edge.key} d={edge.path} fill="none" className={cn("stroke-border", edge.dashed && "[stroke-dasharray:4_4]")} strokeWidth={1.5} strokeLinejoin="round" />
            ))}
          </g>
        </svg>
        {/* Transform through the CSSOM (React style prop), which the CSP allows. */}
        <div className="absolute inset-0 origin-top-left" style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}>
          {nodes.map((node) => (
            <NodeCard
              key={node.id}
              node={node}
              unit={index.orgs.get(node.id)}
              team={index.teams.get(node.id)}
              person={index.people.get(node.id)?.person}
              agent={index.agents.get(node.id)?.agent}
              selected={selected === node.id}
              onOpen={() => openNode(node)}
              onFocusNode={onFocusNode}
            />
          ))}
        </div>
        <p className="pointer-events-none absolute bottom-3 left-4 flex items-center gap-3 rounded-md bg-surface/90 px-2.5 py-1 text-xs text-muted shadow-card">
          <span className="flex items-center gap-1">
            <Bot className="size-3" aria-hidden="true" /> {tr("team agent", "agente do time")}
          </span>
          <span>{tr("drag to pan · scroll wheel to zoom", "arraste para mover · roda do mouse para zoom")}</span>
        </p>
      </div>
      <PersonPeek entry={peekEntry} units={units} onClose={() => setPeek(null)} />
    </div>
  );
}
