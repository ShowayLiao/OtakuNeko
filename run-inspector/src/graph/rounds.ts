/**
 * Round identity (V2-3).
 *
 * A Round is one unit of durable execution. It is anchored on an evidenced model
 * call when one exists, otherwise on an evidenced Step. Every other operation joins
 * a Round only through verifiable attribution:
 *
 *   1. `ids.model_call_id` equals the anchor model call's id (the Host's own
 *      attribution fact);
 *   2. `ids.step_id` equals the Step of exactly one candidate Round (or, when a Step
 *      contains several model calls, the latest candidate that had already started);
 *   3. the operation's durable evidence events carry `ids.model_call_id`/`ids.step_id`
 *      in their Host-emitted ids (only used when the operation itself has no
 *      attribution, and only from the `journal_event` refs it points at);
 *   4. an explicit Host relation (`requested_wait`, `resolved_wait`, `reviewed`,
 *      `resumes`, `continues`, `reconciles`, `child_of`, `context_input`) connects the
 *      operation to an operation that is already inside the Round;
 *   5. a `contains` relation emitted by the Host connects the operation to an
 *      operation that is already inside the Round.
 *
 * Nothing here joins operations by time proximity, by "same batch", or by being
 * adjacent in the durable log: that would invent concurrency or causality the log
 * does not contain. Model call, Invocation and child-run references keep their own
 * ids; the Round never rewrites them. Operations with no verifiable attribution stay
 * outside every Round (the projection renders them in the UNATTRIBUTED container).
 */
import type { OperationState, TraceEvent, TraceOperation } from "../api/contract";
import type { TraceState } from "../stores/traceReducer";
import { operationKindLabel, operationStateLabel, shortId } from "../lib/format";
import { evidenceSequences } from "../lib/relations";

export type RoundBasis = "model_call" | "step";

/** Relation kinds whose Host-observed link may attribute a Round member. */
const ATTRIBUTING_RELATION_KINDS: ReadonlySet<string> = new Set([
  "requested_wait",
  "resolved_wait",
  "reviewed",
  "resumes",
  "continues",
  "reconciles",
  "child_of",
  "context_input",
]);

/** State values that mean "this operation is still in flight". */
export const ACTIVE_OPERATION_STATES: ReadonlySet<string> = new Set([
  "intent_recorded",
  "started",
  "waiting",
  "unknown_outcome",
]);

/** State values that mean "this operation ended badly". */
export const ERROR_OPERATION_STATES: ReadonlySet<string> = new Set([
  "failed",
  "timed_out",
  "rejected",
  "interrupted",
  "cancelled",
  "unknown_outcome",
]);

const TERMINAL_OPERATION_STATES: ReadonlySet<string> = new Set([
  "completed",
  "failed",
  "cancelled",
  "timed_out",
  "rejected",
  "resolved",
  "interrupted",
  "unknown_outcome",
]);

export function isActiveOperationState(state: string): boolean {
  return ACTIVE_OPERATION_STATES.has(state);
}

export function isErrorOperationState(state: string): boolean {
  return ERROR_OPERATION_STATES.has(state);
}

export function isTerminalOperationState(state: string): boolean {
  return TERMINAL_OPERATION_STATES.has(state);
}

/** Durable sequence range of one operation, derived from its own evidence refs. */
export interface OperationSequences {
  startSequence: number | null;
  endSequence: number | null;
  open: boolean;
  evidenceIds: string[];
}

function eventIdsOf(refs: readonly { source: string; event_id?: string }[]): string[] {
  const ids: string[] = [];
  for (const ref of refs) {
    if (ref.source === "journal_event" && typeof ref.event_id === "string") {
      ids.push(ref.event_id);
    }
  }
  return ids;
}

