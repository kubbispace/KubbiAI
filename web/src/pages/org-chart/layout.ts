// Adaptado de Paperclip — ui/src/pages/org-chart/layout.ts (commit fb66325).
// Copyright (c) 2025 Paperclip AI. Licença MIT: veja web/THIRD_PARTY_NOTICES.md.
// Alterações: nós por tipo (organização, time, líder, membro, agente) no lugar dos três níveis
// por relatório; cada time empilha líderes (tech lead/PO) acima de uma grade de membros e
// agentes em colunas fixas; mantidos pack, shift, resolvePositions e a escolha de colunas pelo
// encaixe na tela. As arestas usam roteamento de árvore próprio (tronco, barra e ramos curtos)
// no lugar das faixas separadas por filho.

export type OrgKind = "org" | "team" | "leader" | "member" | "agent";

/** Tree handed to the layout: one org root per GitHub org, teams below, people and agents inside. */
export interface SourceNode {
  id: string;
  kind: OrgKind;
  children: SourceNode[];
}

export interface LayoutNode {
  id: string;
  kind: OrgKind;
  x: number;
  y: number;
  width: number;
  height: number;
  children: LayoutNode[];
  offsetX?: number;
  offsetY?: number;
}

export interface ChartGeometry {
  size: Record<OrgKind, { width: number; height: number }>;
  gap: number;
  levelGap: number;
  rowGap: number;
  padding: number;
  sparsePadding: number;
  fitZoomMax: number;
  sparseFitZoomMax: number;
}

export const GEOMETRY: ChartGeometry = {
  size: {
    org: { width: 300, height: 84 },
    team: { width: 264, height: 76 },
    leader: { width: 200, height: 156 },
    member: { width: 200, height: 60 },
    agent: { width: 200, height: 60 },
  },
  gap: 40,
  levelGap: 64,
  rowGap: 28,
  padding: 72,
  sparsePadding: 120,
  fitZoomMax: 1,
  sparseFitZoomMax: 1.15,
};

interface Block {
  roots: LayoutNode[];
  width: number;
  height: number;
}

function shift(node: LayoutNode, x: number, y: number) {
  node.offsetX = (node.offsetX ?? 0) + x;
  node.offsetY = (node.offsetY ?? 0) + y;
}

function resolvePositions(node: LayoutNode, x = 0, y = 0) {
  x += node.offsetX ?? 0;
  y += node.offsetY ?? 0;
  node.x += x;
  node.y += y;
  for (const child of node.children) resolvePositions(child, x, y);
  delete node.offsetX;
  delete node.offsetY;
}

function pack(blocks: Block[], columns: number, gap: number): Block {
  const rows: Block[][] = [];
  for (let i = 0; i < blocks.length; i += columns) rows.push(blocks.slice(i, i + columns));
  const width = Math.max(0, ...rows.map((row) => row.reduce((sum, b) => sum + b.width, 0) + (row.length - 1) * gap));
  let y = 0;
  const roots: LayoutNode[] = [];
  for (const row of rows) {
    // Keep partial rows aligned so connector lanes stay between columns.
    let x = 0;
    for (const block of row) {
      for (const node of block.roots) {
        shift(node, x, y);
        roots.push(node);
      }
      x += block.width + gap;
    }
    y += Math.max(...row.map((b) => b.height)) + gap;
  }
  return { roots, width, height: Math.max(0, y - gap) };
}

const leaf = (source: SourceNode, x: number, y: number, g: ChartGeometry): LayoutNode => ({
  id: source.id,
  kind: source.kind,
  x,
  y,
  width: g.size[source.kind].width,
  height: g.size[source.kind].height,
  children: [],
});

