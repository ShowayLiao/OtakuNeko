/**
 * Deterministic graph projection: trace facts in, ordered nodes/edges/rounds and a
 * complete text alternative out. Nothing here depends on layout or rendering, so the
 * same facts always produce the same graph model (and therefore the same input to ELK).
 *
 * V2-3 rules encoded here:
 *   - observed relations keep the direction the Host emitted; the UI-only data-flow
 *     arrow direction is stored separately (`arrowSource`/`arrowTarget`);
 *   - a relation is only `drawable` with both endpoints present AND durable evidence;
 *   - derived relations are created only from fixed, documented rules (see
 *     `GRAPH_DERIVED_RULES`), carry their own stable id and list their inputs;
 *   - Rounds come from `buildRounds` (durable attribution only).
 */
import type {
  EvidenceRef,
  MessagePhase,
  OperationKind,
  RelationKind,
  TraceOperation,
  TraceRelation,
  TimingBasis,
} from "../api/contract";
import {
  formatDurationMs,
  messagePhaseLabel,
  operationKindLabel,
  operationStateLabel,
  relationKindLabel,
  shortId,
  timingBasisLabel,
} from "../lib/format";
import type { Interaction, RelationBasis, RelationCategory } from "../lib/relations";
import {
  deriveInteractions,
  interactionSelectionId,
  relationBasis,
  relationCategory,
  relationIsDrawable,
} from "../lib/relations";
import type { TraceState } from "../stores/traceReducer";
import type { Round, RoundBasis } from "./rounds";
import { buildRounds } from "./rounds";

export interface GraphNode {
  id: string;
  runId: string;
  operationId: string;
  kind: OperationKind;
  label: string;
  state: string;
  roleLabel: string | null;
  startMs: number | null;
  endMs: number | null;
  durationMs: number | null;
  basis: TimingBasis;
  evidenceIds: string[];
  payloadSlotIds: string[];
  /** Human card title (e.g. "Model inference", tool action name); never a raw state. */
  title: string;
  /** Tool/action/capability name from durable operation ids or facts, when present. */
  toolName: string | null;
  /** Durable safe error code for failed operations, when present. */
  safeCode: string | null;
  /** Result count from operation facts, when the trace carries one. */
  resultCount: number | null;
  /** Token count from operation facts, when the trace carries one. */
  tokenCount: number | null;
  /** Round this operation belongs to, when durable attribution exists. */
  roundId: string | null;
  roundIndex: number | null;
  /** Interaction around this model call (only model operations). */
  interactionId: string | null;
  /** True only for the synthetic "collapsed round" node built by collapseGraphModel. */
  isRoundSummary?: boolean;
  summaryOfRoundId?: string;
  /** Complete readable representation, used by the text alternative. */
  text: string;
}

export interface GraphEdge {
  id: string;
  runId: string;
  /** Durable relation direction (what the Host recorded). */
  source: string;
  target: string;
  /** UI arrow direction: data flows toward the consumer (context -> model). */
  arrowSource: string;
  arrowTarget: string;
  relationId: string;
  kind: RelationKind;
  category: RelationCategory;
  basis: RelationBasis;
  label: string;
  messagePhase: MessagePhase | null;
  evidenceIds: string[];
  /** Both endpoints exist and the relation has durable evidence. */
  drawable: boolean;
  /** Fixed rule id for derived relations; null for observed Host relations. */
  derivedRule: string | null;
  /** Traceable inputs (operation ids, durable id facts, evidence ids). */
  inputs: string[];
}

export interface GraphTextRow {
  id: string;
  runId: string;
  kind: "operation" | "relation";
  text: string;
  evidenceIds: string[];
  payloadSlotIds: string[];
}

export interface GraphRound {
  roundId: string;
  index: number;
  runId: string;
  basis: RoundBasis;
  stepId: string | null;
  modelOperationId: string | null;
  /** Node ids of the round's members inside this projection (sorted). */
  nodeIds: string[];
  contextNodeIds: string[];
  toolNodeIds: string[];
  waitNodeIds: string[];
  startSequence: number;
  endSequence: number | null;
  state: string;
  open: boolean;
  active: boolean;
  error: boolean;
  /** Historical rounds start collapsed; active/error rounds stay expanded. */
  defaultCollapsed: boolean;
  collapsed: boolean;
  evidenceIds: string[];
  label: string;
  text: string;
}

