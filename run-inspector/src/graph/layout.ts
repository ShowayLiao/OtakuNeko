/**
 * Round-based ELK layout (V2-5).
 *
 * Geometry contract:
 *   - one vertical band per durable Round, ordered by the Round's factual index;
 *   - one top band per run (the run operation itself);
 *   - within a Round: context snapshots and the anchor model call share the vertical
 *     trunk column (context above model, so the data-flow arrow runs downward), tools
 *     flow horizontally to the right of the trunk with a fixed capacity per row and
 *     wrap onto further rows, waits/hooks/child runs follow the tool flow;
 *   - unattributed operations (no durable Round attribution) get their own bottom band,
 *     never merged into a Round by proximity.
 *
 * ELK only places the bands (and separates multiple runs' components); intra-band
 * geometry is deterministic arithmetic, so identical facts always produce identical
 * coordinates. Layout failures stay non-fatal: callers render the text alternative.
 */
import ELK from "elkjs/lib/elk.bundled.js";
import type { ElkNode } from "elkjs/lib/elk-api";
import type { GraphDensity } from "../types";
import type { RelationBasis, RelationCategory } from "../lib/relations";
import { relationKindLabel } from "../lib/format";
import type { GraphEdge, GraphModel, GraphNode, GraphRound } from "./graphProjection";
import { graphNodeId, runBounds } from "./graphProjection";

export interface LayoutNode {
  id: string;
  runId: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface LayoutEdge {
  id: string;
  source: string;
  target: string;
}

export interface LayoutRunBounds {
  runId: string;
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface LayoutResult {
  ok: boolean;
  reason: string | null;
  timedOut: boolean;
  nodes: LayoutNode[];
  edges: LayoutEdge[];
  width: number;
  height: number;
  groups: LayoutRunBounds[];
  durationMs: number;
  /** Fingerprint of the exact layout input, stable across runs with the same facts. */
  inputFingerprint: string;
}

export interface LayoutOptions {
  timeoutMs?: number;
  direction?: "DOWN" | "RIGHT";
  nodeWidth?: number;
  nodeHeight?: number;
  layerSpacing?: number;
  nodeSpacing?: number;
  /** Horizontal gap between runs in a global projection. */
  runGap?: number;
  /** Vertical gap between Round bands. */
  roundGap?: number;
  /** Maximum width of one Round's tool flow before it wraps. */
  wrapWidth?: number;
  /** Injectable engine for tests; defaults to the bundled ELK. */
  engine?: { layout(graph: ElkNode): Promise<ElkNode> };
}

const DEFAULT_TIMEOUT_MS = 4_000;

export function canonicalNodeOrder(nodes: readonly GraphNode[]): GraphNode[] {
  return nodes.slice().sort((left, right) => compareIds(left.id, right.id));
}

export function canonicalEdgeOrder(edges: readonly GraphEdge[]): GraphEdge[] {
  return edges.slice().sort((left, right) => compareIds(left.id, right.id));
}

function compareIds(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

/** Stable fingerprint of everything layout consumes (ids, kinds, labels, rounds, sizes). */
export function layoutInputFingerprint(
  model: GraphModel,
  options: LayoutOptions = {},
): string {
  const input = {
    nodes: canonicalNodeOrder(model.nodes).map((node) => ({
      id: node.id,
      kind: node.kind,
      label: node.label,
      roundId: node.roundId,
    })),
    edges: canonicalEdgeOrder(model.edges).map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      arrowSource: edge.arrowSource,
      arrowTarget: edge.arrowTarget,
    })),
    rounds: model.rounds.map((round) => ({
      roundId: round.roundId,
      index: round.index,
      collapsed: round.collapsed,
      nodeIds: round.nodeIds,
    })),
    size: {
      nodeWidth: options.nodeWidth ?? 208,
      nodeHeight: options.nodeHeight ?? 78,
      wrapWidth: options.wrapWidth ?? 900,
    },
  };
  return JSON.stringify(input);
}

/** Legacy operation-level ELK graph; the Round layout below consumes bands instead. */
export function buildElkGraph(model: GraphModel, options: LayoutOptions = {}): ElkNode {
  const nodeWidth = options.nodeWidth ?? 208;
  const nodeHeight = options.nodeHeight ?? 78;
  const direction = options.direction ?? "DOWN";
  const nodeIds = new Set(model.nodes.map((node) => node.id));
  const children = canonicalNodeOrder(model.nodes).map((node) => ({
    id: node.id,
    width: nodeWidth,
    height: nodeHeight,
    ports: [],
  }));
  const edges = canonicalEdgeOrder(model.edges)
    .filter((edge) => edge.kind !== "contains")
    .filter((edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target))
    .map((edge) => ({ id: edge.id, sources: [edge.source], targets: [edge.target] }));
  return {
    id: "__root__",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": direction,
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
      "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      "elk.spacing.nodeNode": String(options.nodeSpacing ?? 28),
      "elk.layered.spacing.nodeNodeBetweenLayers": String(options.layerSpacing ?? 56),
      "elk.separateConnectedComponents": "true",
      "elk.spacing.componentComponent": "64",
      "elk.randomSeed": "1",
    },
    children,
    edges,
  };
}