/** Team: header card, leaders row(s), then a grid of members and agents on the same columns. */
function buildTeam(team: SourceNode, g: ChartGeometry): Block {
  const leaders = team.children.filter((child) => child.kind === "leader");
  const others = team.children.filter((child) => child.kind !== "leader");
  const colWidth = g.size.member.width;
  // Two columns keep a team narrow enough for all teams to sit side by side under the org.
  const columns = Math.max(1, Math.min(2, Math.max(leaders.length, Math.ceil(others.length / 4))));
  const gridWidth = columns * colWidth + (columns - 1) * g.gap;
  const blockWidth = Math.max(g.size.team.width, gridWidth);
  const left = (blockWidth - gridWidth) / 2;
  const children: LayoutNode[] = [];
  let y = g.size.team.height + g.levelGap;
  const place = (items: SourceNode[], height: number) => {
    const rows = Math.ceil(items.length / columns);
    items.forEach((item, i) => {
      // Fixed columns keep the gap between them free for the team's trunk.
      const row = Math.floor(i / columns);
      children.push(leaf(item, left + (i % columns) * (colWidth + g.gap), y + row * (height + g.rowGap), g));
    });
    y += rows * (height + g.rowGap);
  };
  place(leaders, g.size.leader.height);
  if (leaders.length && others.length) y += g.rowGap;
  place(others, g.size.member.height);
  const root: LayoutNode = { ...leaf(team, (blockWidth - g.size.team.width) / 2, 0, g), children };
  return { roots: [root], width: blockWidth, height: children.length ? y - g.rowGap : g.size.team.height };
}

function buildOrg(org: SourceNode, columns: number, g: ChartGeometry): Block {
  const teams = pack(org.children.map((team) => buildTeam(team, g)), columns, g.gap);
  const width = Math.max(g.size.org.width, teams.width);
  for (const root of teams.roots) shift(root, (width - teams.width) / 2, g.size.org.height + g.levelGap);
  const root: LayoutNode = { ...leaf(org, (width - g.size.org.width) / 2, 0, g), children: teams.roots };
  return { roots: [root], width, height: g.size.org.height + (teams.roots.length ? g.levelGap + teams.height : 0) };
}

/** Pick the team column count that best fills the viewport, like Paperclip's arrangement search. */
export function layoutOrganization(
  orgs: SourceNode[],
  viewport: { width: number; height: number },
  g: ChartGeometry = GEOMETRY,
): Block & { maxFitZoom: number } {
  let count = 0;
  const visit = (node: SourceNode) => {
    count++;
    node.children.forEach(visit);
  };
  orgs.forEach(visit);
  // Small organizations should feel centred and roomy, not like oversized posters.
  const density = Math.min(1, Math.max(0, (count - 6) / 14));
  const padding = g.sparsePadding + (g.padding - g.sparsePadding) * density;
  const maxFitZoom = g.sparseFitZoomMax + (g.fitZoomMax - g.sparseFitZoomMax) * density;
  if (!orgs.length) return { roots: [], width: 0, height: 0, maxFitZoom };
  const availableWidth = Math.max(1, viewport.width - g.padding);
  const availableHeight = Math.max(1, viewport.height - g.padding);
  const fitScale = (block: Block) => Math.min(availableWidth / block.width, availableHeight / block.height, maxFitZoom);
  const arrange = (columns: number): Block => {
    const candidate = pack(
      orgs.map((org) => buildOrg(org, columns, g)),
      orgs.length,
      g.levelGap * 2,
    );
    return { ...candidate, width: candidate.width + padding * 2, height: candidate.height + padding * 2 };
  };
  const maxTeams = Math.max(1, ...orgs.map((org) => org.children.length));
  // On wide screens up to four teams read best on one row (no edge crosses another team);
  // narrow screens and bigger organizations search the column count that fits best.
  const first = maxTeams <= 4 && viewport.width >= 900 ? maxTeams : 1;
  let best = arrange(first);
  let bestScore = Number.NEGATIVE_INFINITY;
  for (let columns = first; columns <= Math.min(6, maxTeams); columns++) {
    const candidate = columns === first ? best : arrange(columns);
    const scale = fitScale(candidate);
    const coverage = (candidate.width * candidate.height * scale * scale) / Math.max(1, viewport.width * viewport.height);
    const score = scale * (0.8 + coverage * 0.2);
    if (score > bestScore) {
      best = candidate;
      bestScore = score;
    }
  }
  for (const root of best.roots) {
    shift(root, padding, padding);
    resolvePositions(root);
  }
  return { ...best, maxFitZoom };
}

