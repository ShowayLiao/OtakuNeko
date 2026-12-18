/**
 * Round identity (V2-3).
 *
 * A Round groups operations that belong to one evidenced model turn. It is
 * anchored on a durable fact — a model operation (model_call_id) or a Journal
 * Step — never on adjacency or wall-clock guessing:
 *
 *   anchor       model operation, else the earliest operation of a step
 *   membership   explicit step_id match, else a durable relation to an already
 *                assigned operation, else the sequence window between anchors
 *   identity     `round:<anchor operation id>` (or `round:step:<step id>`)
 *
 * Rounds are grouping only: they never imply concurrency or data flow between
 * their members. Those come from relations and operation evidence.
 */
import type { TraceOperation } from "../api/contract";
import { operationKindLabel, operationStateLabel, shortId } from "./format";
import type { TraceState } from "../stores/traceReducer";

export type RoundBasis = "model_call" | "step" | "sequence";

export interface RoundModel {
  id: string;
  /** 1-based order by anchor sequence; ties broken by stable id. */
  index: number;
  anchorOperationId: string | null;
  stepId: string | null;
  basis: RoundBasis;
  operationIds: string[];
  startSequence: number;
  /** Null when a member's end is not confirmed by durable evidence. */
  endSequence: number | null;
  open: boolean;
  state: string;
  label: string;
  evidenceIds: string[];
  text: string;
}

export interface RoundsIndex {
  rounds: RoundModel[];
  byOperation: ReadonlyMap<string, string>;
  roundById(roundId: string): RoundModel | null;
  roundOfOperation(operationId: string): RoundModel | null;
}

function journalSequences(evidence: TraceOperation["evidence"]): number[] {
  const sequences: number[] = [];
  for (const ref of evidence) {
    if (ref.source === "journal_event") sequences.push(ref.sequence);
    else if (ref.source === "journal_step" || ref.source === "journal_state") {
      sequences.push(ref.through_sequence);
    }
  }
  return sequences;
}

function minSequence(operation: TraceOperation): number {
  const sequences = [
    ...journalSequences(
      operation.timing.start_evidence ? [operation.timing.start_evidence] : [],
    ),
    ...journalSequences(operation.evidence),
  ].filter((value) => Number.isFinite(value));
  return sequences.length > 0 ? Math.min(...sequences) : Number.POSITIVE_INFINITY;
}

function maxSequence(operation: TraceOperation): number | null {
  const sequences = [
    ...journalSequences(
      operation.timing.end_evidence ? [operation.timing.end_evidence] : [],
    ),
    ...journalSequences(operation.evidence),
  ].filter((value) => Number.isFinite(value));
  return sequences.length > 0 ? Math.max(...sequences) : null;
}

function eventIds(operation: TraceOperation): string[] {
  const ids: string[] = [];
  for (const ref of operation.evidence) {
    if (ref.source === "journal_event") ids.push(ref.event_id);
  }
  return ids;
}

function roundText(round: RoundModel): string {
  return [
    `round ${round.id}`,
    `index=${round.index}`,
    `basis=${round.basis}`,
    round.anchorOperationId ? `anchor=${round.anchorOperationId}` : "anchor=none",
    round.stepId ? `step=${round.stepId}` : "step=none",
    `state=${round.state} (${operationStateLabel(round.state)})`,
    `sequence=${round.startSequence}..${round.endSequence ?? "open"}`,
    `operations=${round.operationIds.length}`,
  ].join(" ");
}

function operationSortKey(operation: TraceOperation): [number, string] {
  return [minSequence(operation), operation.operation_id];
}

function sortOperations(operations: readonly TraceOperation[]): TraceOperation[] {
  return operations.slice().sort((left, right) => {
    const [leftSequence, leftId] = operationSortKey(left);
    const [rightSequence, rightId] = operationSortKey(right);
    if (leftSequence !== rightSequence) return leftSequence - rightSequence;
    return leftId < rightId ? -1 : leftId > rightId ? 1 : 0;
  });
}

interface Anchor {
  operationId: string;
  stepId: string | null;
  basis: RoundBasis;
  sequence: number;
}

function chooseAnchors(operations: readonly TraceOperation[]): Anchor[] {
  const anchors: Anchor[] = [];
  const seenSteps = new Set<string>();
  for (const operation of operations) {
    if (operation.kind === "model") {
      anchors.push({
        operationId: operation.operation_id,
        stepId: operation.ids.step_id ?? null,
        basis: "model_call",
        sequence: minSequence(operation),
      });
    }
  }
  if (anchors.length > 0) return anchors;
  for (const operation of operations) {
    const stepId = operation.ids.step_id;
    if (!stepId || seenSteps.has(stepId)) continue;
    seenSteps.add(stepId);
    anchors.push({
      operationId: operation.operation_id,
      stepId,
      basis: "step",
      sequence: minSequence(operation),
    });
  }
  return anchors;
}

function relationsOf(trace: TraceState, operationId: string): string[] {
  const neighbours: string[] = [];
  for (const relation of trace.relations) {
    if (relation.from_operation_id === operationId) neighbours.push(relation.to_operation_id);
    else if (relation.to_operation_id === operationId) neighbours.push(relation.from_operation_id);
  }
  return neighbours;
}

/**
 * Build the round index for one trace. Deterministic for a given operation set:
 * anchors are ordered by evidenced sequence, membership ties fall back to stable
 * sequence windows and operation IDs.
 */