function finite(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

interface PlacedNode {
  node: GraphNode;
  relX: number;
  relY: number;
}

interface Band {
  id: string;
  runId: string;
  kind: "run" | "round" | "unattributed";
  width: number;
  height: number;
  placed: PlacedNode[];
}

interface Geometry {
  nodeWidth: number;
  nodeHeight: number;
  nodeSpacing: number;
  roundGap: number;
  wrapWidth: number;
}

function geometry(options: LayoutOptions): Geometry {
  return {
    nodeWidth: options.nodeWidth ?? 208,
    nodeHeight: options.nodeHeight ?? 78,
    nodeSpacing: options.nodeSpacing ?? 16,
    roundGap: options.roundGap ?? 28,
    wrapWidth: options.wrapWidth ?? 900,
  };
}

/** Capacity of one horizontal row before wrapping. */
export function rowCapacity(width: number, wrapWidth: number, gap: number): number {
  if (width <= 0) return 1;
  return Math.max(1, Math.floor((wrapWidth + gap) / (width + gap)));
}

function flow(
  nodes: readonly GraphNode[],
  startX: number,
  startY: number,
  capacity: number,
  dims: Geometry,
): { placed: PlacedNode[]; width: number; height: number } {
  const placed: PlacedNode[] = [];
  nodes.forEach((node, index) => {
    const column = index % capacity;
    const row = Math.floor(index / capacity);
    placed.push({
      node,
      relX: startX + column * (dims.nodeWidth + dims.nodeSpacing),
      relY: startY + row * (dims.nodeHeight + dims.nodeSpacing),
    });
  });
  const columns = Math.min(capacity, Math.max(1, nodes.length));
  const rows = Math.ceil(nodes.length / capacity);
  return {
    placed,
    width: nodes.length === 0 ? 0 : columns * dims.nodeWidth + (columns - 1) * dims.nodeSpacing,
    height: nodes.length === 0 ? 0 : rows * dims.nodeHeight + (rows - 1) * dims.nodeSpacing,
  };
}

function roundBand(
  round: GraphRound,
  model: GraphModel,
  dims: Geometry,
): Band {
  const nodesById = new Map<string, GraphNode>();
  for (const node of model.nodes) {
    if (node.runId === round.runId) nodesById.set(node.id, node);
  }
  const members: GraphNode[] = [];
  for (const nodeId of round.nodeIds) {
    const node = nodesById.get(nodeId);
    if (node) members.push(node);
  }
  const memberIds = new Set(members.map((node) => node.id));
  const pick = (ids: readonly string[]): GraphNode[] =>
    ids
      .map((id) => nodesById.get(id))
      .filter((node): node is GraphNode => node !== undefined && memberIds.has(node.id));

  const contexts = pick(round.contextNodeIds);
  const tools = pick(round.toolNodeIds);
  const waits = pick(round.waitNodeIds);
  let anchor: GraphNode | null = null;
  if (round.modelOperationId) {
    const directId = graphNodeId(round.runId, round.modelOperationId);
    anchor =
      nodesById.get(directId) ??
      members.find((node) => node.isRoundSummary && node.summaryOfRoundId === round.roundId) ??
      null;
  }
  if (!anchor) {
    anchor = members.find(
      (node) =>
        !contexts.some((item) => item.id === node.id) &&
        !tools.some((item) => item.id === node.id) &&
        !waits.some((item) => item.id === node.id),
    ) ?? null;
  }
  const extras = members.filter(
    (node) =>
      node.id !== anchor?.id &&
      !contexts.some((item) => item.id === node.id) &&
      !tools.some((item) => item.id === node.id) &&
      !waits.some((item) => item.id === node.id),
  );

  const placed: PlacedNode[] = [];
  const trunkX = 0;
  let cursorY = 0;
  for (const contextNode of contexts) {
    placed.push({ node: contextNode, relX: trunkX, relY: cursorY });
    cursorY += dims.nodeHeight + dims.nodeSpacing;
  }
  const anchorY = cursorY;
  if (anchor) {
    placed.push({ node: anchor, relX: trunkX, relY: anchorY });
  }
  const toolCapacity = rowCapacity(dims.nodeWidth, dims.wrapWidth, dims.nodeSpacing);
  const toolX = trunkX + dims.nodeWidth + dims.nodeSpacing;
  const toolFlow = flow(tools, toolX, anchorY, toolCapacity, dims);
  placed.push(...toolFlow.placed);
  let waitsY = anchorY + Math.max(toolFlow.height, dims.nodeHeight) + dims.nodeSpacing;
  if (waits.length === 0 && extras.length === 0) {
    waitsY = anchorY;
  }
  const waitFlow = flow(
    [...waits, ...extras],
    tools.length > 0 ? toolX : toolX,
    waits.length > 0 || extras.length > 0 ? waitsY : 0,
    toolCapacity,
    dims,
  );
  placed.push(...waitFlow.placed);

  let contentWidth = dims.nodeWidth;
  let contentHeight = dims.nodeHeight;
  for (const item of placed) {
    contentWidth = Math.max(contentWidth, item.relX + dims.nodeWidth);
    contentHeight = Math.max(contentHeight, item.relY + dims.nodeHeight);
  }
  return {
    id: `band:round:${round.roundId}`,
    runId: round.runId,
    kind: "round",
    width: contentWidth,
    height: contentHeight,
    placed,
  };
}

function runBand(runNodes: readonly GraphNode[], runId: string, dims: Geometry): Band {
  const placed: PlacedNode[] = runNodes.map((node, index) => ({
    node,
    relX: index * (dims.nodeWidth + dims.nodeSpacing),
    relY: 0,
  }));
  const width =
    runNodes.length === 0
      ? dims.nodeWidth
      : runNodes.length * dims.nodeWidth + (runNodes.length - 1) * dims.nodeSpacing;
  return {
    id: `band:run:${runId}`,
    runId,
    kind: "run",
    width,
    height: dims.nodeHeight,
    placed,
  };
}

function unattributedBand(nodes: readonly GraphNode[], runId: string, dims: Geometry): Band {
  const capacity = rowCapacity(dims.nodeWidth, dims.wrapWidth, dims.nodeSpacing);
  const { placed, width, height } = flow(nodes, 0, 0, capacity, dims);
  return {
    id: `band:unattributed:${runId}`,
    runId,
    kind: "unattributed",
    width: Math.max(dims.nodeWidth, width),
    height: Math.max(dims.nodeHeight, height),
    placed,
  };
}

function bandsForRun(model: GraphModel, runId: string, dims: Geometry): Band[] {
  const runNodes = model.nodes.filter((node) => node.runId === runId && node.kind === "run");
  const roundByNode = new Map<string, GraphRound>();
  for (const round of model.rounds) {
    if (round.runId !== runId) continue;
    for (const nodeId of round.nodeIds) roundByNode.set(nodeId, round);
  }
  const unattributed = model.nodes.filter(
    (node) => node.runId === runId && !roundByNode.has(node.id) && node.kind !== "run",
  );
  const bands: Band[] = [runBand(runNodes, runId, dims)];
  for (const round of model.rounds) {
    if (round.runId !== runId) continue;
    bands.push(roundBand(round, model, dims));
  }
  if (unattributed.length > 0) {
    bands.push(unattributedBand(unattributed, runId, dims));
  }
  return bands;
}

function bandGraph(bands: readonly Band[], dims: Geometry): ElkNode {
  const children: ElkNode[] = bands.map((band) => ({
    id: band.id,
    width: Math.max(1, band.width),
    height: Math.max(1, band.height),
    ports: [],
  }));
  const edges: NonNullable<ElkNode["edges"]> = [];
  for (let index = 0; index + 1 < bands.length; index += 1) {
    const source = bands[index]!;
    const target = bands[index + 1]!;
    if (source.runId !== target.runId) continue;
    edges.push({
      id: `band-chain:${source.id}->${target.id}`,
      sources: [source.id],
      targets: [target.id],
    });
  }
  return {
    id: "__root__",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "DOWN",
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
      "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      "elk.spacing.nodeNode": String(dims.nodeSpacing),
      "elk.layered.spacing.nodeNodeBetweenLayers": String(dims.roundGap),
      "elk.separateConnectedComponents": "true",
      "elk.spacing.componentComponent": String(Math.max(64, dims.nodeSpacing * 2)),
      "elk.padding": "[top=0,left=0,bottom=0,right=0]",
      "elk.randomSeed": "1",
    },
    children,
    edges,
  };
}