export interface TreeEdge {
  key: string;
  path: string;
  /** Agent branches are drawn dashed. */
  dashed?: boolean;
}

function subtree(node: LayoutNode): LayoutNode[] {
  return [node, ...node.children.flatMap(subtree)];
}

/**
 * Classic org-chart routing: a vertical trunk from the parent, one horizontal bar per row of
 * children and a short drop into the top of each child. Rows below the first hang from the same
 * trunk; when the parent's centre line would cross a card, the trunk runs in the gutter to the
 * left of the children instead, so no line crosses a card or another branch.
 */
export function routeTreeEdges(roots: LayoutNode[], gap: number): TreeEdge[] {
  const edges: TreeEdge[] = [];
  const visit = (parent: LayoutNode) => {
    if (!parent.children.length) return;
    const rows = new Map<number, LayoutNode[]>();
    for (const child of parent.children) rows.set(child.y, [...(rows.get(child.y) ?? []), child]);
    const ordered = [...rows.entries()].sort((a, b) => a[0] - b[0]).map(([, row]) => row.sort((a, b) => a.x - b.x));
    const px = parent.x + parent.width / 2;
    const bottom = parent.y + parent.height;
    // Each bar sits halfway in the free band above its row.
    const bars: number[] = [];
    let previousBottom = bottom;
    for (const row of ordered) {
      const top = Math.min(...row.map((child) => child.y));
      bars.push(previousBottom + (top - previousBottom) / 2);
      previousBottom = Math.max(...row.flatMap(subtree).map((node) => node.y + node.height));
    }
    const lastBar = bars[bars.length - 1] ?? bottom;
    // Cards the trunk would pass by on its way down to the last bar.
    const above = ordered.slice(0, -1).flat().flatMap(subtree);
    const crosses = (x: number) => above.some((node) => node.x - 4 < x && x < node.x + node.width + 4 && node.y < lastBar);
    const left = Math.min(...parent.children.flatMap(subtree).map((node) => node.x));
    const trunkX = ordered.length === 1 || !crosses(px) ? px : left - gap / 2;
    const firstBar = bars[0] ?? bottom;
    let trunk = `M ${px} ${bottom} V ${firstBar}`;
    if (ordered.length > 1) trunk += trunkX === px ? ` V ${lastBar}` : ` H ${trunkX} V ${lastBar}`;
    edges.push({ key: `${parent.id}:trunk`, path: trunk });
    ordered.forEach((row, index) => {
      const bar = bars[index] ?? firstBar;
      const centers = row.map((child) => child.x + child.width / 2);
      const from = Math.min(...centers, index === 0 ? px : trunkX, trunkX);
      const to = Math.max(...centers, index === 0 ? px : trunkX, trunkX);
      if (to > from) edges.push({ key: `${parent.id}:bar:${index}`, path: `M ${from} ${bar} H ${to}` });
      row.forEach((child, i) => {
        edges.push({ key: `${parent.id}>${child.id}`, path: `M ${centers[i]} ${bar} V ${child.y}`, dashed: child.kind === "agent" });
      });
    });
    parent.children.forEach(visit);
  };
  roots.forEach(visit);
  return edges;
}

export function flattenLayout(nodes: LayoutNode[]): LayoutNode[] {
  const result: LayoutNode[] = [];
  const walk = (node: LayoutNode) => {
    result.push(node);
    node.children.forEach(walk);
  };
  nodes.forEach(walk);
  return result;
}