export function operationSequences(operation: TraceOperation): OperationSequences {
  const timing = operation.timing;
  const startRefs = [timing.start_evidence, ...operation.evidence].filter(
    (ref): ref is NonNullable<typeof ref> => ref !== null && ref !== undefined,
  );
  const endRefs = [timing.end_evidence, ...operation.evidence].filter(
    (ref): ref is NonNullable<typeof ref> => ref !== null && ref !== undefined,
  );
  const startCandidates = evidenceSequences(startRefs);
  const startSequence = startCandidates.length > 0 ? Math.min(...startCandidates) : null;

  const endKnown =
    timing.end_evidence !== null && timing.end_evidence !== undefined
      ? true
      : timing.end_at !== null && timing.end_at !== undefined
        ? true
        : isTerminalOperationState(operation.execution_state);

  let endSequence: number | null = null;
  if (endKnown) {
    const endCandidates = evidenceSequences(endRefs);
    endSequence =
      endCandidates.length > 0
        ? Math.max(...endCandidates)
        : startSequence;
  }

  const evidenceRefs = [
    ...operation.evidence,
    ...(timing.start_evidence ? [timing.start_evidence] : []),
    ...(timing.end_evidence ? [timing.end_evidence] : []),
  ];
  const evidenceIds = eventIdsOf(evidenceRefs);
  return {
    startSequence,
    endSequence,
    open: !endKnown || endSequence === null,
    evidenceIds: uniqueSorted(evidenceIds),
  };
}

function uniqueSorted(values: readonly string[]): string[] {
  return [...new Set(values)].sort((left, right) =>
    left < right ? -1 : left > right ? 1 : 0,
  );
}