export interface GraphModel {
  scope: "run" | "global";
  runIds: string[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  rounds: GraphRound[];
  interactions: Interaction[];
  textRows: GraphTextRow[];
  stats: {
    nodeCount: number;
    edgeCount: number;
    runCount: number;
    danglingRelationCount: number;
    roundCount: number;
    derivedEdgeCount: number;
    unevidencedRelationCount: number;
  };
}

/**
 * Fixed, documented rules for derived relations. A derived relation may only be
 * drawn when every listed input resolves to durable trace data.
 */
export const GRAPH_DERIVED_RULES: Readonly<Record<string, string>> = {
  model_call_id:
    "Two operations share the same durable model_call_id: the model call proposed the tool invocation. Evidence = both operations' journal evidence.",
};

const WAIT_KINDS: ReadonlySet<OperationKind> = new Set<OperationKind>([
  "approval_wait",
  "user_input_wait",
  "child_wait",
  "pause_wait",
  "reconciliation_wait",
  "compaction",
  "hook",
]);

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function evidenceIdsOf(evidence: readonly EvidenceRef[]): string[] {
  return evidence.flatMap((item) => (item.source === "journal_event" ? [item.event_id] : []));
}

function dedupeOperations(operations: readonly TraceOperation[]): TraceOperation[] {
  const byId = new Map<string, TraceOperation>();
  for (const operation of operations) byId.set(operation.operation_id, operation);
  return [...byId.values()];
}

function dedupeRelations(relations: readonly TraceRelation[]): TraceRelation[] {
  const byId = new Map<string, TraceRelation>();
  for (const relation of relations) byId.set(relation.relation_id, relation);
  return [...byId.values()];
}

function compareStrings(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

export function graphNodeId(runId: string, operationId: string): string {
  return `${runId}::${operationId}`;
}

export function graphEdgeId(runId: string, relationId: string): string {
  return `${runId}::${relationId}`;
}

/** Node id of the synthetic collapsed-round placeholder. */
export function graphRoundNodeId(roundId: string): string {
  return `round-node:${roundId}`;
}

export function operationTiming(operation: TraceOperation): {
  startMs: number | null;
  endMs: number | null;
  durationMs: number | null;
} {
  const startMs = parseTime(operation.timing.start_at);
  const endMs = parseTime(operation.timing.end_at);
  const durationMs =
    operation.timing.duration_ms ??
    (startMs !== null && endMs !== null ? Math.max(0, endMs - startMs) : null);
  return { startMs, endMs, durationMs };
}

function roleLabel(operation: TraceOperation): string | null {
  if (!operation.role) return null;
  const modelCallId = operation.role.model_call_id;
  return modelCallId ? `${operation.role.role}/${modelCallId}` : operation.role.role;
}

function requestCount(operation: TraceOperation): number | null {
  const value = operation.facts?.request_count ?? operation.facts?.call_count;
  return typeof value === "number" ? value : null;
}

const TOOL_NAME_KEYS = ["action_id", "capability_id", "tool"] as const;
const RESULT_COUNT_KEYS = [
  "result_count",
  "results",
  "item_count",
  "items",
  "observation_count",
  "match_count",
] as const;
const TOKEN_COUNT_KEYS = [
  "token_count",
  "tokens",
  "input_tokens",
  "output_tokens",
  "context_tokens",
  "total_tokens",
] as const;

function stringFact(operation: TraceOperation, key: string): string | null {
  const value = operation.facts?.[key];
  if (typeof value === "string" && value.length > 0) return value;
  const idValue = operation.ids[key];
  return typeof idValue === "string" && idValue.length > 0 ? idValue : null;
}

function toolNameOf(operation: TraceOperation): string | null {
  for (const key of TOOL_NAME_KEYS) {
    const value = stringFact(operation, key);
    if (value) return value;
  }
  return null;
}

/**
 * Tool identity recorded by the Host: capability plus action (e.g.
 * ``tmdb.search · read``). The bare action id alone ("read") is ambiguous, so
 * cards and details show the capability too; card titles stay id-only, never a
 * raw state word.
 */
export function toolDisplayLabel(operation: TraceOperation): string | null {
  const capability = stringFact(operation, "capability_id");
  const action = stringFact(operation, "action_id");
  if (capability && action) return `${capability} · ${action}`;
  return capability ?? action ?? toolNameOf(operation);
}

function numericFact(operation: TraceOperation, keys: readonly string[]): number | null {
  for (const key of keys) {
    const value = operation.facts?.[key];
    if (typeof value === "number" && Number.isFinite(value)) return value;
  }
  return null;
}

/** Display title for a Round card; deliberately avoids state words and raw ids. */
function cardTitle(operation: TraceOperation): string {
  switch (operation.kind) {
    case "context":
      return "Context snapshot";
    case "model":
      return "Model inference";
    case "tool":
      return toolDisplayLabel(operation) ?? "Tool call";
    case "compaction":
      return "Context compaction";
    case "approval_wait":
      return "Approval wait";
    case "user_input_wait":
      return "User input wait";
    case "pause_wait":
      return "Pause wait";
    case "child_wait": {
      const childRunId = operation.ids.child_run_id;
      return typeof childRunId === "string" && childRunId.length > 0
        ? `Child run ${childRunId}`
        : "Child run";
    }
    case "reconciliation_wait":
      return "Reconciliation wait";
    case "hook": {
      const point = operation.ids.point ?? operation.facts?.point;
      return typeof point === "string" && point.length > 0 ? `Hook ${point}` : "Lifecycle hook";
    }
    default:
      return operationKindLabel(operation.kind);
  }
}

function nodeText(node: GraphNode): string {
  const timing = [
    node.startMs === null ? "start=unknown" : `start=${new Date(node.startMs).toISOString()}`,
    node.endMs === null ? "end=open" : `end=${new Date(node.endMs).toISOString()}`,
    `duration=${formatDurationMs(node.durationMs)}`,
    `basis=${timingBasisLabel(node.basis)}`,
  ].join(" ");
  const evidence = node.evidenceIds.length > 0 ? node.evidenceIds.join(",") : "none";
  const slots = node.payloadSlotIds.length > 0 ? node.payloadSlotIds.join(",") : "none";
  const extra = [
    node.roundId ? `round=${node.roundId}` : "round=none",
    node.interactionId ? `interaction=${node.interactionId}` : "interaction=none",
  ].join(" ");
  return [
    `operation ${node.operationId}`,
    `kind=${node.kind} (${operationKindLabel(node.kind)})`,
    `state=${node.state} (${operationStateLabel(node.state)})`,
    node.roleLabel ? `role=${node.roleLabel}` : "role=none",
    timing,
    extra,
    `evidence=${evidence}`,
    `payloads=${slots}`,
  ].join(" ");
}

function buildNode(
  runId: string,
  operation: TraceOperation,
  rounds: readonly Round[],
  interactions: readonly Interaction[],
): GraphNode {
  const timing = operationTiming(operation);
  const round = rounds.find((item) => item.operationIds.includes(operation.operation_id)) ?? null;
  const interaction =
    operation.kind === "model"
      ? (interactions.find((item) => item.modelOperationId === operation.operation_id) ?? null)
      : null;
  const node: GraphNode = {
    id: graphNodeId(runId, operation.operation_id),
    runId,
    operationId: operation.operation_id,
    kind: operation.kind,
    label: `${operationKindLabel(operation.kind)} · ${operationStateLabel(operation.execution_state)}`,
    state: operation.execution_state,
    roleLabel: roleLabel(operation),
    startMs: timing.startMs,
    endMs: timing.endMs,
    durationMs: timing.durationMs,
    basis: operation.timing.basis,
    evidenceIds: evidenceIdsOf(operation.evidence),
    payloadSlotIds: operation.payload_slots.map((slot) =>
      typeof slot === "string" ? slot : slot.slot_id,
    ),
    title: cardTitle(operation),
    toolName: operation.kind === "tool" ? toolDisplayLabel(operation) : toolNameOf(operation),
    safeCode:
      typeof operation.safe_code === "string" && operation.safe_code.length > 0
        ? operation.safe_code
        : null,
    resultCount: numericFact(operation, RESULT_COUNT_KEYS),
    tokenCount: numericFact(operation, TOKEN_COUNT_KEYS),
    roundId: round?.roundId ?? null,
    roundIndex: round?.index ?? null,
    interactionId: interaction ? interactionSelectionId(operation.operation_id) : null,
    text: "",
  };
  node.text = nodeText(node);
  return node;
}

function roundText(round: Round): string {
  return [
    round.text,
    round.modelOperationId ? "" : "",
  ]
    .join(" ")
    .trim();
}

function buildGraphRound(round: Round, runId: string, nodesByOperation: ReadonlyMap<string, GraphNode>): GraphRound {
  const nodeIds: string[] = [];
  const contextNodeIds: string[] = [];
  const toolNodeIds: string[] = [];
  const waitNodeIds: string[] = [];
  for (const operationId of round.operationIds) {
    const node = nodesByOperation.get(operationId);
    if (!node) continue;
    nodeIds.push(node.id);
    if (node.kind === "context") contextNodeIds.push(node.id);
    else if (node.kind === "tool") toolNodeIds.push(node.id);
    else if (WAIT_KINDS.has(node.kind)) waitNodeIds.push(node.id);
  }
  nodeIds.sort(compareStrings);
  contextNodeIds.sort(compareStrings);
  toolNodeIds.sort(compareStrings);
  waitNodeIds.sort(compareStrings);
  const defaultCollapsed = !round.active && !round.error;
  return {
    roundId: round.roundId,
    index: round.index,
    runId,
    basis: round.basis,
    stepId: round.stepId,
    modelOperationId: round.modelOperationId,
    nodeIds,
    contextNodeIds,
    toolNodeIds,
    waitNodeIds,
    startSequence: round.startSequence,
    endSequence: round.endSequence,
    state: round.state,
    open: round.open,
    active: round.active,
    error: round.error,
    defaultCollapsed,
    collapsed: false,
    evidenceIds: round.evidenceIds,
    label: round.label,
    text: roundText(round),
  };
}

function connectingRelations(
  relations: readonly TraceRelation[],
  from: string,
  to: string,
): TraceRelation[] {
  return relations.filter(
    (relation) =>
      (relation.from_operation_id === from && relation.to_operation_id === to) ||
      (relation.from_operation_id === to && relation.to_operation_id === from),
  );
}

function modelCallIdOf(operation: TraceOperation): string | null {
  const fromIds = operation.ids.model_call_id;
  if (typeof fromIds === "string" && fromIds.length > 0) return fromIds;
  const fromRole = operation.role?.model_call_id;
  if (typeof fromRole === "string" && fromRole.length > 0) return fromRole;
  return null;
}

/** UI data-flow arrow direction: data flows toward its consumer. */
function arrowDirection(
  relation: TraceRelation,
  nodeByOperation: ReadonlyMap<string, GraphNode>,
): { source: string; target: string } {
  const fromNode = nodeByOperation.get(relation.from_operation_id);
  const toNode = nodeByOperation.get(relation.to_operation_id);
  if (relation.kind === "context_input" && fromNode && toNode) {
    const contextFirst =
      fromNode.kind === "context" && toNode.kind !== "context"
        ? { source: fromNode.id, target: toNode.id }
        : toNode.kind === "context" && fromNode.kind !== "context"
          ? { source: toNode.id, target: fromNode.id }
          : null;
    if (contextFirst) return contextFirst;
  }
  return {
    source: graphNodeId(relation.run_id, relation.from_operation_id),
    target: graphNodeId(relation.run_id, relation.to_operation_id),
  };
}

interface DerivedEdgeSpec {
  from: GraphNode;
  to: GraphNode;
  rule: string;
  kind: RelationKind;
  relationId: string;
  inputs: string[];
}

function deriveEdges(
  runId: string,
  operations: readonly TraceOperation[],
  relations: readonly TraceRelation[],
  nodeByOperation: ReadonlyMap<string, GraphNode>,
  interactions: readonly Interaction[],
): DerivedEdgeSpec[] {
  const specs: DerivedEdgeSpec[] = [];
  const modelByCallId = new Map<string, GraphNode>();
  for (const interaction of interactions) {
    const node = nodeByOperation.get(interaction.modelOperationId);
    if (node) modelByCallId.set(interaction.modelCallId, node);
  }
  for (const operation of operations) {
    if (operation.kind !== "tool") continue;
    const toolNode = nodeByOperation.get(operation.operation_id);
    if (!toolNode) continue;
    const modelCallId = modelCallIdOf(operation);
    if (!modelCallId) continue;
    const modelNode = modelByCallId.get(modelCallId);
    if (!modelNode) continue;
    const observed = connectingRelations(
      relations,
      modelNode.operationId,
      toolNode.operationId,
    ).some((relation) => relation.evidence.length > 0);
    if (observed) continue;
    const modelTraceable =
      modelNode.evidenceIds.length > 0 || modelNode.startMs !== null;
    const toolTraceable = toolNode.evidenceIds.length > 0 || toolNode.endMs !== null;
    if (!modelTraceable || !toolTraceable) continue;
    specs.push({
      from: modelNode,
      to: toolNode,
      rule: "model_call_id",
      kind: "model_proposed",
      relationId: `derived:model_call_id:${runId}:${modelNode.operationId}:${toolNode.operationId}`,
      inputs: [
        modelNode.operationId,
        toolNode.operationId,
        `model_call_id:${modelCallId}`,
        ...modelNode.evidenceIds,
        ...toolNode.evidenceIds,
      ],
    });
  }
  return specs.sort((left, right) => compareStrings(left.relationId, right.relationId));
}

/**
 * Project one run, or many runs side by side. Nodes always carry a run-qualified ID so
 * a global projection cannot alias two runs' operations.
 */
export function projectGraph(
  traces: readonly TraceState[],
  scope: "run" | "global" = "run",
): GraphModel {
  const orderedTraces = traces
    .slice()
    .sort((left, right) => compareStrings(left.runId, right.runId));
  const nodes: GraphNode[] = [];
  const edges: GraphEdge[] = [];
  const rounds: GraphRound[] = [];
  const interactions: Interaction[] = [];
  const textRows: GraphTextRow[] = [];
  let danglingRelationCount = 0;
  let derivedEdgeCount = 0;
  let unevidencedRelationCount = 0;

  orderedTraces.forEach((trace) => {
    const operations = dedupeOperations(trace.operations).sort((left, right) =>
      compareStrings(left.operation_id, right.operation_id),
    );
    const relations = dedupeRelations(trace.relations).sort((left, right) =>
      compareStrings(left.relation_id, right.relation_id),
    );
    const knownIds = new Set(operations.map((operation) => operation.operation_id));
    const traceRounds = buildRounds(trace);
    const traceInteractions = deriveInteractions(operations, relations);
    interactions.push(...traceInteractions);

    const runNodes: GraphNode[] = [];
    for (const operation of operations) {
      const node = buildNode(trace.runId, operation, traceRounds, traceInteractions);
      runNodes.push(node);
      nodes.push(node);
      textRows.push({
        id: node.id,
        runId: trace.runId,
        kind: "operation",
        text: node.text,
        evidenceIds: node.evidenceIds,
        payloadSlotIds: node.payloadSlotIds,
      });
    }
    const nodeByOperation = new Map(runNodes.map((node) => [node.operationId, node]));

    for (const relation of relations) {
      if (!knownIds.has(relation.from_operation_id) || !knownIds.has(relation.to_operation_id)) {
        danglingRelationCount += 1;
        continue;
      }
      const evidenceIds = evidenceIdsOf(relation.evidence);
      const basis = relationBasis(relation);
      const category = relationCategory(relation.kind).category;
      const drawable = relationIsDrawable(relation, knownIds);
      if (!drawable) unevidencedRelationCount += 1;
      const arrow = arrowDirection(relation, nodeByOperation);
      const edge: GraphEdge = {
        id: graphEdgeId(trace.runId, relation.relation_id),
        runId: trace.runId,
        source: graphNodeId(trace.runId, relation.from_operation_id),
        target: graphNodeId(trace.runId, relation.to_operation_id),
        arrowSource: arrow.source,
        arrowTarget: arrow.target,
        relationId: relation.relation_id,
        kind: relation.kind,
        category,
        basis,
        label: relationKindLabel(relation.kind),
        messagePhase: relation.message_phase ?? null,
        evidenceIds,
        drawable,
        derivedRule: null,
        inputs: [relation.from_operation_id, relation.to_operation_id, ...evidenceIds],
      };
      edges.push(edge);
      const phase = relation.message_phase ? ` phase=${messagePhaseLabel(relation.message_phase)}` : "";
      textRows.push({
        id: edge.id,
        runId: trace.runId,
        kind: "relation",
        text: [
          `relation ${relation.relation_id}`,
          `kind=${relation.kind} (${relationKindLabel(relation.kind)})`,
          `category=${category}`,
          `basis=${basis}`,
          `from=${relation.from_operation_id}`,
          `to=${relation.to_operation_id}${phase}`,
          relation.occurred_at ? `occurred_at=${relation.occurred_at}` : "occurred_at=unknown",
          `evidence=${evidenceIds.length > 0 ? evidenceIds.join(",") : "none"}`,
          drawable ? "drawable=yes" : "drawable=no",
        ].join(" "),
        evidenceIds,
        payloadSlotIds: [],
      });
    }

    for (const spec of deriveEdges(
      trace.runId,
      operations,
      relations,
      nodeByOperation,
      traceInteractions,
    )) {
      derivedEdgeCount += 1;
      const evidenceIds = [...new Set([...spec.from.evidenceIds, ...spec.to.evidenceIds])].sort(
        compareStrings,
      );
      const category = relationCategory(spec.kind).category;
      const edge: GraphEdge = {
        id: graphEdgeId(trace.runId, spec.relationId),
        runId: trace.runId,
        source: spec.from.id,
        target: spec.to.id,
        arrowSource: spec.from.id,
        arrowTarget: spec.to.id,
        relationId: spec.relationId,
        kind: spec.kind,
        category,
        basis: "derived",
        label: `${relationKindLabel(spec.kind)} · derived`,
        messagePhase: null,
        evidenceIds,
        drawable: true,
        derivedRule: spec.rule,
        inputs: [...new Set(spec.inputs)].sort(compareStrings),
      };
      edges.push(edge);
      textRows.push({
        id: edge.id,
        runId: trace.runId,
        kind: "relation",
        text: [
          `derived relation ${spec.relationId}`,
          `kind=${spec.kind} (${relationKindLabel(spec.kind)})`,
          `category=${category}`,
          `basis=derived`,
          `rule=${spec.rule}`,
          `from=${spec.from.operationId}`,
          `to=${spec.to.operationId}`,
          `inputs=${edge.inputs.join(",")}`,
          `evidence=${evidenceIds.join(",")}`,
          "drawable=yes",
        ].join(" "),
        evidenceIds,
        payloadSlotIds: [],
      });
    }

    for (const round of traceRounds) {
      rounds.push(buildGraphRound(round, trace.runId, nodeByOperation));
    }
  });

  return {
    scope,
    runIds: orderedTraces.map((trace) => trace.runId),
    nodes,
    edges,
    rounds,
    interactions,
    textRows,
    stats: {
      nodeCount: nodes.length,
      edgeCount: edges.length,
      runCount: orderedTraces.length,
      danglingRelationCount,
      roundCount: rounds.length,
      derivedEdgeCount,
      unevidencedRelationCount,
    },
  };
}

export function graphTextAlternative(model: GraphModel): string {
  return [
    ...model.rounds.map((round) => `round ${round.roundId} label="${round.label}"`),
    ...model.textRows.map((row) => row.text),
  ].join("\n");
}

/**
 * Collapse historical Rounds into one synthetic node each. Pure and deterministic:
 * the layout consumes this filtered model, while the text alternative keeps using the
 * full projection.
 */
export function collapseGraphModel(
  model: GraphModel,
  collapsedRoundIds: ReadonlySet<string>,
): GraphModel {
  if (collapsedRoundIds.size === 0) return model;
  const roundByOperation = new Map<string, GraphRound>();
  for (const round of model.rounds) {
    for (const nodeId of round.nodeIds) roundByOperation.set(nodeId, round);
  }
  const summaryByRound = new Map<string, GraphNode>();
  const nodes: GraphNode[] = [];
  for (const node of model.nodes) {
    const round = roundByOperation.get(node.id);
    if (round && collapsedRoundIds.has(round.roundId)) {
      if (!summaryByRound.has(round.roundId)) {
        const summary: GraphNode = {
          id: graphRoundNodeId(round.roundId),
          runId: node.runId,
          operationId: round.modelOperationId ?? round.roundId,
          kind: "run",
          label: `Round ${String(round.index).padStart(2, "0")} · ${round.nodeIds.length} ops`,
          state: round.state,
          roleLabel: round.error ? "round · error" : round.active ? "round · active" : "round",
          startMs: null,
          endMs: null,
          durationMs: null,
          basis: "unknown",
          evidenceIds: round.evidenceIds,
          payloadSlotIds: [],
          title: `Round ${String(round.index).padStart(2, "0")}`,
          toolName: null,
          safeCode: null,
          resultCount: null,
          tokenCount: null,
          roundId: round.roundId,
          roundIndex: round.index,
          interactionId: null,
          isRoundSummary: true,
          summaryOfRoundId: round.roundId,
          text: `collapsed round ${round.roundId} operations=${round.nodeIds.join(",")}`,
        };
        summaryByRound.set(round.roundId, summary);
        nodes.push(summary);
      }
      continue;
    }
    nodes.push(node);
  }
  const nodeIds = new Set(nodes.map((node) => node.id));
  const remap = (nodeId: string): string => {
    const round = roundByOperation.get(nodeId);
    if (!round || !collapsedRoundIds.has(round.roundId)) return nodeId;
    return graphRoundNodeId(round.roundId);
  };
  const edges: GraphEdge[] = [];
  for (const edge of model.edges) {
    const source = remap(edge.source);
    const target = remap(edge.target);
    if (source === target) continue;
    if (!nodeIds.has(source) || !nodeIds.has(target)) continue;
    edges.push({ ...edge, source, target, arrowSource: remap(edge.arrowSource), arrowTarget: remap(edge.arrowTarget) });
  }
  const rounds = model.rounds.map((round) => {
    if (!collapsedRoundIds.has(round.roundId)) return round;
    const summary = summaryByRound.get(round.roundId);
    return {
      ...round,
      collapsed: true,
      nodeIds: summary ? [summary.id] : [],
      contextNodeIds: [],
      toolNodeIds: [],
      waitNodeIds: [],
    };
  });
  return {
    ...model,
    nodes,
    edges,
    rounds,
    textRows: model.textRows,
    stats: {
      ...model.stats,
      nodeCount: nodes.length,
      edgeCount: edges.length,
    },
  };
}

/** Bounding box of one run's laid-out nodes; used to prove global layouts do not overlap. */
export function runBounds(
  nodes: readonly { id: string; runId: string; x?: number; y?: number; width?: number; height?: number }[],
  runId: string,
): { left: number; top: number; right: number; bottom: number } | null {
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (const node of nodes) {
    if (node.runId !== runId) continue;
    left = Math.min(left, node.x ?? 0);
    top = Math.min(top, node.y ?? 0);
    right = Math.max(right, (node.x ?? 0) + (node.width ?? 0));
    bottom = Math.max(bottom, (node.y ?? 0) + (node.height ?? 0));
  }
  if (!Number.isFinite(left)) return null;
  return { left, top, right, bottom };
}

export function describeOperation(operation: TraceOperation): string {
  const timing = operationTiming(operation);
  const requests = requestCount(operation);
  return [
    operationKindLabel(operation.kind),
    operation.kind === "tool" ? toolDisplayLabel(operation) : null,
    operation.execution_state,
    `duration=${formatDurationMs(timing.durationMs)}`,
    requests !== null ? `calls=${requests}` : null,
    shortId(operation.operation_id),
  ]
    .filter((part): part is string => part !== null)
    .join(" · ");
}
