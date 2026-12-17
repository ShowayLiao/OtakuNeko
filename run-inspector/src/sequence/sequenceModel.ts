/**
 * Vertical sequence model (V2-5).
 *
 * Everything is derived from durable trace facts:
 *   - participants exist only when the trace has an operation of the matching kind;
 *   - activation bars cover the evidence-backed sequence range of one operation;
 *   - messages come from observed relations, or from the documented derived rule
 *     `tool_invocation` (a tool op that carries the model call's `model_call_id`);
 *   - concurrency fragments (PAR) require provable overlap of durable sequence ranges
 *     of tool operations in the same Round — being in one batch/Step proves nothing;
 *   - approval/WAIT/resume/child REF/ALT fragments require their own durable evidence.
 *
 * Ordering: durable start sequence, then start timestamp, then stable id; untimed facts
 * go last, ordered by id, and never borrow a position from a neighbour.
 */
import type {
  MessagePhase,
  OperationKind,
  RelationKind,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import {
  formatDurationMs,
  messagePhaseLabel,
  operationKindLabel,
  operationStateLabel,
  relationKindLabel,
} from "../lib/format";
import type { RelationBasis, RelationCategory } from "../lib/relations";
import {
  deriveInteractions,
  interactionSelectionId,
  relationBasis,
  relationCategory,
} from "../lib/relations";
import type { TraceState } from "../stores/traceReducer";
import type { Round } from "../graph/rounds";
import {
  ACTIVE_OPERATION_STATES,
  buildRounds,
  ERROR_OPERATION_STATES,
  isErrorOperationState,
  operationSequences,
  roundForOperation,
} from "../graph/rounds";

export type SequenceParticipantKind =
  | "runtime"
  | "context"
  | "model"
  | "executor"
  | "reviewer"
  | "user"
  | "hook"
  | "subagent";

export interface SequenceParticipant {
  id: SequenceParticipantKind;
  label: string;
  /** Temporary visual tracks used to separate same-name invocations. */
  tracks: number;
  operationIds: string[];
}

export const SEQUENCE_PARTICIPANTS: readonly { id: SequenceParticipantKind; label: string }[] = [
  { id: "runtime", label: "Runtime" },
  { id: "context", label: "Context" },
  { id: "model", label: "Model" },
  { id: "executor", label: "Executor" },
  { id: "reviewer", label: "Reviewer" },
  { id: "user", label: "User" },
  { id: "hook", label: "Hook" },
  { id: "subagent", label: "Subagent" },
];

const PARTICIPANT_BY_KIND: Readonly<Record<OperationKind, SequenceParticipantKind>> = {
  run: "runtime",
  context: "context",
  compaction: "context",
  model: "model",
  tool: "executor",
  hook: "hook",
  approval_wait: "user",
  user_input_wait: "user",
  pause_wait: "runtime",
  reconciliation_wait: "runtime",
  child_wait: "subagent",
};

export interface SequenceActivation {
  id: string;
  operationId: string;
  participantId: SequenceParticipantKind;
  track: number;
  kind: OperationKind;
  name: string;
  state: string;
  startSequence: number | null;
  endSequence: number | null;
  timed: boolean;
  open: boolean;
  openLabel: string;
  /**
   * A single durable evidence point (start === end): render a milestone marker
   * instead of an invented interval. `startBasis` records where the start came
   * from so an `intent_recorded` state is never mistaken for real execution.
   */
  milestone: boolean;
  startBasis: "evidence" | "intent" | "untimed";
  rangeLabel: string;
  startAt: string | null;
  endAt: string | null;
  durationMs: number | null;
  attempt: number | null;
  invocationId: string | null;
  stepId: string | null;
  roundId: string | null;
  evidenceIds: string[];
  payloadSlotIds: string[];
  label: string;
  text: string;
}

export type SequenceMessageKind =
  | "request"
  | "return"
  | "exception"
  | "approval"
  | "wait"
  | "resume"
  | "child"
  | "note";

export interface SequenceMessage {
  id: string;
  kind: SequenceMessageKind;
  /** Rendering style: request solid, return dashed, exception dashed + icon basis. */
  style: "solid" | "dashed";
  fromParticipant: SequenceParticipantKind;
  toParticipant: SequenceParticipantKind;
  fromOperationId: string | null;
  toOperationId: string | null;
  relationId: string | null;
  interactionId: string | null;
  category: RelationCategory;
  basis: RelationBasis;
  label: string;
  sequence: number | null;
  evidenceIds: string[];
  roundId: string | null;
  derivedRule: string | null;
  text: string;
}

export interface SequenceEventMarker {
  id: string;
  eventId: string;
  sequence: number;
  eventType: string;
  occurredAt: string;
  kind: "resumed" | "continued" | "other";
  label: string;
}

export interface SequenceStepBand {
  stepId: string;
  fromSequence: number;
  toSequence: number;
}

export interface SequenceRound {
  roundId: string;
  index: number;
  label: string;
  startSequence: number;
  endSequence: number | null;
  open: boolean;
  active: boolean;
  error: boolean;
  collapsedByDefault: boolean;
}

export type SequenceFragmentKind =
  | "loop"
  | "par"
  | "alt"
  | "wait"
  | "approval"
  | "resume"
  | "ref";

export interface SequenceFragment {
  id: string;
  kind: SequenceFragmentKind;
  label: string;
  roundId: string | null;
  fromSequence: number;
  toSequence: number;
  operationIds: string[];
  evidenceIds: string[];
  /** Why this fragment is allowed to exist, in durable facts. */
  proof: string;
  text: string;
}

export interface SequenceModel {
  participants: SequenceParticipant[];
  activations: SequenceActivation[];
  messages: SequenceMessage[];
  steps: SequenceStepBand[];
  rounds: SequenceRound[];
  fragments: SequenceFragment[];
  markers: SequenceEventMarker[];
  maxSequence: number;
  textRows: string[];
  stats: {
    activationCount: number;
    messageCount: number;
    participantCount: number;
    roundCount: number;
    fragmentCount: number;
    markerCount: number;
  };
}

function compareIds(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function uniqueSorted(values: readonly string[]): string[] {
  return [...new Set(values)].sort(compareIds);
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

function eventIdsOf(refs: readonly { source: string; event_id?: string }[]): string[] {
  const ids: string[] = [];
  for (const ref of refs) {
    if (ref.source === "journal_event" && typeof ref.event_id === "string") ids.push(ref.event_id);
  }
  return ids;
}

function participantOf(operation: TraceOperation): SequenceParticipantKind {
  if (operation.kind === "model" && operation.role?.role === "review") return "reviewer";
  return PARTICIPANT_BY_KIND[operation.kind];
}

function toolNameOf(operation: TraceOperation): string {
  const read = (key: string): string | null => {
    const fromFacts = operation.facts?.[key];
    if (typeof fromFacts === "string" && fromFacts.length > 0) return fromFacts;
    const fromIds = operation.ids[key];
    return typeof fromIds === "string" && fromIds.length > 0 ? fromIds : null;
  };
  const capability = read("capability_id");
  const action = read("action_id");
  if (capability && action) return `${capability} · ${action}`;
  const candidates = [
    capability ?? action,
    operation.facts?.tool,
    operation.facts?.tool_name,
    operation.ids.tool,
    operation.ids.tool_name,
  ];
  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate.length > 0) return candidate;
  }
  return operationKindLabel(operation.kind);
}

function attemptOf(operation: TraceOperation): number | null {
  const value = operation.facts?.attempt;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function invocationIdOf(operation: TraceOperation): string | null {
  const value = operation.ids.invocation_id;
  return typeof value === "string" && value.length > 0 ? value : null;
}

function stepIdOf(operation: TraceOperation): string | null {
  const value = operation.ids.step_id;
  return typeof value === "string" && value.length > 0 ? value : null;
}

function modelCallIdOf(operation: TraceOperation): string | null {
  const fromIds = operation.ids.model_call_id;
  if (typeof fromIds === "string" && fromIds.length > 0) return fromIds;
  const fromRole = operation.role?.model_call_id;
  if (typeof fromRole === "string" && fromRole.length > 0) return fromRole;
  return null;
}

function activationName(operation: TraceOperation): string {
  switch (operation.kind) {
    case "model":
      return operation.role?.role === "review" ? "review model" : "model call";
    case "tool":
      return toolNameOf(operation);
    case "context":
      return "context snapshot";
    case "compaction":
      return "compaction";
    case "hook":
      return typeof operation.facts?.hook_point === "string"
        ? `hook ${operation.facts.hook_point}`
        : "hook";
    case "approval_wait":
      return "approval wait";
    case "user_input_wait":
      return "user input wait";
    case "child_wait":
      return "child run";
    case "pause_wait":
      return "pause";
    case "reconciliation_wait":
      return "reconciliation";
    case "run":
    default:
      return operationKindLabel(operation.kind);
  }
}

function buildActivation(
  operation: TraceOperation,
  roundId: string | null,
  track: number,
): SequenceActivation {
  const range = operationSequences(operation);
  const startAt = operation.timing.start_at ?? null;
  const endAt = operation.timing.end_at ?? null;
  const durationMs =
    operation.timing.duration_ms ??
    (() => {
      const start = parseTime(startAt);
      const end = parseTime(endAt);
      return start !== null && end !== null ? Math.max(0, end - start) : null;
    })();
  const name = activationName(operation);
  const attempt = attemptOf(operation);
  const label = [
    name,
    operationStateLabel(operation.execution_state),
    range.open ? "open" : null,
    attempt !== null ? `attempt ${attempt}` : null,
  ]
    .filter((part): part is string => part !== null)
    .join(" · ");
  const evidenceIds = uniqueSorted(eventIdsOf(operation.evidence));
  const startSequence = range.startSequence;
  const endSequence = range.endSequence;
  const milestone = startSequence !== null && endSequence === startSequence;
  const startBasis: SequenceActivation["startBasis"] =
    startSequence === null
      ? "untimed"
      : operation.execution_state === "intent_recorded"
        ? "intent"
        : "evidence";
  const rangeLabel =
    startSequence === null
      ? "untimed"
      : endSequence === null || range.open
        ? `#${startSequence} → open`
        : startSequence === endSequence
          ? `#${startSequence} · point`
          : `#${startSequence}–${endSequence}`;
  return {
    id: operation.operation_id,
    operationId: operation.operation_id,
    participantId: participantOf(operation),
    track,
    kind: operation.kind,
    name,
    state: operation.execution_state,
    startSequence,
    endSequence,
    timed: startSequence !== null,
    open: range.open,
    openLabel: range.open ? "in flight / open" : "closed",
    milestone,
    startBasis,
    rangeLabel,
    startAt,
    endAt,
    durationMs,
    attempt,
    invocationId: invocationIdOf(operation),
    stepId: stepIdOf(operation),
    roundId,
    evidenceIds,
    payloadSlotIds: operation.payload_slots.map((slot) =>
      typeof slot === "string" ? slot : slot.slot_id,
    ),
    label,
    text: [
      `operation ${operation.operation_id}`,
      `participant=${participantOf(operation)}`,
      `name=${name}`,
      `kind=${operation.kind}`,
      `state=${operation.execution_state}`,
      startSequence === null ? "start=untimed" : `start=${startSequence}`,
      endSequence === null ? "end=open" : `end=${endSequence}`,
      `duration=${formatDurationMs(durationMs)}`,
      attempt !== null ? `attempt=${attempt}` : "attempt=none",
      invocationIdOf(operation) ? `invocation=${invocationIdOf(operation)}` : "invocation=none",
      `basis=${startBasis}${milestone ? " milestone" : ""}`,
      roundId ? `round=${roundId}` : "round=none",
      `evidence=${evidenceIds.length > 0 ? evidenceIds.join(",") : "none"}`,
    ].join(" "),
  };
}

function assignTracks(
  operations: readonly TraceOperation[],
  activations: Map<string, SequenceActivation>,
): Map<SequenceParticipantKind, number> {
  const tracksByParticipant = new Map<SequenceParticipantKind, number>();
  const names = new Map<string, number>();
  for (const operation of operations) {
    const participant = participantOf(operation);
    const name = activationName(operation);
    const key = `${participant}:${name}`;
    const ordinal = names.get(key) ?? 0;
    names.set(key, ordinal + 1);
    const track = ordinal === 0 ? 0 : 1;
    activations.get(operation.operation_id)!.track = track;
    tracksByParticipant.set(
      participant,
      Math.max(tracksByParticipant.get(participant) ?? 0, track + 1),
    );
  }
  return tracksByParticipant;
}

interface MessageSpec {
  id: string;
  kind: SequenceMessageKind;
  style: "solid" | "dashed";
  from: TraceOperation | null;
  to: TraceOperation | null;
  relation: TraceRelation | null;
  label: string;
  sequence: number | null;
  evidenceIds: string[];
  derivedRule: string | null;
  interactionId: string | null;
}

const MESSAGE_KIND_BY_RELATION: Partial<
  Record<RelationKind, { kind: SequenceMessageKind; style: "solid" | "dashed" }>
> = {
  context_input: { kind: "request", style: "solid" },
  model_proposed: { kind: "request", style: "solid" },
  reviewed: { kind: "request", style: "solid" },
  requested_wait: { kind: "approval", style: "solid" },
  resolved_wait: { kind: "approval", style: "dashed" },
  resumes: { kind: "resume", style: "dashed" },
  continues: { kind: "note", style: "dashed" },
  reconciles: { kind: "note", style: "dashed" },
};

function phaseMessageKind(
  phase: MessagePhase,
  error: boolean,
): { kind: SequenceMessageKind; style: "solid" | "dashed" } {
  if (phase === "request_handoff") return { kind: "request", style: "solid" };
  if (error) return { kind: "exception", style: "dashed" };
  return { kind: "return", style: "dashed" };
}

function relationSequence(relation: TraceRelation): number | null {
  const sequences = relation.evidence
    .map((ref) => (ref.source === "journal_event" ? ref.sequence : undefined))
    .filter((value): value is number => typeof value === "number");
  return sequences.length > 0 ? Math.min(...sequences) : null;
}

function buildMessage(
  spec: MessageSpec,
  operationById: ReadonlyMap<string, TraceOperation>,
  roundByOperation: ReadonlyMap<string, Round>,
): SequenceMessage | null {
  const from = spec.from ?? (spec.relation ? operationById.get(spec.relation.from_operation_id) ?? null : null);
  const to = spec.to ?? (spec.relation ? operationById.get(spec.relation.to_operation_id) ?? null : null);
  if (!from || !to) return null;
  const fromParticipant = participantOf(from);
  const toParticipant = participantOf(to);
  const round =
    roundByOperation.get(from.operation_id) ?? roundByOperation.get(to.operation_id) ?? null;
  const category = spec.relation
    ? relationCategory(spec.relation.kind).category
    : "data_flow";
  const evidenceIds =
    spec.evidenceIds.length > 0
      ? uniqueSorted(spec.evidenceIds)
      : uniqueSorted([
          ...eventIdsOf(from.evidence),
          ...eventIdsOf(to.evidence),
        ]);
  return {
    id: spec.id,
    kind: spec.kind,
    style: spec.style,
    fromParticipant,
    toParticipant,
    fromOperationId: from.operation_id,
    toOperationId: to.operation_id,
    relationId: spec.relation?.relation_id ?? null,
    interactionId: spec.interactionId,
    category,
    basis: spec.relation ? relationBasis(spec.relation) : "derived",
    label: spec.label,
    sequence: spec.sequence,
    evidenceIds,
    roundId: round?.roundId ?? null,
    derivedRule: spec.derivedRule,
    text: [
      `message ${spec.id}`,
      `kind=${spec.kind}`,
      `style=${spec.style}`,
      `from=${fromParticipant}/${from.operation_id}`,
      `to=${toParticipant}/${to.operation_id}`,
      spec.sequence === null ? "sequence=untimed" : `sequence=${spec.sequence}`,
      spec.relation ? `relation=${spec.relation.relation_id}` : "relation=none",
      spec.derivedRule ? `rule=${spec.derivedRule}` : "rule=none",
      `evidence=${evidenceIds.length > 0 ? evidenceIds.join(",") : "none"}`,
    ].join(" "),
  };
}

function errorState(state: string): boolean {
  return ERROR_OPERATION_STATES.has(state);
}

/** True when two durable ranges prove they were in flight at the same time. */
function provableOverlap(
  left: SequenceActivation,
  right: SequenceActivation,
): { proof: string } | null {
  if (!left.timed || !right.timed) return null;
  const leftStart = left.startSequence;
  const leftEnd = left.endSequence;
  const rightStart = right.startSequence;
  const rightEnd = right.endSequence;
  if (leftStart === null || leftEnd === null || rightStart === null || rightEnd === null) {
    return null;
  }
  const [firstStart, firstEnd, secondStart] =
    leftStart <= rightStart
      ? [leftStart, leftEnd, rightStart]
      : [rightStart, rightEnd, leftStart];
  if (firstStart === secondStart) return null;
  if (secondStart < firstEnd) {
    return {
      proof: `durable overlap ${left.operationId}[${leftStart},${leftEnd}] ∩ ${right.operationId}[${rightStart},${rightEnd}]`,
    };
  }
  return null;
}

function parFragments(
  activations: readonly SequenceActivation[],
): SequenceFragment[] {
  const byRound = new Map<string, SequenceActivation[]>();
  for (const activation of activations) {
    if (activation.kind !== "tool" || !activation.roundId) continue;
    const list = byRound.get(activation.roundId) ?? [];
    list.push(activation);
    byRound.set(activation.roundId, list);
  }
  const fragments: SequenceFragment[] = [];
  for (const [roundId, tools] of [...byRound.entries()].sort((left, right) =>
    compareIds(left[0], right[0]),
  )) {
    const sorted = tools
      .slice()
      .sort(
        (left, right) =>
          (left.startSequence ?? 0) - (right.startSequence ?? 0) ||
          compareIds(left.operationId, right.operationId),
      );
    let cluster: SequenceActivation[] = [];
    let clusterEnd = -Infinity;
    const flush = (): void => {
      if (cluster.length < 2) {
        cluster = [];
        clusterEnd = -Infinity;
        return;
      }
      const proofs: string[] = [];
      for (let index = 1; index < cluster.length; index += 1) {
        const overlap = provableOverlap(cluster[index - 1]!, cluster[index]!);
        if (overlap) proofs.push(overlap.proof);
      }
      if (proofs.length === 0) {
        cluster = [];
        clusterEnd = -Infinity;
        return;
      }
      const start = Math.min(...cluster.map((item) => item.startSequence ?? Infinity));
      const end = Math.max(...cluster.map((item) => item.endSequence ?? -Infinity));
      fragments.push({
        id: `fragment:par:${roundId}:${cluster.map((item) => item.operationId).join(",")}`,
        kind: "par",
        label: `par · ${cluster.length} tool invocations in flight together`,
        roundId,
        fromSequence: start,
        toSequence: end,
        operationIds: cluster.map((item) => item.operationId).sort(compareIds),
        evidenceIds: uniqueSorted(cluster.flatMap((item) => item.evidenceIds)),
        proof: proofs.join("; "),
        text: `fragment par round=${roundId} operations=${cluster.map((item) => item.operationId).join(",")} proof=${proofs.join("; ")}`,
      });
      cluster = [];
      clusterEnd = -Infinity;
    };
    for (const tool of sorted) {
      if (cluster.length === 0) {
        cluster = [tool];
        clusterEnd = tool.endSequence ?? Infinity;
        continue;
      }
      const overlap = provableOverlap(cluster[0]!, tool);
      if (overlap && (tool.startSequence ?? 0) < clusterEnd) {
        cluster.push(tool);
        clusterEnd = Math.max(clusterEnd, tool.endSequence ?? clusterEnd);
      } else {
        flush();
        cluster = [tool];
        clusterEnd = tool.endSequence ?? Infinity;
      }
    }
    flush();
  }
  return fragments;
}

function specialFragments(
  operations: readonly TraceOperation[],
  relations: readonly TraceRelation[],
  rounds: readonly Round[],
  maxSequence: number,
): SequenceFragment[] {
  const fragments: SequenceFragment[] = [];
  const operationById = new Map(operations.map((operation) => [operation.operation_id, operation]));
  const resumesRelations = relations.filter((relation) => relation.kind === "resumes");
  for (const operation of operations) {
    const range = operationSequences(operation);
    const round = roundForOperation(rounds, operation.operation_id);
    if (
      (operation.kind === "approval_wait" ||
        operation.kind === "user_input_wait" ||
        operation.kind === "pause_wait") &&
      range.open &&
      range.startSequence !== null
    ) {
      const approval = operation.kind === "approval_wait";
      fragments.push({
        id: `fragment:${approval ? "approval" : "wait"}:${operation.operation_id}`,
        kind: approval ? "approval" : "wait",
        label: approval ? "approval pending" : "WAIT open · resume pending",
        roundId: round?.roundId ?? null,
        fromSequence: range.startSequence,
        toSequence: maxSequence,
        operationIds: [operation.operation_id],
        evidenceIds: uniqueSorted(eventIdsOf(operation.evidence)),
        proof: `open ${operation.kind} ${operation.operation_id} since sequence ${range.startSequence}`,
        text: `fragment ${approval ? "approval" : "wait"} operation=${operation.operation_id} open=true`,
      });
    }
    if (operation.kind === "child_wait") {
      const childRunId = operation.ids.child_run_id;
      const childOf = relations.find(
        (relation) =>
          relation.kind === "child_of" &&
          (relation.to_operation_id === operation.operation_id ||
            relation.from_operation_id === operation.operation_id),
      );
      const childResume = resumesRelations.find(
        (relation) =>
          relation.to_operation_id === operation.operation_id ||
          relation.from_operation_id === operation.operation_id,
      );
      if (typeof childRunId === "string" && (childOf || childResume || operation.evidence.length > 0)) {
        fragments.push({
          id: `fragment:ref:${operation.operation_id}`,
          kind: "ref",
          label: `ref · child run ${childRunId}`,
          roundId: round?.roundId ?? null,
          fromSequence: range.startSequence ?? maxSequence,
          toSequence: range.endSequence ?? maxSequence,
          operationIds: [operation.operation_id],
          evidenceIds: uniqueSorted([
            ...eventIdsOf(operation.evidence),
            ...(childOf ? eventIdsOf(childOf.evidence) : []),
            ...(childResume ? eventIdsOf(childResume.evidence) : []),
          ]),
          proof: childOf
            ? `child_of relation ${childOf.relation_id}`
            : `authorized child run id ${childRunId}`,
          text: `fragment ref operation=${operation.operation_id} child_run=${childRunId}`,
        });
      }
    }
    const branch = operation.facts?.branch;
    if (
      typeof branch === "string" &&
      branch.length > 0 &&
      operation.evidence.length > 0 &&
      range.startSequence !== null
    ) {
      fragments.push({
        id: `fragment:alt:${operation.operation_id}`,
        kind: "alt",
        label: `alt · actual branch: ${branch}`,
        roundId: round?.roundId ?? null,
        fromSequence: range.startSequence,
        toSequence: range.endSequence ?? maxSequence,
        operationIds: [operation.operation_id],
        evidenceIds: uniqueSorted(eventIdsOf(operation.evidence)),
        proof: `operation ${operation.operation_id} facts.branch=${branch}`,
        text: `fragment alt operation=${operation.operation_id} branch=${branch} actual=true`,
      });
    }
  }
  const resume = resumesRelations.find((relation) => relation.evidence.length > 0);
  if (resume) {
    const from = operationById.get(resume.from_operation_id);
    const to = operationById.get(resume.to_operation_id);
    if (from && to) {
      const range = operationSequences(to);
      fragments.push({
        id: `fragment:resume:${resume.relation_id}`,
        kind: "resume",
        label: "Resume · run continued",
        roundId: roundForOperation(rounds, to.operation_id)?.roundId ?? null,
        fromSequence: range.startSequence ?? maxSequence,
        toSequence: range.endSequence ?? maxSequence,
        operationIds: [from.operation_id, to.operation_id],
        evidenceIds: uniqueSorted(eventIdsOf(resume.evidence)),
        proof: `resumes relation ${resume.relation_id}`,
        text: `fragment resume relation=${resume.relation_id}`,
      });
    }
  }
  return fragments;
}

function messageSpecs(
  operations: readonly TraceOperation[],
  relations: readonly TraceRelation[],
  rounds: readonly Round[],
  interactions: ReturnType<typeof deriveInteractions>,
): MessageSpec[] {
  const specs: MessageSpec[] = [];
  const operationById = new Map(operations.map((operation) => [operation.operation_id, operation]));
  const interactionByModelOperation = new Map(
    interactions.map((interaction) => [interaction.modelOperationId, interaction]),
  );

  for (const relation of relations) {
    let from = operationById.get(relation.from_operation_id);
    let to = operationById.get(relation.to_operation_id);
    if (!from || !to) continue;
    // context_input is emitted by the Host with varying durable direction; the
    // viewer layer always flows context -> model so the visual matches the semantics.
    if (relation.kind === "context_input" && from.kind === "model" && to.kind !== "model") {
      [from, to] = [to, from];
    }
    const modelCallOwner =
      from.kind === "model" ? from : to.kind === "model" ? to : null;
    const interaction = modelCallOwner
      ? interactionByModelOperation.get(modelCallOwner.operation_id)
      : undefined;

    if (relation.message_phase) {
      const modelOperation = from.kind === "model" ? from : to.kind === "model" ? to : null;
      const failed = modelOperation ? errorState(modelOperation.execution_state) : false;
      const mapped = phaseMessageKind(relation.message_phase, failed);
      const phaseLabel = messagePhaseLabel(relation.message_phase);
      specs.push({
        id: `message:${relation.relation_id}`,
        kind: mapped.kind,
        style: mapped.style,
        from,
        to,
        relation,
        label: failed && relation.message_phase === "response_terminal"
          ? `${phaseLabel} · ${operationStateLabel(modelOperation!.execution_state)}`
          : phaseLabel,
        sequence: relationSequence(relation),
        evidenceIds: eventIdsOf(relation.evidence),
        derivedRule: null,
        interactionId: interaction ? interactionSelectionId(interaction.modelOperationId) : null,
      });
      continue;
    }

    const mapped = MESSAGE_KIND_BY_RELATION[relation.kind];
    if (!mapped) continue;
    specs.push({
      id: `message:${relation.relation_id}`,
      kind: mapped.kind,
      style: mapped.style,
      from,
      to,
      relation,
      label: relationKindLabel(relation.kind),
      sequence: relationSequence(relation),
      evidenceIds: eventIdsOf(relation.evidence),
      derivedRule: null,
      interactionId: null,
    });
  }

  // Documented derived rule: tool op carries the model call's durable model_call_id.
  for (const operation of operations) {
    if (operation.kind !== "tool") continue;
    const modelCallId = modelCallIdOf(operation);
    if (!modelCallId) continue;
    const interaction = interactions.find((item) => item.modelCallId === modelCallId);
    if (!interaction) continue;
    const modelOperation = operationById.get(interaction.modelOperationId);
    if (!modelOperation) continue;
    const observed = relations.some(
      (relation) =>
        (relation.from_operation_id === modelOperation.operation_id &&
          relation.to_operation_id === operation.operation_id) ||
        (relation.from_operation_id === operation.operation_id &&
          relation.to_operation_id === modelOperation.operation_id),
    );
    if (observed) continue;
    if (operation.evidence.length === 0) continue;
    specs.push({
      id: `derived:tool_invocation:${modelOperation.operation_id}:${operation.operation_id}`,
      kind: "request",
      style: "solid",
      from: modelOperation,
      to: operation,
      relation: null,
      label: `${toolNameOf(operation)} · derived`,
      sequence: operationSequences(operation).startSequence,
      evidenceIds: uniqueSorted([
        ...eventIdsOf(modelOperation.evidence),
        ...eventIdsOf(operation.evidence),
      ]),
      derivedRule: "tool_invocation/model_call_id",
      interactionId: interactionSelectionId(interaction.modelOperationId),
    });
  }
  void rounds;
  return specs;
}

export function evidenceIdsForCell(
  activation: Pick<SequenceActivation, "operationId" | "evidenceIds">,
  selectedEventId: string | null,
): string[] {
  const ids = activation.evidenceIds;
  if (!selectedEventId || !ids.includes(selectedEventId)) return ids;
  return [selectedEventId, ...ids.filter((id) => id !== selectedEventId)];
}

/** Build the deterministic vertical sequence model from durable trace facts. */
export function buildSequenceModel(trace: TraceState): SequenceModel {
  const operations = dedupeOperations(trace.operations).sort((left, right) => {
    const leftRange = operationSequences(left);
    const rightRange = operationSequences(right);
    const leftStart = leftRange.startSequence ?? Number.POSITIVE_INFINITY;
    const rightStart = rightRange.startSequence ?? Number.POSITIVE_INFINITY;
    if (leftStart !== rightStart) return leftStart - rightStart;
    const leftMs = parseTime(left.timing.start_at) ?? Number.POSITIVE_INFINITY;
    const rightMs = parseTime(right.timing.start_at) ?? Number.POSITIVE_INFINITY;
    if (leftMs !== rightMs) return leftMs - rightMs;
    return compareIds(left.operation_id, right.operation_id);
  });
  const relations = dedupeRelations(trace.relations).sort((left, right) =>
    compareIds(left.relation_id, right.relation_id),
  );
  const rounds = buildRounds(trace);
  const roundByOperation = new Map<string, Round>();
  for (const round of rounds) {
    for (const operationId of round.operationIds) roundByOperation.set(operationId, round);
  }
  const interactions = deriveInteractions(operations, relations);

  const activationById = new Map<string, SequenceActivation>();
  for (const operation of operations) {
    const round = roundByOperation.get(operation.operation_id) ?? null;
    activationById.set(
      operation.operation_id,
      buildActivation(operation, round?.roundId ?? null, 0),
    );
  }
  const tracksByParticipant = assignTracks(operations, activationById);
  const activations = operations.map((operation) => activationById.get(operation.operation_id)!);

  const participants: SequenceParticipant[] = [];
  for (const declared of SEQUENCE_PARTICIPANTS) {
    const owned = activations.filter((activation) => activation.participantId === declared.id);
    if (owned.length === 0) continue;
    participants.push({
      id: declared.id,
      label: declared.label,
      tracks: Math.max(1, tracksByParticipant.get(declared.id) ?? 1),
      operationIds: owned.map((activation) => activation.operationId),
    });
  }

  const stepsById = new Map<string, SequenceStepBand>();
  for (const activation of activations) {
    if (!activation.stepId) continue;
    const from = activation.startSequence;
    if (from === null) continue;
    const to = activation.endSequence ?? from;
    const existing = stepsById.get(activation.stepId);
    if (!existing) {
      stepsById.set(activation.stepId, {
        stepId: activation.stepId,
        fromSequence: from,
        toSequence: to,
      });
    } else {
      existing.fromSequence = Math.min(existing.fromSequence, from);
      existing.toSequence = Math.max(existing.toSequence, to);
    }
  }
  const steps = [...stepsById.values()].sort(
    (left, right) => left.fromSequence - right.fromSequence || compareIds(left.stepId, right.stepId),
  );

  const specs = messageSpecs(operations, relations, rounds, interactions);
  const messages: SequenceMessage[] = [];
  for (const spec of specs) {
    const message = buildMessage(spec, new Map(operations.map((item) => [item.operation_id, item])), roundByOperation);
    if (message) messages.push(message);
  }
  messages.sort((left, right) => {
    const leftSequence = left.sequence ?? Number.POSITIVE_INFINITY;
    const rightSequence = right.sequence ?? Number.POSITIVE_INFINITY;
    if (leftSequence !== rightSequence) return leftSequence - rightSequence;
    return compareIds(left.id, right.id);
  });

  const markers: SequenceEventMarker[] = trace.events
    .filter((event) => /resumed|continued/.test(event.event_type))
    .map((event) => {
      const kind: SequenceEventMarker["kind"] = event.event_type.includes("resumed")
        ? "resumed"
        : "continued";
      return {
        id: `marker:${event.event_id}`,
        eventId: event.event_id,
        sequence: event.sequence,
        eventType: event.event_type,
        occurredAt: event.occurred_at,
        kind,
        label: `${kind} · seq ${event.sequence}`,
      };
    })
    .sort((left, right) => left.sequence - right.sequence || compareIds(left.eventId, right.eventId));

  const maxSequence = [
    trace.throughSequence,
    ...trace.events.map((event) => event.sequence),
    ...activations.flatMap((activation) => [
      activation.startSequence ?? 0,
      activation.endSequence ?? 0,
    ]),
    ...messages.map((message) => message.sequence ?? 0),
  ].reduce((max, value) => Math.max(max, value), 0);

  const fragments: SequenceFragment[] = [];
  for (const round of rounds) {
    fragments.push({
      id: `fragment:loop:${round.roundId}`,
      kind: "loop",
      label: `loop · ${round.label}`,
      roundId: round.roundId,
      fromSequence: round.startSequence,
      toSequence: round.endSequence ?? maxSequence,
      operationIds: [...round.operationIds],
      evidenceIds: [...round.evidenceIds],
      proof: `Round ${round.index} anchored on ${
        round.modelOperationId ? `model call ${round.modelOperationId}` : `Step ${round.stepId}`
      }`,
      text: `fragment loop round=${round.roundId} basis=${round.basis}`,
    });
  }
  fragments.push(...parFragments(activations));
  fragments.push(...specialFragments(operations, relations, rounds, maxSequence));

  const textRows: string[] = [];
  for (const step of steps) {
    textRows.push(`step ${step.stepId} sequences=${step.fromSequence}-${step.toSequence}`);
  }
  for (const round of rounds) {
    textRows.push(`round ${round.roundId} index=${round.index} sequences=${round.startSequence}-${round.endSequence ?? "open"}`);
  }
  for (const activation of activations) textRows.push(activation.text);
  for (const message of messages) textRows.push(message.text);
  for (const marker of markers) textRows.push(`marker ${marker.kind} ${marker.eventId} sequence=${marker.sequence}`);
  for (const fragment of fragments) textRows.push(fragment.text);

  const sequenceRounds: SequenceRound[] = rounds.map((round) => ({
    roundId: round.roundId,
    index: round.index,
    label: round.label,
    startSequence: round.startSequence,
    endSequence: round.endSequence,
    open: round.open,
    active: round.active,
    error: round.error,
    collapsedByDefault: !round.active && !round.error,
  }));

  return {
    participants,
    activations,
    messages,
    steps,
    rounds: sequenceRounds,
    fragments,
    markers,
    maxSequence,
    textRows,
    stats: {
      activationCount: activations.length,
      messageCount: messages.length,
      participantCount: participants.length,
      roundCount: rounds.length,
      fragmentCount: fragments.length,
      markerCount: markers.length,
    },
  };
}

export function participantForActivation(
  model: SequenceModel,
  operationId: string,
): SequenceParticipant | null {
  const activation = model.activations.find((item) => item.operationId === operationId);
  if (!activation) return null;
  return model.participants.find((item) => item.id === activation.participantId) ?? null;
}

export function isActiveState(state: string): boolean {
  return ACTIVE_OPERATION_STATES.has(state);
}

export function isErrorState(state: string): boolean {
  return isErrorOperationState(state);
}

export function activationKey(operationId: string): string {
  return `cell-${operationId}`;
}
