/**
 * Relationship graph (V2-5 iteration): vertically stacked Round containers.
 *
 * The canvas is a stack of Round containers in durable Round order. An expanded Round draws
 * its trunk vertically (Context snapshot -> Model inference) and its tool cards horizontally
 * with row capacity and wrap. Only evidenced (drawable) relations that cross a Round boundary
 * become short dashed container-to-container connectors; the run operation is never a canvas
 * node. Same-Round or adjacent-Round ordering is never used to invent concurrency or data flow.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import type { JSX, KeyboardEvent } from "react";
import {
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  getSmoothStepPath,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
} from "@xyflow/react";
import type { Edge, EdgeProps, Node, NodeProps, ReactFlowInstance, Viewport } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { GraphDensity, Selection } from "../types";
import { GRAPH_DENSITIES } from "../types";
import {
  messagePhaseLabel,
  operationKindLabel,
  operationStateLabel,
  relationKindLabel,
} from "../lib/format";
import type { TraceState } from "../stores/traceReducer";
import type { GraphEdge, GraphModel } from "../graph/graphProjection";
import { projectGraph } from "../graph/graphProjection";
import type { GraphContainerPlan, GraphStackEdge, GraphStackLayout } from "../graph/layout";
import { planGraphLayout } from "../graph/layout";
import { GraphTextView } from "./GraphTextView";
import "../graph/graphV2.css";

export interface GraphViewProps {
  trace: TraceState;
  selection: Selection | null;
  onSelect: (selection: Selection) => void;
  density?: GraphDensity;
  onDensityChange?: (density: GraphDensity) => void;
  onViewportInteract?: () => void;
}

const VIEWPORT_STORAGE_PREFIX = "run-inspector:graph-viewport:";
const ERROR_STATES = new Set(["failed", "timed_out", "interrupted", "rejected", "unknown_outcome"]);
// React Flow needs ResizeObserver to measure its pane; environments without it (e.g. jsdom
// unit tests) fall back to the deterministic text alternative instead of crashing.
const CAN_RENDER_FLOW =
  typeof window !== "undefined" && typeof window.ResizeObserver === "function";
const DENSITY_LABELS: Record<GraphDensity, string> = {
  compact: "Compact",
  standard: "Standard",
  detailed: "Detailed",
};

type RoundNodeData = {
  container: GraphContainerPlan;
  density: GraphDensity;
  selectedOperationId: string | null;
  selectedRelationIds: ReadonlySet<string>;
  highlightedNodeIds: ReadonlySet<string>;
  highlightedRelationIds: ReadonlySet<string>;
  anyHighlight: boolean;
  relationLabels: ReadonlyMap<string, string>;
  toggle: (container: GraphContainerPlan) => void;
  selectOperation: (operationId: string) => void;
  selectRelation: (relationId: string) => void;
};

type StackEdgeData = {
  edge: GraphStackEdge;
  selected: boolean;
  select: (edge: GraphStackEdge) => void;
};

function RoundFlowNode({ data }: NodeProps): JSX.Element {
  const nodeData = data as unknown as RoundNodeData;
  const { container, density } = nodeData;
  const highlightedCards = container.cards.filter((card) =>
    nodeData.highlightedNodeIds.has(card.nodeId),
  ).length;
  const hasHighlightedRelation = container.relationIds.some((relationId) =>
    nodeData.highlightedRelationIds.has(relationId),
  );
  const dimmed = nodeData.anyHighlight && highlightedCards === 0 && !hasHighlightedRelation;
  const classes = [
    "graph-v2-round",
    container.collapsed ? "is-collapsed" : "",
    container.error ? "is-error" : "",
    container.active && !container.error ? "is-active" : "",
    dimmed ? "is-dimmed" : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <div
      className={classes}
      data-testid="round-container"
      data-round-id={container.roundId ?? "unattributed"}
      data-collapsed={container.collapsed ? "true" : "false"}
      style={{ width: container.width, height: container.height }}
    >
      <Handle
        type="target"
        position={Position.Left}
        id="cross-in"
        isConnectable={false}
        style={{ opacity: 0 }}
      />
      <button
        type="button"
        className="graph-v2-round-header nodrag nopan"
        data-testid="round-toggle"
        aria-expanded={!container.collapsed}
        aria-label={`${container.collapsed ? "Expand" : "Collapse"} ${container.label}`}
        onClick={() => nodeData.toggle(container)}
      >
        <span className="graph-v2-round-caret" aria-hidden="true">
          {container.collapsed ? "▶" : "▼"}
        </span>
        <span className="graph-v2-round-label" data-testid="round-label">
          {container.label}
        </span>
        <span
          className={`graph-v2-round-status tone-${container.statusTone}`}
          data-testid="round-status"
        >
          {container.statusText}
        </span>
      </button>
      {container.collapsed ? null : (
        <div className="graph-v2-round-body">
          {container.cards.map((card) => {
            const highlighted = nodeData.highlightedNodeIds.has(card.nodeId);
            const cardDimmed = nodeData.anyHighlight && !highlighted;
            const selected = nodeData.selectedOperationId === card.operationId;
            const cardClasses = [
              "graph-v2-card",
              "nodrag",
              "nopan",
              `role-${card.role}`,
              `kind-${card.kind}`,
              `state-${card.state}`,
              card.failed ? "is-failed" : "",
              card.active ? "is-active" : "",
              highlighted ? "is-highlight" : "",
              cardDimmed ? "is-dimmed" : "",
              selected ? "is-selected" : "",
            ]
              .filter(Boolean)
              .join(" ");
            return (
              <div
                key={card.id}
                className={cardClasses}
                data-testid="round-card"
                data-card-id={card.id}
                data-operation-id={card.operationId}
                data-role={card.role}
                role="button"
                tabIndex={0}
                aria-label={`${card.kindLabel} ${card.title}`}
                title={card.text}
                style={{ left: card.x, top: card.y, width: card.width, height: card.height }}
                onClick={() => nodeData.selectOperation(card.operationId)}
                onKeyDown={(event: KeyboardEvent<HTMLDivElement>) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    nodeData.selectOperation(card.operationId);
                  }
                }}
              >
                <span className="graph-v2-card-kind" data-testid="round-card-kind">
                  {card.active && card.role === "model" ? (
                    <span className="graph-v2-breathing-dot" aria-hidden="true" />
                  ) : null}
                  {card.kindLabel}
                </span>
                <span className="graph-v2-card-title" data-testid="round-card-title">
                  {card.title}
                </span>
                {card.subtitle ? (
                  <span className="graph-v2-card-meta" data-testid="round-card-meta">
                    {card.subtitle}
                  </span>
                ) : null}
                {card.failed && card.errorCode ? (
                  <span className="graph-v2-card-error" data-testid="round-card-error">
                    {card.errorCode}
                  </span>
                ) : null}
                {card.active && card.role === "model" ? (
                  <span className="graph-v2-card-running" data-testid="round-card-running">
                    Running · current operation
                  </span>
                ) : null}
              </div>
            );
          })}
          {container.arrows.map((arrow) => (
            <div
              key={arrow.id}
              className="graph-v2-arrow"
              data-testid="round-arrow"
              data-direction="down"
              data-from-role={arrow.fromRole}
              data-to-role={arrow.toRole}
              aria-hidden="true"
              style={{ left: arrow.x, top: arrow.y, width: arrow.width, height: arrow.height }}
            />
          ))}
          {container.relationIds.length > 0 && density !== "compact" ? (
            <div className="graph-v2-round-relations" data-testid="round-relations">
              {container.relationIds.map((relationId) => (
                <button
                  key={relationId}
                  type="button"
                  className={
                    nodeData.selectedRelationIds.has(relationId)
                      ? "graph-v2-relation-chip nodrag nopan is-selected"
                      : "graph-v2-relation-chip nodrag nopan"
                  }
                  aria-label={`relation ${relationId}`}
                  aria-pressed={nodeData.selectedRelationIds.has(relationId)}
                  onClick={() => nodeData.selectRelation(relationId)}
                >
                  {nodeData.relationLabels.get(relationId) ?? relationId}
                </button>
              ))}
            </div>
          ) : null}
        </div>
      )}
      <Handle
        type="source"
        position={Position.Right}
        id="cross-out"
        isConnectable={false}
        style={{ opacity: 0 }}
      />
    </div>
  );
}

function StackFlowEdge(props: EdgeProps): JSX.Element {
  const edgeData = props.data as unknown as StackEdgeData;
  const { edge } = edgeData;
  const [edgePath, labelX, labelY] = getSmoothStepPath({
    sourceX: props.sourceX,
    sourceY: props.sourceY,
    sourcePosition: props.sourcePosition,
    targetX: props.targetX,
    targetY: props.targetY,
    targetPosition: props.targetPosition,
    borderRadius: 10,
    offset: 14,
  });
  return (
    <>
      <BaseEdge
        path={edgePath}
        markerEnd={props.markerEnd}
        style={{
          stroke: edgeData.selected ? "#e2b341" : "#8892a0",
          strokeWidth: edgeData.selected ? 2 : 1.2,
          strokeDasharray: "5 4",
        }}
      />
      <path
        d={edgePath}
        fill="none"
        stroke="transparent"
        strokeWidth={16}
        className="graph-v2-edge-hit"
        role="button"
        tabIndex={0}
        aria-label={`relation ${edge.relationIds.join(",")} ${edge.label}`}
        onClick={(event) => {
          event.stopPropagation();
          edgeData.select(edge);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            edgeData.select(edge);
          }
        }}
      />
      <EdgeLabelRenderer>
        <div
          className={edge.label.includes("derived") ? "graph-v2-edge-label is-derived" : "graph-v2-edge-label"}
          style={{
            position: "absolute",
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            pointerEvents: "none",
          }}
        >
          {edge.label}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const NODE_TYPES = { round: RoundFlowNode };
const EDGE_TYPES = { round: StackFlowEdge };

function edgeLabel(edge: GraphEdge): string {
  const base = edge.messagePhase ? messagePhaseLabel(edge.messagePhase) : relationKindLabel(edge.kind);
  return `${base}${edge.basis === "derived" ? " · derived" : ""}`;
}

function computeHighlight(
  model: GraphModel,
  selection: Selection | null,
): { nodes: Set<string>; relations: Set<string> } {
  const nodes = new Set<string>();
  const relations = new Set<string>();
  if (!selection) return { nodes, relations };
  const addNeighbors = (nodeId: string): void => {
    nodes.add(nodeId);
    for (const edge of model.edges) {
      if (edge.source === nodeId) nodes.add(edge.target);
      if (edge.target === nodeId) nodes.add(edge.source);
    }
  };
  if (selection.kind === "operation") {
    const node = model.nodes.find((item) => item.operationId === selection.id);
    if (node) addNeighbors(node.id);
  } else if (selection.kind === "relation") {
    relations.add(selection.id);
    const edge = model.edges.find((item) => item.relationId === selection.id);
    if (edge) {
      nodes.add(edge.source);
      nodes.add(edge.target);
    }
  } else if (selection.kind === "interaction") {
    const bare = selection.id.replace(/^interaction:/, "");
    for (const node of model.nodes) {
      if (
        node.interactionId === selection.id ||
        node.interactionId === `interaction:${bare}` ||
        node.operationId === bare
      ) {
        addNeighbors(node.id);
      }
    }
  } else if (selection.kind === "event") {
    for (const node of model.nodes) {
      if (node.evidenceIds.includes(selection.id)) addNeighbors(node.id);
    }
  }
  return { nodes, relations };
}

function readStoredViewport(runId: string): Viewport | null {
  try {
    const raw = window.sessionStorage.getItem(`${VIEWPORT_STORAGE_PREFIX}${runId}`);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      typeof (parsed as Viewport).x === "number" &&
      typeof (parsed as Viewport).y === "number" &&
      typeof (parsed as Viewport).zoom === "number"
    ) {
      return parsed as Viewport;
    }
    return null;
  } catch {
    return null;
  }
}

function storeViewport(runId: string, viewport: Viewport): void {
  try {
    window.sessionStorage.setItem(`${VIEWPORT_STORAGE_PREFIX}${runId}`, JSON.stringify(viewport));
  } catch {
    /* storage is optional */
  }
}