function compareOperations(
  left: TraceOperation,
  right: TraceOperation,
  sequences: ReadonlyMap<string, OperationSequences>,
): number {
  const leftStart = sequences.get(left.operation_id)?.startSequence ?? Number.POSITIVE_INFINITY;
  const rightStart = sequences.get(right.operation_id)?.startSequence ?? Number.POSITIVE_INFINITY;
  if (leftStart !== rightStart) return leftStart - rightStart;
  return left.operation_id < right.operation_id ? -1 : left.operation_id > right.operation_id ? 1 : 0;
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

export function roundIdFor(
  runId: string,
  modelOperationId: string | null,
  stepId: string | null,
  index: number,
): string {
  return `round:${runId}:${modelOperationId ?? stepId ?? index}`;
}

function pad2(value: number): string {
  return value < 10 ? `0${value}` : String(value);
}

export interface Round {
  roundId: string;
  /** 1-based explicit order by the anchor's durable start sequence. */
  index: number;
  stepId: string | null;
  modelOperationId: string | null;
  /** Member operation ids, ordered by durable start sequence then id. */
  operationIds: string[];
  startSequence: number;
  /** Null when at least one member has no confirmed end (still in flight/unknown). */
  endSequence: number | null;
  basis: RoundBasis;
  open: boolean;
  active: boolean;
  error: boolean;
  state: OperationState | string;
  evidenceIds: string[];
  label: string;
  text: string;
}

export interface EventRoundRef {
  roundId: string;
  index: number;
  label: string;
  startSequence: number;
  endSequence: number | null;
  state: string;
  error: boolean;
}

function dedupeOperations(operations: readonly TraceOperation[]): TraceOperation[] {
  const byId = new Map<string, TraceOperation>();
  for (const operation of operations) byId.set(operation.operation_id, operation);
  return [...byId.values()];
}

interface RoundDraft {
  anchor: TraceOperation;
  roundId: string;
  stepId: string | null;
  modelOperationId: string | null;
  basis: RoundBasis;
  startSequence: number;
  modelCallId: string | null;
  members: Set<string>;
}

/**
 * Build the durable Rounds of one trace. Deterministic: same facts, same Rounds.
 */
export function buildRounds(trace: TraceState): Round[] {
  const operations = dedupeOperations(trace.operations).filter(
    (operation) => operation.kind !== "run",
  );
  const sequences = new Map<string, OperationSequences>();
  for (const operation of operations) {
    sequences.set(operation.operation_id, operationSequences(operation));
  }
  const ordered = operations
    .slice()
    .sort((left, right) => compareOperations(left, right, sequences));

  const anchors: TraceOperation[] = [];
  for (const operation of ordered) {
    if (operation.kind !== "model") continue;
    const range = sequences.get(operation.operation_id);
    if (!range || range.startSequence === null) continue;
    anchors.push(operation);
  }
  let basis: RoundBasis = "model_call";
  if (anchors.length === 0) {
    basis = "step";
    const seenSteps = new Set<string>();
    for (const operation of ordered) {
      const stepId = stepIdOf(operation);
      if (!stepId || seenSteps.has(stepId)) continue;
      const range = sequences.get(operation.operation_id);
      if (!range || range.startSequence === null) continue;
      seenSteps.add(stepId);
      anchors.push(operation);
    }
  }
  if (anchors.length === 0) return [];

  const drafts: RoundDraft[] = anchors
    .slice()
    .sort((left, right) => compareOperations(left, right, sequences))
    .map((anchor, index) => {
      const stepId = stepIdOf(anchor);
      const modelOperationId = basis === "model_call" ? anchor.operation_id : null;
      const range = sequences.get(anchor.operation_id)!;
      const roundId = roundIdFor(trace.runId, modelOperationId, stepId, index);
      return {
        anchor,
        roundId,
        stepId,
        modelOperationId,
        basis,
        startSequence: range.startSequence ?? 0,
        modelCallId: basis === "model_call" ? modelCallIdOf(anchor) : null,
        members: new Set([anchor.operation_id]),
      };
    });

  const roundByOperation = new Map<string, RoundDraft>();
  for (const draft of drafts) roundByOperation.set(draft.anchor.operation_id, draft);

  const roundsByModelCallId = new Map<string, RoundDraft[]>();
  for (const draft of drafts) {
    if (!draft.modelCallId) continue;
    const list = roundsByModelCallId.get(draft.modelCallId) ?? [];
    list.push(draft);
    roundsByModelCallId.set(draft.modelCallId, list);
  }
  const roundsByStepId = new Map<string, RoundDraft[]>();
  for (const draft of drafts) {
    if (!draft.stepId) continue;
    const list = roundsByStepId.get(draft.stepId) ?? [];
    list.push(draft);
    roundsByStepId.set(draft.stepId, list);
  }

  const runOperationIds = new Set(
    dedupeOperations(trace.operations)
      .filter((operation) => operation.kind === "run")
      .map((operation) => operation.operation_id),
  );

  const startOf = (operationId: string): number =>
    sequences.get(operationId)?.startSequence ?? Number.POSITIVE_INFINITY;

  // Pass 1: explicit model-call attribution.
  for (const operation of ordered) {
    if (roundByOperation.has(operation.operation_id)) continue;
    const modelCallId = modelCallIdOf(operation);
    if (!modelCallId) continue;
    const candidates = roundsByModelCallId.get(modelCallId);
    if (!candidates || candidates.length === 0) continue;
    const start = startOf(operation.operation_id);
    const candidate = latestCandidate(candidates, start);
    candidate.members.add(operation.operation_id);
    roundByOperation.set(operation.operation_id, candidate);
  }

  // Pass 2: explicit Step attribution.
  for (const operation of ordered) {
    if (roundByOperation.has(operation.operation_id)) continue;
    const stepId = stepIdOf(operation);
    if (!stepId) continue;
    const candidates = roundsByStepId.get(stepId);
    if (!candidates || candidates.length === 0) continue;
    const start = startOf(operation.operation_id);
    const candidate = latestCandidate(candidates, start);
    candidate.members.add(operation.operation_id);
    roundByOperation.set(operation.operation_id, candidate);
  }

  // Pass 3: durable evidence-event attribution. An operation whose own ids carry no
  // attribution may still be joined when the Host events it references carry
  // `ids.model_call_id`/`ids.step_id`. Only `journal_event` evidence is consulted, in
  // durable sequence order; nothing is inferred from time or batch membership.
  const eventById = new Map(trace.events.map((event) => [event.event_id, event]));
  for (const operation of ordered) {
    if (roundByOperation.has(operation.operation_id)) continue;
    const eventRefs = [
      ...operation.evidence,
      ...(operation.timing.start_evidence ? [operation.timing.start_evidence] : []),
      ...(operation.timing.end_evidence ? [operation.timing.end_evidence] : []),
    ]
      .flatMap((ref) =>
        ref.source === "journal_event" && typeof ref.event_id === "string" ? [ref.event_id] : [],
      )
      .map((eventId) => eventById.get(eventId))
      .filter((event): event is TraceEvent => event !== undefined)
      .sort((left, right) => left.sequence - right.sequence);
    const start = startOf(operation.operation_id);
    for (const event of eventRefs) {
      const modelCallId = event.ids.model_call_id;
      if (typeof modelCallId === "string" && modelCallId.length > 0) {
        const candidates = roundsByModelCallId.get(modelCallId);
        if (candidates && candidates.length > 0) {
          const candidate = latestCandidate(candidates, start);
          candidate.members.add(operation.operation_id);
          roundByOperation.set(operation.operation_id, candidate);
          break;
        }
      }
      const stepId = event.ids.step_id;
      if (typeof stepId === "string" && stepId.length > 0) {
        const candidates = roundsByStepId.get(stepId);
        if (candidates && candidates.length > 0) {
          const candidate = latestCandidate(candidates, start);
          candidate.members.add(operation.operation_id);
          roundByOperation.set(operation.operation_id, candidate);
          break;
        }
      }
    }
  }

  // Pass 4: explicit Host relations to an operation that already belongs to a Round.
  // `requested_wait`/`resolved_wait`/`reviewed`/`resumes`/`continues`/`reconciles`/
  // `child_of`/`context_input` are Host observations, not neighbourship guesses: they
  // are only followed when one endpoint is genuinely attributed. The run root is not a
  // Round member, so wait relations that only touch the run attribute nothing.
  const attributingRelations = trace.relations
    .filter((relation) => ATTRIBUTING_RELATION_KINDS.has(relation.kind))
    .slice()
    .sort((left, right) =>
      left.relation_id < right.relation_id ? -1 : left.relation_id > right.relation_id ? 1 : 0,
    );
  let relationChanged = true;
  let relationGuard = 0;
  while (relationChanged && relationGuard <= drafts.length + 1) {
    relationChanged = false;
    relationGuard += 1;
    for (const relation of attributingRelations) {
      const from = relation.from_operation_id;
      const to = relation.to_operation_id;
      const fromRound = roundByOperation.get(from);
      const toRound = roundByOperation.get(to);
      if (fromRound && !toRound && !runOperationIds.has(to)) {
        fromRound.members.add(to);
        roundByOperation.set(to, fromRound);
        relationChanged = true;
      } else if (toRound && !fromRound && !runOperationIds.has(from)) {
        toRound.members.add(from);
        roundByOperation.set(from, toRound);
        relationChanged = true;
      }
    }
  }

  // Pass 5: Host-emitted `contains` relations only.
  const containsRelations = trace.relations
    .filter((relation) => relation.kind === "contains")
    .slice()
    .sort((left, right) =>
      left.relation_id < right.relation_id ? -1 : left.relation_id > right.relation_id ? 1 : 0,
    );
  let changed = true;
  let guard = 0;
  while (changed && guard <= drafts.length + 1) {
    changed = false;
    guard += 1;
    for (const relation of containsRelations) {
      const from = relation.from_operation_id;
      const to = relation.to_operation_id;
      const fromRound = roundByOperation.get(from);
      const toRound = roundByOperation.get(to);
      if (fromRound && !toRound && !runOperationIds.has(to)) {
        fromRound.members.add(to);
        roundByOperation.set(to, fromRound);
        changed = true;
      } else if (toRound && !fromRound && !runOperationIds.has(from)) {
        toRound.members.add(from);
        roundByOperation.set(from, toRound);
        changed = true;
      }
    }
  }

  const rounds: Round[] = drafts.map((draft) => {
    const memberIds = [...draft.members].sort((left, right) => {
      const leftStart = startOf(left);
      const rightStart = startOf(right);
      if (leftStart !== rightStart) return leftStart - rightStart;
      return left < right ? -1 : left > right ? 1 : 0;
    });
    let endSequence: number | null = null;
    let startSequence = draft.startSequence;
    let open = false;
    let active = false;
    let error = false;
    const evidenceIds: string[] = [];
    for (const memberId of memberIds) {
      const range = sequences.get(memberId);
      if (!range) continue;
      if (range.startSequence !== null && range.startSequence < startSequence) {
        startSequence = range.startSequence;
      }
      if (range.open || range.endSequence === null) {
        open = true;
      } else if (endSequence === null || range.endSequence > endSequence) {
        endSequence = range.endSequence;
      }
      const operation = operations.find((item) => item.operation_id === memberId);
      if (operation) {
        if (isActiveOperationState(operation.execution_state)) active = true;
        if (isErrorOperationState(operation.execution_state)) error = true;
      }
      evidenceIds.push(...range.evidenceIds);
    }
    if (open) endSequence = null;
    const state = draft.anchor.execution_state;
    const label = [
      `Round ${pad2(drafts.indexOf(draft) + 1)}`,
      draft.modelOperationId
        ? `Model ${shortId(draft.modelOperationId)}`
        : draft.stepId
          ? `Step ${shortId(draft.stepId)}`
          : operationKindLabel(draft.anchor.kind),
      operationStateLabel(state),
    ].join(" · ");
    const text = [
      `round ${draft.roundId}`,
      `index=${drafts.indexOf(draft) + 1}`,
      `basis=${draft.basis}`,
      draft.stepId ? `step=${draft.stepId}` : "step=none",
      draft.modelOperationId ? `model=${draft.modelOperationId}` : "model=none",
      `start=${startSequence}`,
      `end=${endSequence === null ? "open" : String(endSequence)}`,
      `operations=${memberIds.join(",")}`,
      `evidence=${evidenceIds.length > 0 ? uniqueSorted(evidenceIds).join(",") : "none"}`,
    ].join(" ");
    return {
      roundId: draft.roundId,
      index: drafts.indexOf(draft) + 1,
      stepId: draft.stepId,
      modelOperationId: draft.modelOperationId,
      operationIds: memberIds,
      startSequence,
      endSequence,
      basis: draft.basis,
      open,
      active,
      error,
      state,
      evidenceIds: uniqueSorted(evidenceIds),
      label,
      text,
    };
  });

  return rounds
    .slice()
    .sort((left, right) => {
      if (left.startSequence !== right.startSequence) return left.startSequence - right.startSequence;
      return left.roundId < right.roundId ? -1 : left.roundId > right.roundId ? 1 : 0;
    })
    .map((round, index) => ({ ...round, index: index + 1 }));
}

/** Latest candidate that had already started when the operation starts. */
function latestCandidate(
  candidates: readonly RoundDraft[],
  start: number,
): RoundDraft {
  let fallback: RoundDraft | null = null;
  for (const candidate of candidates) {
    if (candidate.startSequence <= start) fallback = candidate;
  }
  return fallback ?? candidates[candidates.length - 1]!;
}

export function roundForOperation(
  rounds: readonly Round[],
  operationId: string,
): Round | null {
  for (const round of rounds) {
    if (round.operationIds.includes(operationId)) return round;
  }
  return null;
}

/** Round containing a durable sequence position; used by event grouping/navigation. */
export function roundForSequence(
  rounds: readonly Round[],
  sequence: number,
): Round | null {
  let candidate: Round | null = null;
  for (const round of rounds) {
    if (round.startSequence > sequence) break;
    if (round.endSequence === null || sequence <= round.endSequence) candidate = round;
  }
  return candidate;
}

export function toEventRounds(rounds: readonly Round[]): EventRoundRef[] {
  return rounds.map((round) => ({
    roundId: round.roundId,
    index: round.index,
    label: round.label,
    startSequence: round.startSequence,
    endSequence: round.endSequence,
    state: round.state,
    error: round.error,
  }));
}