function applyRunSeparation(nodes: LayoutNode[], runIds: readonly string[], gap: number): void {
  if (runIds.length <= 1) return;
  let cursor = 0;
  for (const runId of runIds) {
    const bounds = runBounds(nodes, runId);
    if (!bounds) continue;
    const shiftX = cursor - bounds.left;
    for (const node of nodes) {
      if (node.runId === runId) node.x += shiftX;
    }
    cursor += bounds.right - bounds.left + gap;
  }
}

function normalizeOrigin(nodes: LayoutNode[]): void {
  if (nodes.length === 0) return;
  let minX = Infinity;
  let minY = Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.x);
    minY = Math.min(minY, node.y);
  }
  if (!Number.isFinite(minX) || !Number.isFinite(minY)) return;
  for (const node of nodes) {
    node.x -= minX;
    node.y -= minY;
  }
}

export async function layoutGraph(
  model: GraphModel,
  options: LayoutOptions = {},
): Promise<LayoutResult> {
  const startedAt = Date.now();
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const dims = geometry(options);
  const fingerprint = layoutInputFingerprint(model, options);
  const engine =
    options.engine ??
    (new ELK() as unknown as { layout(graph: ElkNode): Promise<ElkNode> });

  const bands: Band[] = [];
  for (const runId of model.runIds) {
    bands.push(...bandsForRun(model, runId, dims));
  }

  let timedOut = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const timeout = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => {
      timedOut = true;
      reject(new Error(`layout timed out after ${timeoutMs}ms`));
    }, timeoutMs);
  });

  try {
    const laidOut = await Promise.race([
      engine.layout(bandGraph(bands, dims)),
      timeout,
    ]);
    if (timer !== null) clearTimeout(timer);
    const bandPositions = new Map<string, { x: number; y: number }>();
    for (const child of laidOut.children ?? []) {
      bandPositions.set(child.id, { x: finite(child.x), y: finite(child.y) });
    }
    let fallbackY = 0;
    const nodes: LayoutNode[] = [];
    for (const band of bands) {
      const position = bandPositions.get(band.id) ?? { x: 0, y: fallbackY };
      fallbackY = position.y + band.height + dims.roundGap;
      for (const placed of band.placed) {
        nodes.push({
          id: placed.node.id,
          runId: placed.node.runId,
          x: position.x + placed.relX,
          y: position.y + placed.relY,
          width: dims.nodeWidth,
          height: dims.nodeHeight,
        });
      }
    }
    // Keep the projection's canonical node order (graph.test.ts pins it).
    const positionById = new Map(nodes.map((node) => [node.id, node]));
    const ordered: LayoutNode[] = [];
    for (const node of canonicalNodeOrder(model.nodes)) {
      const position = positionById.get(node.id);
      if (position) ordered.push(position);
    }
    for (const node of nodes) {
      if (!ordered.some((item) => item.id === node.id)) ordered.push(node);
    }
    applyRunSeparation(ordered, model.runIds, options.runGap ?? 120);
    normalizeOrigin(ordered);
    const nodeIds = new Set(ordered.map((node) => node.id));
    const edges: LayoutEdge[] = canonicalEdgeOrder(model.edges)
      .map((edge) => ({
        id: edge.id,
        source: edge.arrowSource,
        target: edge.arrowTarget,
      }))
      .filter((edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target));
    const width = ordered.reduce((max, node) => Math.max(max, node.x + node.width), 0);
    const height = ordered.reduce((max, node) => Math.max(max, node.y + node.height), 0);
    return {
      ok: true,
      reason: null,
      timedOut: false,
      nodes: ordered,
      edges,
      width,
      height,
      groups: model.runIds
        .map((runId) => {
          const bounds = runBounds(ordered, runId);
          return bounds ? { runId, ...bounds } : null;
        })
        .filter((group): group is LayoutRunBounds => group !== null),
      durationMs: Date.now() - startedAt,
      inputFingerprint: fingerprint,
    };
  } catch (error) {
    if (timer !== null) clearTimeout(timer);
    return {
      ok: false,
      reason: error instanceof Error ? error.message : "layout failed",
      timedOut,
      nodes: [],
      edges: [],
      width: 0,
      height: 0,
      groups: [],
      durationMs: Date.now() - startedAt,
      inputFingerprint: fingerprint,
    };
  }
}