export function buildRounds(trace: TraceState): RoundsIndex {
  const operations = sortOperations(trace.operations);
  const anchors = chooseAnchors(operations);
  const byOperation = new Map<string, string>();
  const roundById = new Map<string, RoundModel>();

  if (anchors.length === 0) {
    const index: RoundsIndex = {
      rounds: [],
      byOperation,
      roundById: () => null,
      roundOfOperation: () => null,
    };
    return index;
  }

  const orderedAnchors = anchors
    .slice()
    .sort((left, right) => {
      if (left.sequence !== right.sequence) return left.sequence - right.sequence;
      return left.operationId < right.operationId ? -1 : 1;
    });

  const rounds: RoundModel[] = orderedAnchors.map((anchor, position) => {
    const roundId =
      anchor.basis === "step" && anchor.stepId
        ? `round:step:${anchor.stepId}`
        : `round:${anchor.operationId}`;
    const anchorOperation = trace.operations.find(
      (operation) => operation.operation_id === anchor.operationId,
    );
    const round: RoundModel = {
      id: roundId,
      index: position + 1,
      anchorOperationId: anchor.operationId,
      stepId: anchor.stepId,
      basis: anchor.basis,
      operationIds: [],
      startSequence: Number.isFinite(anchor.sequence) ? anchor.sequence : 0,
      endSequence: null,
      open: false,
      state: anchorOperation?.execution_state ?? "unknown",
      label: `Round ${position + 1} · ${operationKindLabel(anchorOperation?.kind ?? "model")}`,
      evidenceIds: [],
      text: "",
    };
    roundById.set(roundId, round);
    byOperation.set(anchor.operationId, roundId);
    return round;
  });

  const anchorRoundOfStep = new Map<string, string>();
  for (const round of rounds) {
    if (round.stepId) anchorRoundOfStep.set(round.stepId, round.id);
  }

  const assign = (operationId: string, roundId: string): boolean => {
    if (byOperation.has(operationId)) return false;
    byOperation.set(operationId, roundId);
    return true;
  };

  // Pass 1: explicit step_id membership.
  for (const operation of operations) {
    if (byOperation.has(operation.operation_id)) continue;
    const stepId = operation.ids.step_id;
    if (!stepId) continue;
    const roundId = anchorRoundOfStep.get(stepId);
    if (roundId) assign(operation.operation_id, roundId);
  }

  // Pass 2: durable relation adjacency (repeated until stable).
  let changed = true;
  while (changed) {
    changed = false;
    for (const operation of operations) {
      if (byOperation.has(operation.operation_id)) continue;
      const neighbourRounds = relationsOf(trace, operation.operation_id)
        .map((neighbour) => byOperation.get(neighbour))
        .filter((roundId): roundId is string => Boolean(roundId));
      if (neighbourRounds.length === 0) continue;
      const counts = new Map<string, number>();
      for (const roundId of neighbourRounds) counts.set(roundId, (counts.get(roundId) ?? 0) + 1);
      const best = [...counts.entries()].sort((left, right) => {
        if (right[1] !== left[1]) return right[1] - left[1];
        return left[0] < right[0] ? -1 : 1;
      })[0];
      if (best) {
        assign(operation.operation_id, best[0]);
        changed = true;
      }
    }
  }

  // Pass 3: sequence window between anchors.
  for (const operation of operations) {
    if (byOperation.has(operation.operation_id)) continue;
    const sequence = minSequence(operation);
    let chosen: RoundModel | null = null;
    for (const round of rounds) {
      const anchor = trace.operations.find(
        (item) => item.operation_id === round.anchorOperationId,
      );
      const anchorSequence = anchor ? minSequence(anchor) : Number.POSITIVE_INFINITY;
      if (anchorSequence <= sequence) chosen = round;
      else break;
    }
    assign(operation.operation_id, (chosen ?? rounds[0]!).id);
  }

  // Fill members, bounds, state, evidence.
  for (const operation of operations) {
    const roundId = byOperation.get(operation.operation_id);
    if (!roundId) continue;
    const round = roundById.get(roundId);
    if (!round) continue;
    round.operationIds.push(operation.operation_id);
    round.startSequence = Math.min(round.startSequence, minSequence(operation));
    const end = maxSequence(operation);
    const open =
      operation.timing.end_at === null && operation.timing.end_evidence === null;
    if (open) round.open = true;
    if (end !== null) {
      round.endSequence =
        round.endSequence === null ? end : Math.max(round.endSequence, end);
    }
    round.evidenceIds.push(...eventIds(operation));
  }

  for (const round of rounds) {
    round.operationIds.sort();
    round.evidenceIds = [...new Set(round.evidenceIds)].sort();
    round.text = roundText(round);
  }

  return {
    rounds,
    byOperation,
    roundById(roundId: string) {
      return roundById.get(roundId) ?? null;
    },
    roundOfOperation(operationId: string) {
      const roundId = byOperation.get(operationId);
      return roundId ? roundById.get(roundId) ?? null : null;
    },
  };
}

/** Stable selection id for a round; details/graph can resolve it back. */
export function roundSelectionId(round: RoundModel): string {
  return round.id;
}

/** Short label for tooltips (keeps the anchor identity visible). */
export function describeRound(round: RoundModel): string {
  return `${round.label} · ${shortId(round.id)}`;
}
