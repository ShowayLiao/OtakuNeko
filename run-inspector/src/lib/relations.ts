/**
 * Unified relation vocabulary (V2-3).
 *
 * Every relation the inspector draws carries two independent facts:
 *   - category: whether it moves data or controls execution;
 *   - basis: whether it is an observed fact (the Host emitted the relation) or
 *     derived by the inspector from a fixed, documented rule.
 *
 * Derived relations must never be presented as observed evidence. A relation
 * without both endpoints and without evidence is not drawable at all.
 */

import type { MessagePhase, RelationKind, TraceOperation, TraceRelation } from "../api/contract";

export type RelationCategory = "data_flow" | "control_flow";
export type RelationBasis = "observed" | "derived";

export interface RelationCategoryEntry {
  category: RelationCategory;
  label: string;
}

const CATEGORY_BY_KIND: Record<RelationKind, RelationCategoryEntry> = {
  caused: { category: "control_flow", label: "Caused" },
  contains: { category: "control_flow", label: "Contains" },
  context_input: { category: "data_flow", label: "Context input" },
  model_proposed: { category: "data_flow", label: "Model proposed" },
  reviewed: { category: "control_flow", label: "Reviewed" },
  requested_wait: { category: "control_flow", label: "Requested wait" },
  resolved_wait: { category: "control_flow", label: "Resolved wait" },
  reconciles: { category: "control_flow", label: "Reconciles" },
  resumes: { category: "control_flow", label: "Resumes" },
  continues: { category: "control_flow", label: "Continues" },
  child_of: { category: "control_flow", label: "Child of" },
  exchange: { category: "data_flow", label: "Exchange" },
};

export function relationCategory(kind: RelationKind): RelationCategoryEntry {
  return CATEGORY_BY_KIND[kind];
}

export function relationBasis(relation: TraceRelation): RelationBasis {
  return relation.evidence.length > 0 ? "observed" : "derived";
}

/** True when both endpoints exist and the relation has evidence or a fixed rule. */
export function relationIsDrawable(
  relation: TraceRelation,
  operationIds: ReadonlySet<string>,
): boolean {
  return (
    operationIds.has(relation.from_operation_id) &&
    operationIds.has(relation.to_operation_id) &&
    relation.evidence.length > 0
  );
}

/**
 * One request/response interaction around a model call.
 *
 * The Host may emit `exchange` relations with a `message_phase`; when it does
 * not, the interaction is derived from the model operation's own lifecycle
 * evidence (start evidence = request handoff, end evidence = response
 * terminal). The basis records which case applies.
 */
export interface Interaction {
  id: string;
  modelOperationId: string;
  modelCallId: string;
  requestHandoff: TraceRelation | null;
  responseOpened: TraceRelation | null;
  responseTerminal: TraceRelation | null;
  requestSequence: number | null;
  terminalSequence: number | null;
  basis: RelationBasis;
  evidenceIds: string[];
}

export function evidenceSequences(
  refs: readonly { source: string }[],
): number[] {
  const sequences: number[] = [];
  for (const ref of refs) {
    const candidate = ref as {
      source: string;
      sequence?: number;
      through_sequence?: number;
    };
    if (candidate.source === "journal_event" && typeof candidate.sequence === "number") {
      sequences.push(candidate.sequence);
    } else if (
      (candidate.source === "journal_step" || candidate.source === "journal_state") &&
      typeof candidate.through_sequence === "number"
    ) {
      sequences.push(candidate.through_sequence);
    }
  }
  return sequences;
}

function sequenceOf(
  operation: TraceOperation,
  which: "start" | "end",
): number | null {
  const evidence =
    which === "start"
      ? operation.timing.start_evidence
      : operation.timing.end_evidence;
  if (!evidence) return null;
  const sequences = evidenceSequences([evidence]);
  return sequences.length > 0 ? Math.min(...sequences) : null;
}

function phaseRelation(
  relations: readonly TraceRelation[],
  modelOperationId: string,
  phase: MessagePhase,
): TraceRelation | null {
  return (
    relations.find(
      (relation) =>
        relation.message_phase === phase &&
        (relation.from_operation_id === modelOperationId ||
          relation.to_operation_id === modelOperationId),
    ) ?? null
  );
}

export function deriveInteractions(
  operations: readonly TraceOperation[],
  relations: readonly TraceRelation[],
): Interaction[] {
  const interactions: Interaction[] = [];
  for (const operation of operations) {
    if (operation.kind !== "model") continue;
    const requestHandoff = phaseRelation(relations, operation.operation_id, "request_handoff");
    const responseOpened = phaseRelation(relations, operation.operation_id, "response_opened");
    const responseTerminal = phaseRelation(relations, operation.operation_id, "response_terminal");
    const observed = Boolean(requestHandoff || responseOpened || responseTerminal);
    const requestSequence =
      (requestHandoff ? evidenceSequences(requestHandoff.evidence)[0] ?? null : null) ??
      sequenceOf(operation, "start");
    const terminalSequence =
      (responseTerminal ? evidenceSequences(responseTerminal.evidence)[0] ?? null : null) ??
      sequenceOf(operation, "end");
    const evidenceIds = [
      ...(requestHandoff?.evidence ?? []),
      ...(responseOpened?.evidence ?? []),
      ...(responseTerminal?.evidence ?? []),
    ]
      .map((ref) => (ref.source === "journal_event" ? ref.event_id : null))
      .filter((id): id is string => id !== null);
    interactions.push({
      id: `interaction:${operation.operation_id}`,
      modelOperationId: operation.operation_id,
      modelCallId:
        (typeof operation.ids.model_call_id === "string"
          ? operation.ids.model_call_id
          : null) ??
        operation.role?.model_call_id ??
        operation.operation_id,
      requestHandoff,
      responseOpened,
      responseTerminal,
      requestSequence,
      terminalSequence,
      basis: observed ? "observed" : "derived",
      evidenceIds,
    });
  }
  return interactions;
}

/** Stable interaction selection id, used by selection targets and deep links. */
export function interactionSelectionId(modelOperationId: string): string {
  return `interaction:${modelOperationId}`;
}