/** Bounding box of one Round's laid-out nodes, for drawing the Round band. */
export function layoutRoundBounds(
  nodes: readonly LayoutNode[],
  round: Pick<GraphRound, "nodeIds">,
): { left: number; top: number; right: number; bottom: number } | null {
  const wanted = new Set(round.nodeIds);
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (const node of nodes) {
    if (!wanted.has(node.id)) continue;
    left = Math.min(left, node.x);
    top = Math.min(top, node.y);
    right = Math.max(right, node.x + node.width);
    bottom = Math.max(bottom, node.y + node.height);
  }
  if (!Number.isFinite(left)) return null;
  return { left, top, right, bottom };
}


/* ------------------------------------------------------------------------- *
 * V2-5 iteration: vertical Round container plan.
 *
 * The canvas is a stack of Round containers in durable Round order. Each
 * expanded Round draws its trunk vertically (Context snapshot -> Model
 * inference) and its tool cards horizontally with wrap. Only drawable
 * (evidenced) relations that cross a Round boundary become container-to-
 * container connectors; the run operation is never a canvas node.
 * ------------------------------------------------------------------------- */

export type GraphCardRole = "context" | "model" | "tool" | "wait";

export interface GraphCardPlan {
  id: string;
  nodeId: string;
  operationId: string;
  runId: string;
  roundId: string;
  role: GraphCardRole;
  kind: GraphNode["kind"];
  state: string;
  x: number;
  y: number;
  width: number;
  height: number;
  /** Small uppercase kind label, e.g. "CONTEXT" / "MODEL #02" / "TOOL · FAILED". */
  kindLabel: string;
  title: string;
  subtitle: string;
  errorCode: string | null;
  failed: boolean;
  active: boolean;
  evidenceIds: string[];
  text: string;
}