function overrideKeyOf(container: GraphContainerPlan): string {
  return container.roundId ?? `unattributed:${container.runId}`;
}

export function GraphView({
  trace,
  selection,
  onSelect,
  density,
  onDensityChange,
  onViewportInteract,
}: GraphViewProps): JSX.Element {
  const [localDensity, setLocalDensity] = useState<GraphDensity>("standard");
  const effectiveDensity = density ?? localDensity;
  const [textMode, setTextMode] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<"all" | "data_flow" | "control_flow">(
    "all",
  );
  const [observedOnly, setObservedOnly] = useState(false);
  const [overridesByRun, setOverridesByRun] = useState<
    Record<string, Record<string, boolean>>
  >({});
  const [flow, setFlow] = useState<ReactFlowInstance | null>(null);
  const [copyStatus, setCopyStatus] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const programmatic = useRef(false);
  const lastFitted = useRef<string | null>(null);
  const flowNodesRef = useRef<Node[]>([]);

  const roundOverrides = overridesByRun[trace.runId] ?? {};
  const projection = useMemo(() => projectGraph([trace], "run"), [trace]);
  const planResult = useMemo(() => {
    try {
      return {
        ok: true as const,
        layout: planGraphLayout(projection, {
          overrides: roundOverrides,
          density: effectiveDensity,
        }),
      };
    } catch (error) {
      return {
        ok: false as const,
        error: error instanceof Error ? error.message : String(error),
      };
    }
    // retryTick forces a fresh plan attempt after a transient failure.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projection, roundOverrides, effectiveDensity, retryTick]);
  const plan: GraphStackLayout | null = planResult.ok ? planResult.layout : null;
  const layoutError = planResult.ok ? null : planResult.error;
  const fingerprint = plan?.fingerprint ?? null;

  const highlighted = useMemo(() => computeHighlight(projection, selection), [projection, selection]);
  const relationById = useMemo(
    () => new Map(projection.edges.map((edge) => [edge.relationId, edge])),
    [projection.edges],
  );
  const relationLabels = useMemo(() => {
    const labels = new Map<string, string>();
    for (const edge of projection.edges) labels.set(edge.relationId, edgeLabel(edge));
    return labels;
  }, [projection.edges]);

  const setDensity = (next: GraphDensity): void => {
    if (onDensityChange) onDensityChange(next);
    else setLocalDensity(next);
  };

  const setOverride = (key: string, collapsed: boolean): void => {
    setOverridesByRun((previous) => ({
      ...previous,
      [trace.runId]: { ...(previous[trace.runId] ?? {}), [key]: collapsed },
    }));
  };

  const toggleContainer = (container: GraphContainerPlan): void => {
    setOverride(overrideKeyOf(container), !container.collapsed);
  };

  const selectOperation = (operationId: string): void => {
    onSelect({ kind: "operation", id: operationId });
  };

  const selectRelation = (relationId: string): void => {
    onSelect({ kind: "relation", id: relationId });
  };

  const selectStackEdge = (edge: GraphStackEdge): void => {
    if (edge.interactionId) {
      onSelect({ kind: "interaction", id: edge.interactionId });
      return;
    }
    onSelect({ kind: "relation", id: edge.relationId });
  };

  const fitContainerIds = (containerIds: readonly string[]): void => {
    if (!flow || containerIds.length === 0) return;
    const targets = flowNodesRef.current.filter((node) => containerIds.includes(node.id));
    if (targets.length === 0) return;
    programmatic.current = true;
    void flow.fitView({ nodes: targets, duration: 250, padding: 0.2, maxZoom: 1.3, minZoom: 0.65 });
    window.setTimeout(() => {
      programmatic.current = false;
    }, 320);
  };

  const containerOfOperation = (operationId: string): GraphContainerPlan | null => {
    if (!plan) return null;
    for (const container of plan.containers) {
      if (container.cards.some((card) => card.operationId === operationId)) return container;
    }
    return null;
  };

  const containerOfNodeId = (nodeId: string): GraphContainerPlan | null => {
    if (!plan) return null;
    for (const container of plan.containers) {
      if (container.cards.some((card) => card.nodeId === nodeId)) return container;
    }
    return null;
  };

  const containersForSelection = (value: Selection | null): GraphContainerPlan[] => {
    if (!value || !plan) return [];
    if (value.kind === "operation") {
      const container = containerOfOperation(value.id);
      return container ? [container] : [];
    }
    if (value.kind === "relation") {
      const edge = relationById.get(value.id);
      if (!edge) return [];
      return [
        containerOfNodeId(edge.source),
        containerOfNodeId(edge.target),
      ].filter((item): item is GraphContainerPlan => item !== null);
    }
    if (value.kind === "interaction") {
      const found: GraphContainerPlan[] = [];
      const bare = value.id.replace(/^interaction:/, "");
      for (const node of projection.nodes) {
        if (node.interactionId === value.id || node.operationId === bare) {
          const container = containerOfNodeId(node.id);
          if (container) found.push(container);
        }
      }
      return found;
    }
    if (value.kind === "event") {
      const found: GraphContainerPlan[] = [];
      for (const node of projection.nodes) {
        if (!node.evidenceIds.includes(value.id)) continue;
        const container = containerOfNodeId(node.id);
        if (container) found.push(container);
      }
      return found;
    }
    return [];
  };

  const roundJump = (direction: 1 | -1): void => {
    if (!plan) return;
    const rounds = projection.rounds;
    if (rounds.length === 0) return;
    let current = -1;
    const currentContainer = selection ? containersForSelection(selection)[0] : null;
    if (currentContainer?.roundId) {
      current = rounds.findIndex((round) => round.roundId === currentContainer.roundId);
    }
    const nextIndex = Math.min(
      Math.max((current < 0 ? 0 : current) + direction, 0),
      rounds.length - 1,
    );
    const round = rounds[nextIndex];
    if (!round) return;
    const anchorId =
      round.modelOperationId ??
      projection.nodes.find((node) => node.roundId === round.roundId)?.operationId ??
      null;
    if (anchorId) onSelect({ kind: "operation", id: anchorId });
    const container = plan.containers.find((item) => item.roundId === round.roundId);
    if (container) fitContainerIds([container.id]);
  };

  const focusSelected = (): void => {
    const containers = containersForSelection(selection);
    if (containers.length > 0) fitContainerIds(containers.map((container) => container.id));
  };

  const focusLatest = (): void => {
    if (!plan) return;
    const cards = plan.containers.flatMap((container) =>
      container.cards.map((card) => ({ card, container })),
    );
    if (cards.length === 0) return;
    const timed = cards
      .map((entry) => ({
        entry,
        startMs:
          projection.nodes.find((node) => node.id === entry.card.nodeId)?.startMs ?? null,
      }))
      .filter((item) => item.startMs !== null)
      .sort((left, right) => (left.startMs ?? 0) - (right.startMs ?? 0));
    const latest = timed[timed.length - 1];
    if (!latest) return;
    onSelect({ kind: "operation", id: latest.entry.card.operationId });
    fitContainerIds([latest.entry.container.id]);
  };

  const anomalies = useMemo(() => {
    const entries: { selection: Selection; label: string; containerId: string | null }[] = [];
    for (const node of projection.nodes) {
      if (!ERROR_STATES.has(node.state)) continue;
      const container = plan?.containers.find((item) =>
        item.cards.some((card) => card.nodeId === node.id),
      );
      entries.push({
        selection: { kind: "operation", id: node.operationId },
        label: `${operationKindLabel(node.kind)} ${node.label} · ${operationStateLabel(node.state)}`,
        containerId: container?.id ?? null,
      });
    }
    for (const edge of projection.edges) {
      if (edge.drawable) continue;
      entries.push({
        selection: { kind: "relation", id: edge.relationId },
        label: `unevidenced relation ${edge.relationId}`,
        containerId: null,
      });
    }
    return entries;
  }, [projection, plan]);

  const anomalyIndexRef = useRef(0);
  const jumpAnomaly = (direction: 1 | -1): void => {
    if (anomalies.length === 0) return;
    anomalyIndexRef.current =
      (anomalyIndexRef.current + direction + anomalies.length) % anomalies.length;
    const entry = anomalies[anomalyIndexRef.current]!;
    onSelect(entry.selection);
    if (entry.containerId) fitContainerIds([entry.containerId]);
  };

  const copyAllText = async (): Promise<void> => {
    try {
      const { copyText } = await import("../lib/clipboard");
      const { graphTextAlternative } = await import("../graph/graphProjection");
      const ok = await copyText(graphTextAlternative(projection));
      setCopyStatus(ok ? "Copied graph text alternative" : "Copy unavailable");
    } catch {
      setCopyStatus("Copy unavailable");
    }
  };

  const flowNodes = useMemo<Node[]>(() => {
    if (!plan) {
      flowNodesRef.current = [];
      return [];
    }
    const selectedOperationId = selection?.kind === "operation" ? selection.id : null;
    const selectedRelationIds =
      selection?.kind === "relation"
        ? new Set([selection.id])
        : selection?.kind === "interaction"
          ? new Set(
              projection.edges
                .filter((edge) => edge.basis === "derived")
                .map((edge) => edge.relationId),
            )
          : new Set<string>();
    const nodes = plan.containers.map((container) => ({
      id: container.id,
      type: "round",
      position: { x: container.x, y: container.y },
      width: container.width,
      height: container.height,
      style: { width: container.width, height: container.height },
      draggable: false,
      selectable: false,
      connectable: false,
      data: {
        container,
        density: effectiveDensity,
        selectedOperationId,
        selectedRelationIds,
        highlightedNodeIds: highlighted.nodes,
        highlightedRelationIds: highlighted.relations,
        anyHighlight: highlighted.nodes.size > 0 || highlighted.relations.size > 0,
        relationLabels,
        toggle: toggleContainer,
        selectOperation,
        selectRelation,
      } satisfies RoundNodeData,
    }));
    flowNodesRef.current = nodes;
    return nodes;
  }, [
    plan,
    effectiveDensity,
    selection,
    projection.edges,
    highlighted,
    relationLabels,
  ]);

  const flowEdges = useMemo<Edge[]>(() => {
    if (!plan) return [];
    return plan.edges
      .filter((edge) => categoryFilter === "all" || edge.category === categoryFilter)
      .filter((edge) => !observedOnly || edge.basis === "observed")
      .map((edge) => ({
        id: `flow:${edge.id}`,
        source: edge.fromContainerId,
        target: edge.toContainerId,
        sourceHandle: "cross-out",
        targetHandle: "cross-in",
        type: "round",
        markerEnd: { type: "arrowclosed" as never, color: "#8892a0" },
        data: {
          edge,
          selected:
            selection !== null &&
            ((selection.kind === "relation" && edge.relationIds.includes(selection.id)) ||
              (selection.kind === "interaction" && edge.interactionId === selection.id)),
          select: selectStackEdge,
        } satisfies StackEdgeData,
      }));
  }, [plan, categoryFilter, observedOnly, selection]);

  useEffect(() => {
    if (!flow || !plan || fingerprint === null) return;
    if (lastFitted.current === fingerprint) return;
    lastFitted.current = fingerprint;
    programmatic.current = true;
    const stored = readStoredViewport(trace.runId);
    if (stored) {
      flow.setViewport(stored, { duration: 0 });
    } else {
      void flow.fitView({ padding: 0.12, duration: 0, minZoom: 0.75 }).then(() => {
        // Round containers are ordered top-down; with a clamped zoom the fitted
        // content is taller than the canvas, so anchor the first Round header at
        // the top instead of showing the middle of the graph.
        const viewport = flow.getViewport();
        flow.setViewport({ ...viewport, y: 8 }, { duration: 0 });
      });
    }
    const timer = window.setTimeout(() => {
      programmatic.current = false;
    }, 120);
    return () => window.clearTimeout(timer);
  }, [flow, plan, fingerprint, trace.runId]);

  const toolbar = (
    <div className="graph-v2-toolbar">
      <div className="graph-v2-title">
        <h3>Graph</h3>
        <span className="graph-v2-stats" data-testid="graph-stats">
          {projection.stats.nodeCount} ops · {projection.stats.edgeCount} relations ·{" "}
          {projection.stats.roundCount} rounds · {projection.stats.derivedEdgeCount} derived ·{" "}
          {projection.stats.unevidencedRelationCount} no-evidence
        </span>
        {trace.phase === "live" && trace.playbackThrough === null ? (
          <span className="graph-v2-live" data-testid="graph-live">
            live
          </span>
        ) : null}
      </div>
      <div className="graph-v2-controls">
        {GRAPH_DENSITIES.map((value) => (
          <button
            key={value}
            type="button"
            className="graph-v2-toggle"
            aria-pressed={effectiveDensity === value}
            onClick={() => setDensity(value)}
          >
            {DENSITY_LABELS[value]}
          </button>
        ))}
        <select
          aria-label="Relation category filter"
          value={categoryFilter}
          onChange={(event) =>
            setCategoryFilter(event.target.value as "all" | "data_flow" | "control_flow")
          }
        >
          <option value="all">All relations</option>
          <option value="data_flow">Data flow</option>
          <option value="control_flow">Control flow</option>
        </select>
        <label className="graph-v2-toggle">
          <input
            type="checkbox"
            checked={observedOnly}
            onChange={(event) => setObservedOnly(event.target.checked)}
          />{" "}
          Observed only
        </label>
        <button type="button" className="button button-sm" onClick={() => roundJump(-1)}>
          Round ‹
        </button>
        <button type="button" className="button button-sm" onClick={() => roundJump(1)}>
          Round ›
        </button>
        <button
          type="button"
          className="button button-sm"
          onClick={() => jumpAnomaly(-1)}
          disabled={anomalies.length === 0}
        >
          Prev anomaly
        </button>
        <button
          type="button"
          className="button button-sm"
          onClick={() => jumpAnomaly(1)}
          disabled={anomalies.length === 0}
        >
          Next anomaly
        </button>
        <button type="button" className="button button-sm" onClick={focusSelected} disabled={!selection}>
          Focus selected
        </button>
        <button type="button" className="button button-sm" onClick={focusLatest}>
          Latest
        </button>
        <button
          type="button"
          className="button button-sm"
          onClick={() => {
            if (!plan) return;
            const expanded = Object.fromEntries(
              plan.containers.map((container) => [overrideKeyOf(container), false]),
            );
            setOverridesByRun((previous) => ({ ...previous, [trace.runId]: expanded }));
          }}
        >
          Expand all
        </button>
        <button
          type="button"
          className="button button-sm"
          onClick={() => {
            if (!plan) return;
            const collapsed = Object.fromEntries(
              plan.containers.map((container) => [overrideKeyOf(container), true]),
            );
            setOverridesByRun((previous) => ({ ...previous, [trace.runId]: collapsed }));
          }}
        >
          Collapse all
        </button>
        <button
          type="button"
          className="button button-sm"
          aria-label="Zoom in"
          onClick={() => {
            programmatic.current = true;
            void flow?.zoomIn({ duration: 120 });
            window.setTimeout(() => {
              programmatic.current = false;
            }, 160);
          }}
        >
          +
        </button>
        <button
          type="button"
          className="button button-sm"
          aria-label="Zoom out"
          onClick={() => {
            programmatic.current = true;
            void flow?.zoomOut({ duration: 120 });
            window.setTimeout(() => {
              programmatic.current = false;
            }, 160);
          }}
        >
          −
        </button>
        <button
          type="button"
          className="button button-sm"
          onClick={() => {
            programmatic.current = true;
            void flow?.fitView({ padding: 0.12, duration: 160, minZoom: 0.6 });
            window.setTimeout(() => {
              programmatic.current = false;
            }, 200);
          }}
        >
          Fit
        </button>
        <button
          type="button"
          className="graph-v2-toggle"
          aria-pressed={textMode}
          onClick={() => setTextMode((previous) => !previous)}
        >
          Text alternative
        </button>
        <button type="button" className="button button-sm" onClick={() => void copyAllText()}>
          Copy text
        </button>
      </div>
      {copyStatus ? (
        <p className="graph-v2-hint" role="status">
          {copyStatus}
        </p>
      ) : null}
    </div>
  );

  const legend = (
    <div className="graph-v2-legend">
      <span>
        <span className="graph-v2-legend-swatch" style={{ color: "#4f8cff" }} />
        data flow (observed)
      </span>
      <span>
        <span className="graph-v2-legend-swatch" style={{ color: "#8892a0" }} />
        control flow (observed)
      </span>
      <span>
        <span className="graph-v2-legend-swatch is-derived" style={{ color: "#8892a0" }} />
        derived relation (documented rule + traceable inputs)
      </span>
      <span>faded edge = relation recorded without evidence (not drawable)</span>
      <span>Round containers are durable order only — same/adjacent Round never implies concurrency</span>
    </div>
  );

  if (textMode || !CAN_RENDER_FLOW || plan === null) {
    return (
      <section className="graph-v2" data-testid="graph-view">
        {toolbar}
        {!CAN_RENDER_FLOW ? (
          <div className="graph-v2-loading" role="status">
            Graph canvas needs ResizeObserver; showing the text alternative.
          </div>
        ) : null}
        {layoutError ? (
          <div className="graph-v2-error" role="alert">
            <strong>Layout failed:</strong> <span>{layoutError}</span>
            <button
              type="button"
              className="button button-sm"
              onClick={() => setRetryTick((value) => value + 1)}
            >
              Retry layout
            </button>
          </div>
        ) : null}
        <div className="graph-v2-text-panel">
          <GraphTextView model={projection} selection={selection} onSelect={onSelect} />
        </div>
      </section>
    );
  }

  return (
    <section className="graph-v2" data-testid="graph-view">
      {toolbar}
      {legend}
      <div className="graph-v2-run-summary" data-testid="graph-run-summary">
        {plan.runSummary}
      </div>
      {layoutError ? (
        <div className="graph-v2-error" role="alert">
          <strong>Layout failed:</strong> <span>{layoutError}</span>
        </div>
      ) : null}
      <div className="graph-v2-canvas" data-testid="graph-flow">
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          nodeTypes={NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          onInit={(instance) => setFlow(instance)}
          onMoveEnd={() => {
            if (programmatic.current) {
              programmatic.current = false;
              return;
            }
            onViewportInteract?.();
            if (flow) storeViewport(trace.runId, flow.getViewport());
          }}
          fitView={false}
          minZoom={0.05}
          maxZoom={1.6}
          nodesConnectable={false}
          edgesFocusable
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={24} size={1} />
          <Controls showInteractive={false} />
          <MiniMap
            pannable
            zoomable
            nodeColor={(node) => {
              const data = node.data as unknown as RoundNodeData;
              if (data.container.error) return "#ff5d5d";
              if (data.container.active) return "#e2b341";
              return "#4f8cff";
            }}
          />
        </ReactFlow>
      </div>
      <p className="graph-v2-hint">
        Click a Round header to collapse or expand it. Click or focus a card (Enter/Space) to
        inspect its operation; cross-Round connectors select their relation or interaction.
      </p>
    </section>
  );
}
