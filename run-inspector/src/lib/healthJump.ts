/**
 * Maps a health issue to rendered projections so the UI can select and scroll to it.
 * Pure: no DOM, no store.
 *
 * V2-3: one issue can have several verifiable candidates (operation, interaction,
 * relation, event) — each target names its primary Inspector view and the views where
 * the same selection is renderable. `findHealthJumpTarget` stays the backward-compatible
 * "first target" API used by HealthPanel.
 */
import type { HealthIssue, TraceOperation, TraceRelation } from "../api/contract";
import type { TraceState } from "../stores/traceReducer";
import type { InspectorView, Selection } from "../types";
import { selectionKey } from "../types";
import { deriveInteractions, interactionSelectionId } from "./relations";

export type HealthJumpReason = "operation" | "relation" | "event" | "interaction" | "run";

export interface HealthJumpTarget {
  selection: Selection;
  reason: HealthJumpReason;
  /** Suggested view to jump to (first entry is primary). */
  view?: InspectorView;
  /** Every Inspector view that can render this selection. */
  views?: InspectorView[];
}

export interface HealthJumpTargetsResult {
  targets: HealthJumpTarget[];
  reason: HealthJumpReason;
}

/** Views that can show each selection kind (evidence permitting). */
export const HEALTH_JUMP_VIEWS: Readonly<Record<HealthJumpReason, readonly InspectorView[]>> = {
  operation: ["events", "graph", "sequence", "trace"],
  interaction: ["graph", "sequence", "trace"],
  relation: ["events", "graph", "trace"],
  event: ["events", "sequence", "trace"],
  run: ["events", "graph", "sequence", "trace"],
};

const PRIMARY_VIEW: Readonly<Record<HealthJumpReason, InspectorView>> = {
  operation: "graph",
  interaction: "sequence",
  relation: "graph",
  event: "events",
  run: "events",
};

function evidenceEventIds(evidence: readonly unknown[]): string[] {
  const ids: string[] = [];
  for (const ref of evidence) {
    if (typeof ref !== "object" || ref === null) continue;
    const record = ref as { source?: unknown; event_id?: unknown };
    if (record.source === "journal_event" && typeof record.event_id === "string") {
      ids.push(record.event_id);
    }
  }
  return ids;
}

function operationEventIds(operation: TraceOperation): string[] {
  return [
    ...evidenceEventIds(operation.evidence),
    ...evidenceEventIds(
      [operation.timing.start_evidence, operation.timing.end_evidence].filter(
        (ref): ref is NonNullable<typeof ref> => ref !== null && ref !== undefined,
      ),
    ),
  ];
}

function relationEventIds(relation: TraceRelation): string[] {
  return evidenceEventIds(relation.evidence);
}

function firstOperation(trace: TraceState, ids: ReadonlySet<string>): TraceOperation | null {
  return (
    trace.operations.find((item) =>
      operationEventIds(item).some((id) => ids.has(id)),
    ) ?? null
  );
}

function firstRelation(trace: TraceState, ids: ReadonlySet<string>): TraceRelation | null {
  return (
    trace.relations.find((item) => relationEventIds(item).some((id) => ids.has(id))) ?? null
  );
}

function eventFromEvidence(
  trace: TraceState,
  ids: ReadonlySet<string>,
): Selection | null {
  const event = trace.events.find((item) => ids.has(item.event_id));
  return event ? { kind: "event", id: event.event_id, runId: trace.runId } : null;
}

function firstEventInRange(trace: TraceState, issue: HealthIssue): Selection | null {
  const from = issue.range?.from_sequence ?? null;
  if (from === null) return null;
  const event =
    trace.events.find((item) => item.sequence >= from) ?? trace.events[trace.events.length - 1];
  return event ? { kind: "event", id: event.event_id, runId: trace.runId } : null;
}

function makeTarget(
  selection: Selection,
  reason: HealthJumpReason,
): HealthJumpTarget {
  return {
    selection,
    reason,
    view: PRIMARY_VIEW[reason],
    views: [...HEALTH_JUMP_VIEWS[reason]],
  };
}

/**
 * Every verifiable target for one issue, most specific first. A target is only emitted
 * when the trace really contains the referenced fact; the run itself is the last-resort
 * target so callers always have something to select.
 */
export function findHealthJumpTargets(
  trace: TraceState,
  issue: HealthIssue,
): HealthJumpTargetsResult {
  const ids = new Set(evidenceEventIds(issue.evidence));
  const relationFirst = issue.code === "unresolved_relation";
  const operation = firstOperation(trace, ids);
  const relation = firstRelation(trace, ids);
  const event = eventFromEvidence(trace, ids) ?? firstEventInRange(trace, issue);
  const interactions = deriveInteractions(trace.operations, trace.relations);
  const interaction = operation
    ? (interactions.find(
        (item) => item.modelOperationId === operation.operation_id,
      ) ?? null)
    : (interactions.find((item) => item.evidenceIds.some((id) => ids.has(id))) ?? null);

  const targets: HealthJumpTarget[] = [];
  const push = (target: HealthJumpTarget | null): void => {
    if (!target) return;
    const key = `${target.view}:${selectionKey(target.selection)}`;
    if (targets.some((item) => `${item.view}:${selectionKey(item.selection)}` === key)) return;
    targets.push(target);
  };

  const operationTarget = operation
    ? makeTarget({ kind: "operation", id: operation.operation_id, runId: trace.runId }, "operation")
    : null;
  const interactionTarget = interaction
    ? makeTarget(
        {
          kind: "interaction",
          id: interactionSelectionId(interaction.modelOperationId),
          runId: trace.runId,
        },
        "interaction",
      )
    : null;
  const relationTarget = relation
    ? makeTarget({ kind: "relation", id: relation.relation_id, runId: trace.runId }, "relation")
    : null;
  const eventTarget = event
    ? makeTarget({ ...event, runId: trace.runId }, "event")
    : null;

  if (relationFirst) {
    push(relationTarget);
    push(operationTarget);
    push(interactionTarget);
    push(eventTarget);
  } else {
    push(operationTarget);
    push(interactionTarget);
    push(relationTarget);
    push(eventTarget);
  }

  if (targets.length === 0) {
    targets.push(
      makeTarget({ kind: "run", id: trace.runId, runId: trace.runId }, "run"),
    );
  }

  return { targets, reason: targets[0]!.reason };
}

/**
 * Backward-compatible single-target helper: the first (most specific) target, with the
 * exact legacy selection shape (no runId field).
 */
export function findHealthJumpTarget(trace: TraceState, issue: HealthIssue): HealthJumpTarget {
  const { targets } = findHealthJumpTargets(trace, issue);
  const first = targets[0]!;
  const selection: Selection = { kind: first.selection.kind, id: first.selection.id };
  return { selection, reason: first.reason };
}

/** Best-effort scroll for the selected card; safe in jsdom/headless. */
export function scrollSelectionIntoView(): void {
  if (typeof document === "undefined") return;
  const node = document.querySelector(".is-selected");
  if (node instanceof HTMLElement && typeof node.scrollIntoView === "function") {
    node.scrollIntoView({ block: "center" });
  }
}