export interface GraphArrowPlan {
  id: string;
  fromCardId: string;
  toCardId: string;
  fromRole: GraphCardRole;
  toRole: GraphCardRole;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface GraphContainerPlan {
  id: string;
  roundId: string | null;
  runId: string;
  index: number | null;
  /** e.g. "ROUND 02" (unattributed container: "UNATTRIBUTED"). */
  label: string;
  statusText: string;
  statusTone: "ok" | "error" | "active";
  collapsed: boolean;
  defaultCollapsed: boolean;
  active: boolean;
  error: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
  cards: GraphCardPlan[];
  arrows: GraphArrowPlan[];
  /** Drawable relations whose both endpoints live inside this container. */
  relationIds: string[];
  evidenceIds: string[];
}

export interface GraphStackEdge {
  id: string;
  fromContainerId: string;
  toContainerId: string;
  relationIds: string[];
  /** First relation, used as the selection target for the connector. */
  relationId: string;
  interactionId: string | null;
  label: string;
  category: RelationCategory | null;
  basis: RelationBasis | null;
}

export interface GraphStackLayout {
  containers: GraphContainerPlan[];
  edges: GraphStackEdge[];
  width: number;
  height: number;
  cardCount: number;
  runSummary: string;
  fingerprint: string;
}

export interface GraphStackOptions {
  /** Per-Round manual collapse overrides (true = collapsed). */
  overrides?: Readonly<Record<string, boolean>>;
  density?: GraphDensity;
  gap?: number;
}

interface StackMetrics {
  padX: number;
  padBottom: number;
  headerHeight: number;
  bodyTop: number;
  cardGap: number;
  arrowGap: number;
  rowGap: number;
  contextWidth: number;
  modelWidth: number;
  toolWidth: number;
  waitWidth: number;
  cardHeight: number;
  relationBarHeight: number;
  toolCapacity: number;
}

/** Estimated horizontal space one relation chip needs, including its flex gap. */
const RELATION_CHIP_WIDTH = 66;

const STACK_METRICS: Readonly<Record<GraphDensity, StackMetrics>> = {
  compact: {
    padX: 14,
    padBottom: 12,
    headerHeight: 48,
    bodyTop: 60,
    cardGap: 8,
    arrowGap: 22,
    rowGap: 10,
    contextWidth: 320,
    modelWidth: 400,
    toolWidth: 200,
    waitWidth: 200,
    cardHeight: 54,
    relationBarHeight: 22,
    toolCapacity: 3,
  },
  standard: {
    padX: 16,
    padBottom: 14,
    headerHeight: 48,
    bodyTop: 60,
    cardGap: 10,
    arrowGap: 28,
    rowGap: 12,
    contextWidth: 400,
    modelWidth: 480,
    toolWidth: 240,
    waitWidth: 240,
    cardHeight: 74,
    relationBarHeight: 24,
    toolCapacity: 3,
  },
  detailed: {
    padX: 18,
    padBottom: 16,
    headerHeight: 48,
    bodyTop: 60,
    cardGap: 12,
    arrowGap: 32,
    rowGap: 14,
    contextWidth: 440,
    modelWidth: 540,
    toolWidth: 260,
    waitWidth: 260,
    cardHeight: 96,
    relationBarHeight: 26,
    toolCapacity: 3,
  },
};

const ACTIVE_STATES: ReadonlySet<string> = new Set([
  "intent_recorded",
  "started",
  "waiting",
  "unknown_outcome",
]);
const FAILED_STATES: ReadonlySet<string> = new Set([
  "failed",
  "timed_out",
  "interrupted",
  "rejected",
  "cancelled",
  "unknown_outcome",
]);

const STATE_WORDS: Readonly<Record<string, string>> = {
  intent_recorded: "RUNNING",
  started: "RUNNING",
  waiting: "WAITING",
  completed: "COMPLETED",
  failed: "FAILED",
  timed_out: "TIMED OUT",
  cancelled: "CANCELLED",
  rejected: "REJECTED",
  interrupted: "INTERRUPTED",
  resolved: "RESOLVED",
  unknown_outcome: "UNKNOWN OUTCOME",
  unknown: "UNKNOWN",
};

const WAIT_WORDS: Readonly<Record<string, string>> = {
  approval_wait: "APPROVAL",
  user_input_wait: "USER INPUT",
  pause_wait: "PAUSE",
  child_wait: "CHILD RUN",
  reconciliation_wait: "RECONCILIATION",
  compaction: "COMPACTION",
  hook: "HOOK",
};

function stackStateWord(state: string): string {
  return STATE_WORDS[state] ?? state.toUpperCase();
}

/** Compact design-spec durations: "740ms", "2.77s", "46.1s", "2m 5s". */
function compactDuration(durationMs: number): string {
  if (durationMs < 1000) return `${Math.round(durationMs)}ms`;
  const seconds = durationMs / 1000;
  if (seconds < 60) {
    const text = seconds >= 10 ? seconds.toFixed(1) : seconds.toFixed(2);
    return `${text.replace(/\.?0+$/, "")}s`;
  }
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds - minutes * 60);
  return rest === 0 ? `${minutes}m` : `${minutes}m ${rest}s`;
}

/** Compact token counts used by Context cards: "512 tokens", "12.8k tokens". */
function compactTokens(count: number): string {
  if (count < 1000) return `${count} tokens`;
  const thousands = Math.round((count / 1000) * 10) / 10;
  return `${String(thousands).replace(/\.0$/, "")}k tokens`;
}

function roleOf(node: GraphNode, round: GraphRound | null): GraphCardRole {
  if (node.kind === "context") return "context";
  if (node.kind === "model" && round && node.operationId === round.modelOperationId) return "model";
  if (node.kind === "tool") return "tool";
  return "wait";
}

function kindLabelOf(node: GraphNode, role: GraphCardRole, round: GraphRound | null): string {
  if (role === "context") return "CONTEXT";
  if (role === "model") {
    const number = round?.index ?? null;
    return number !== null ? `MODEL #${String(number).padStart(2, "0")}` : "MODEL";
  }
  if (role === "tool") return `TOOL · ${stackStateWord(node.state)}`;
  return `${WAIT_WORDS[node.kind] ?? stackStateWord(node.kind)} · ${stackStateWord(node.state)}`;
}

function subtitleOf(node: GraphNode, role: GraphCardRole, toolCount: number): string {
  const parts: string[] = [];
  if (role === "context") {
    if (node.tokenCount !== null) parts.push(compactTokens(node.tokenCount));
  } else if (role === "model") {
    if (node.durationMs !== null) parts.push(compactDuration(node.durationMs));
    if (toolCount > 0) parts.push(`${toolCount} tool call${toolCount === 1 ? "" : "s"}`);
  } else if (role === "tool") {
    if (node.durationMs !== null) parts.push(compactDuration(node.durationMs));
    if (node.resultCount !== null) {
      parts.push(`${node.resultCount} result${node.resultCount === 1 ? "" : "s"}`);
    }
    // Failed cards render the safe code in their dedicated error line, not twice.
    if (node.safeCode && !FAILED_STATES.has(node.state)) parts.push(node.safeCode);
  } else {
    if (node.durationMs !== null) parts.push(compactDuration(node.durationMs));
    if (node.state === "waiting") parts.push("open");
  }
  return parts.join(" · ");
}

function cardFor(node: GraphNode, role: GraphCardRole, round: GraphRound | null): GraphCardPlan {
  return {
    id: `card:${node.id}`,
    nodeId: node.id,
    operationId: node.operationId,
    runId: node.runId,
    roundId: round?.roundId ?? "",
    role,
    kind: node.kind,
    state: node.state,
    x: 0,
    y: 0,
    width: 0,
    height: 0,
    kindLabel: kindLabelOf(node, role, round),
    title: node.title,
    subtitle: subtitleOf(node, role, round ? round.toolNodeIds.length : 0),
    errorCode: node.safeCode,
    failed: FAILED_STATES.has(node.state),
    active: ACTIVE_STATES.has(node.state),
    evidenceIds: node.evidenceIds,
    text: node.text,
  };
}

interface CardStackPlan {
  cards: GraphCardPlan[];
  arrows: GraphArrowPlan[];
  contentWidth: number;
  contentHeight: number;
}

function wrapRows<T>(items: readonly T[], capacity: number): T[][] {
  const rows: T[][] = [];
  for (let index = 0; index < items.length; index += capacity) {
    rows.push(items.slice(index, index + capacity));
  }
  return rows;
}

function planCardStack(
  members: readonly GraphNode[],
  round: GraphRound | null,
  metrics: StackMetrics,
  relationCount: number,
): CardStackPlan {
  const nodeByOperation = new Map(members.map((node) => [node.operationId, node]));
  const contexts: GraphCardPlan[] = [];
  const models: GraphCardPlan[] = [];
  const tools: GraphCardPlan[] = [];
  const waits: GraphCardPlan[] = [];
  for (const node of members) {
    const role = roleOf(node, round);
    const card = cardFor(node, role, round);
    if (role === "context") contexts.push(card);
    else if (role === "model") models.push(card);
    else if (role === "tool") tools.push(card);
    else waits.push(card);
  }
  // The anchor model card always sits on the trunk even if its projection kind differs.
  if (round?.modelOperationId && models.length === 0) {
    const anchor = nodeByOperation.get(round.modelOperationId);
    if (anchor) models.push(cardFor(anchor, "model", round));
  }

  const toolRows = wrapRows(tools, metrics.toolCapacity);
  const waitRows = wrapRows(waits, metrics.toolCapacity);
  const rowWidth = (count: number, width: number): number =>
    count === 0 ? 0 : count * width + (count - 1) * metrics.rowGap;
  const widths = [
    contexts.length > 0 ? metrics.contextWidth : 0,
    models.length > 0 ? metrics.modelWidth : 0,
    ...toolRows.map((row) => rowWidth(row.length, metrics.toolWidth)),
    ...waitRows.map((row) => rowWidth(row.length, metrics.waitWidth)),
  ];
  const contentWidth = Math.max(180, ...widths);

  const cards: GraphCardPlan[] = [];
  const arrows: GraphArrowPlan[] = [];
  let cursorY = metrics.bodyTop;

  const placeCentered = (card: GraphCardPlan, width: number): void => {
    card.width = width;
    card.height = metrics.cardHeight;
    card.x = metrics.padX + (contentWidth - width) / 2;
    card.y = cursorY;
    cursorY += card.height;
    cards.push(card);
  };
  const placeRow = (row: readonly GraphCardPlan[], width: number): void => {
    const widthOfRow = rowWidth(row.length, width);
    const startX = metrics.padX + (contentWidth - widthOfRow) / 2;
    let x = startX;
    for (const card of row) {
      card.width = width;
      card.height = metrics.cardHeight;
      card.x = x;
      card.y = cursorY;
      x += width + metrics.rowGap;
      cards.push(card);
    }
    cursorY += metrics.cardHeight;
  };
  const arrow = (from: GraphCardPlan, to: GraphCardPlan): void => {
    cursorY += metrics.arrowGap;
    arrows.push({
      id: `arrow:${from.id}->${to.id}`,
      fromCardId: from.id,
      toCardId: to.id,
      fromRole: from.role,
      toRole: to.role,
      x: metrics.padX + (contentWidth - 24) / 2,
      y: cursorY - metrics.arrowGap,
      width: 24,
      height: metrics.arrowGap,
    });
  };

  for (const context of contexts) {
    if (cards.length > 0) cursorY += metrics.cardGap;
    placeCentered(context, metrics.contextWidth);
  }
  const lastContext = contexts[contexts.length - 1];
  const firstModel = models[0];
  if (lastContext && firstModel) {
    arrow(lastContext, firstModel);
    cursorY += 0;
  } else if (contexts.length > 0) {
    cursorY += metrics.rowGap;
  }
  for (const model of models) {
    if (cards.length > 0 && model !== firstModel) cursorY += metrics.cardGap;
    placeCentered(model, metrics.modelWidth);
  }
  const lastModel = models[models.length - 1];
  const firstTool = toolRows[0]?.[0];
  if (lastModel && firstTool) {
    arrow(lastModel, firstTool);
  } else if (models.length > 0) {
    cursorY += metrics.rowGap;
  }
  toolRows.forEach((row, index) => {
    if (index > 0) cursorY += metrics.rowGap;
    placeRow(row, metrics.toolWidth);
  });
  const firstWait = waitRows[0]?.[0];
  if (firstWait) {
    cursorY += waits.length > 0 && tools.length > 0 ? metrics.rowGap : metrics.cardGap;
    if (lastModel && tools.length === 0) {
      arrow(lastModel, firstWait);
      cursorY += 0;
    }
  }
  waitRows.forEach((row, index) => {
    if (index > 0) cursorY += metrics.rowGap;
    placeRow(row, metrics.waitWidth);
  });

  // Relation chips live in a footer row inside the container. They wrap, so the
  // reserved space has to grow with the relation count or the chips overlap the
  // lowest wait/tool cards.
  const chipAreaWidth = Math.max(160, contentWidth + metrics.padX * 2 - 28);
  const chipRows =
    relationCount > 0 ? Math.ceil((relationCount * RELATION_CHIP_WIDTH) / chipAreaWidth) : 0;
  const relationReserve =
    chipRows === 0 ? 0 : chipRows * metrics.relationBarHeight + 8;
  const contentHeight = cursorY - metrics.bodyTop + metrics.padBottom + relationReserve;
  return { cards, arrows, contentWidth, contentHeight };
}

function roundStatus(round: GraphRound, nodes: readonly GraphNode[]): { text: string; tone: "ok" | "error" | "active" } {
  const failed = nodes.filter((node) => FAILED_STATES.has(node.state)).length;
  if (failed > 0) return { text: `${failed} failed`, tone: "error" };
  if (round.active) return { text: "Running · current operation", tone: "active" };
  if (round.open) return { text: "Open · waiting", tone: "active" };
  return { text: `Completed · ${nodes.length} operation${nodes.length === 1 ? "" : "s"}`, tone: "ok" };
}

function runSummaryOf(model: GraphModel): string {
  const runNode = model.nodes.find((node) => node.kind === "run");
  const duration = runNode?.durationMs ?? null;
  const relations = model.stats.edgeCount;
  const relationText = `${relations} relation${relations === 1 ? "" : "s"}`;
  return duration !== null
    ? `Run · ${compactDuration(duration)} · ${relationText}`
    : `Run · ${relationText}`;
}

/**
 * Deterministic vertical Round container plan. Pure: identical projection + options always
 * produce identical geometry, so non-layout updates can keep every position and viewport.
 */
export function planGraphLayout(
  model: GraphModel,
  options: GraphStackOptions = {},
): GraphStackLayout {
  const density = options.density ?? "standard";
  const metrics = STACK_METRICS[density];
  const gap = options.gap ?? 24;
  const overrides = options.overrides ?? {};
  const nodeById = new Map(model.nodes.map((node) => [node.id, node]));
  const roundById = new Map(model.rounds.map((round) => [round.roundId, round]));

  const drawableInner = (roundId: string | null): GraphEdge[] =>
    model.edges.filter(
      (edge) =>
        edge.drawable &&
        (roundId === null
          ? !nodeById.get(edge.source)?.roundId && !nodeById.get(edge.target)?.roundId
          : nodeById.get(edge.source)?.roundId === roundId &&
            nodeById.get(edge.target)?.roundId === roundId),
    );

  interface ContainerDraft {
    container: Omit<GraphContainerPlan, "x" | "y">;
    cards: GraphCardPlan[];
    contentWidth: number;
    contentHeight: number;
  }
  const drafts: ContainerDraft[] = [];

  for (const round of model.rounds) {
    const members = round.nodeIds
      .map((nodeId) => nodeById.get(nodeId))
      .filter((node): node is GraphNode => node !== undefined && node.kind !== "run");
    if (members.length === 0) continue;
    const inner = drawableInner(round.roundId);
    const relationIds = inner.map((edge) => edge.relationId).sort();
    const stack = planCardStack(members, roundById.get(round.roundId) ?? null, metrics, relationIds.length);
    const status = roundStatus(roundById.get(round.roundId) ?? round, members);
    const override = overrides[round.roundId];
    const collapsed = override ?? round.defaultCollapsed;
    drafts.push({
      container: {
        id: `container:${round.roundId}`,
        roundId: round.roundId,
        runId: round.runId,
        index: round.index,
        label: `ROUND ${String(round.index).padStart(2, "0")}`,
        statusText: status.text,
        statusTone: status.tone,
        collapsed,
        defaultCollapsed: round.defaultCollapsed,
        active: round.active,
        error: round.error,
        width: stack.contentWidth + metrics.padX * 2,
        height: collapsed ? metrics.headerHeight : stack.contentHeight + metrics.headerHeight,
        cards: stack.cards,
        arrows: stack.arrows,
        relationIds,
        evidenceIds: round.evidenceIds,
      },
      cards: stack.cards,
      contentWidth: stack.contentWidth,
      contentHeight: stack.contentHeight,
    });
  }

  const unattributed = model.nodes
    .filter((node) => node.roundId === null && node.kind !== "run")
    .sort((left, right) => {
      const leftStart = left.startMs ?? Number.POSITIVE_INFINITY;
      const rightStart = right.startMs ?? Number.POSITIVE_INFINITY;
      return leftStart === rightStart ? compareIds(left.id, right.id) : leftStart - rightStart;
    });
  if (unattributed.length > 0) {
    const overridesKey = `unattributed:${model.runIds[0] ?? "run"}`;
    const stack = planCardStack(unattributed, null, metrics, drawableInner(null).length);
    const failed = unattributed.filter((node) => FAILED_STATES.has(node.state)).length;
    const active = unattributed.some((node) => ACTIVE_STATES.has(node.state));
    const override = overrides[overridesKey];
    const collapsed = override ?? false;
    drafts.push({
      container: {
        id: `container:${overridesKey}`,
        roundId: null,
        runId: model.runIds[0] ?? "",
        index: null,
        label: "UNATTRIBUTED",
        statusText: failed > 0 ? `${failed} failed` : active ? "Running · current operation" : `${unattributed.length} operations`,
        statusTone: failed > 0 ? "error" : active ? "active" : "ok",
        collapsed,
        defaultCollapsed: false,
        active,
        error: failed > 0,
        width: stack.contentWidth + metrics.padX * 2,
        height: collapsed ? metrics.headerHeight : stack.contentHeight + metrics.headerHeight,
        cards: stack.cards,
        arrows: stack.arrows,
        relationIds: drawableInner(null).map((edge) => edge.relationId).sort(),
        evidenceIds: unattributed.flatMap((node) => node.evidenceIds),
      },
      cards: stack.cards,
      contentWidth: stack.contentWidth,
      contentHeight: stack.contentHeight,
    });
  }

  const stackWidth = drafts.reduce((max, draft) => Math.max(max, draft.container.width), 0);
  const containers: GraphContainerPlan[] = [];
  let cursorY = 0;
  for (const draft of drafts) {
    containers.push({
      ...draft.container,
      x: (stackWidth - draft.container.width) / 2,
      y: cursorY,
    });
    cursorY += draft.container.height + gap;
  }
  const height = containers.reduce((max, container) => Math.max(max, container.y + container.height), 0);

  const containerOfNode = new Map<string, string>();
  for (const container of containers) {
    for (const card of container.cards) containerOfNode.set(card.nodeId, container.id);
  }
  interface EdgeGroup {
    from: string;
    to: string;
    relationIds: string[];
    interactionId: string | null;
    kinds: string[];
    category: RelationCategory | null;
    basis: RelationBasis | null;
  }
  const groups = new Map<string, EdgeGroup>();
  for (const edge of model.edges) {
    if (!edge.drawable) continue;
    const from = containerOfNode.get(edge.arrowSource);
    const to = containerOfNode.get(edge.arrowTarget);
    if (!from || !to || from === to) continue;
    const key = `${from}->${to}`;
    const group = groups.get(key);
    const interactionId =
      edge.basis === "derived"
        ? (nodeById.get(edge.arrowSource)?.interactionId ?? nodeById.get(edge.arrowTarget)?.interactionId ?? null)
        : null;
    if (group) {
      group.relationIds.push(edge.relationId);
      if (!group.interactionId) group.interactionId = interactionId;
    } else {
      groups.set(key, {
        from,
        to,
        relationIds: [edge.relationId],
        interactionId,
        kinds: [edge.kind],
        category: edge.category,
        basis: edge.basis,
      });
    }
  }
  const edges: GraphStackEdge[] = [...groups.values()]
    .map((group) => {
      group.relationIds.sort();
      const single = group.relationIds.length === 1;
      const label = single
        ? `${relationKindLabel(group.kinds[0] as GraphEdge["kind"])}${group.basis === "derived" ? " · derived" : ""}`
        : `${group.relationIds.length} relations`;
      return {
        id: `stack:${group.from}->${group.to}`,
        fromContainerId: group.from,
        toContainerId: group.to,
        relationIds: group.relationIds,
        relationId: group.relationIds[0]!,
        interactionId: group.interactionId,
        label,
        category: group.category,
        basis: group.basis,
      };
    })
    .sort((left, right) => compareIds(left.id, right.id));

  const fingerprint = JSON.stringify({
    density,
    containers: containers.map((container) => ({
      id: container.id,
      collapsed: container.collapsed,
      x: container.x,
      y: container.y,
      width: container.width,
      height: container.height,
      cards: container.cards.map((card) => card.id),
    })),
    edges: edges.map((edge) => edge.id),
  });

  return {
    containers,
    edges,
    width: stackWidth,
    height,
    cardCount: containers.reduce((count, container) => count + (container.collapsed ? 0 : container.cards.length), 0),
    runSummary: runSummaryOf(model),
    fingerprint,
  };
}
