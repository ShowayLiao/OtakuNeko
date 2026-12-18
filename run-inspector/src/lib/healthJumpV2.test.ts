import { describe, expect, it } from "vitest";

import type { EvidenceRef, HealthIssue, TraceOperation, TraceRelation } from "../api/contract";
import {
  findHealthJumpTarget,
  findHealthJumpTargets,
  HEALTH_JUMP_VIEWS,
} from "../lib/healthJump";
import { applyEventsPage, createTrace, type TraceState } from "../stores/traceReducer";
import { iso, makeEvent, makeOperation, makeRelation, RUN_ID, SESSION_ID } from "../test/factories";

function ref(sequence: number): EvidenceRef {
  return {
    source: "journal_event",
    run_id: RUN_ID,
    event_id: `ev_${String(sequence).padStart(3, "0")}`,
    sequence,
  };
}

function op(
  operationId: string,
  kind: TraceOperation["kind"],
  startSequence: number,
  endSequence: number | null,
  overrides: Partial<TraceOperation> = {},
): TraceOperation {
  return makeOperation(operationId, {
    kind,
    evidence: [ref(startSequence)],
    timing: {
      start_at: iso(startSequence * 1000),
      end_at: endSequence === null ? null : iso(endSequence * 1000),
      duration_ms: endSequence === null ? null : (endSequence - startSequence) * 1000,
      basis: "measured_boundary",
      start_evidence: ref(startSequence),
      end_evidence: endSequence === null ? null : ref(endSequence),
    },
    ...overrides,
  });
}

function buildTrace(
  operations: readonly TraceOperation[],
  relations: readonly TraceRelation[] = [],
  through = 12,
): TraceState {
  const events = Array.from({ length: through }, (_, index) => makeEvent(index + 1));
  return applyEventsPage(
    createTrace(SESSION_ID, RUN_ID, 0),
    {
      events,
      operation_upserts: [...operations],
      relation_upserts: [...relations],
      through_sequence: through,
    },
    1000,
  );
}

function interactionTrace(): TraceState {
  return buildTrace(
    [
      op("op_run", "run", 1, 12),
      op("op_model", "model", 2, 3, {
        ids: { model_call_id: "mc_1" },
        execution_state: "completed",
      }),
      op("op_tool", "tool", 4, 5, { execution_state: "completed" }),
    ],
    [
      makeRelation("rel_rsp", "op_run", "op_model", {
        kind: "exchange",
        message_phase: "response_opened",
        evidence: [ref(2)],
      }),
      makeRelation("rel_req", "op_model", "op_tool", {
        kind: "exchange",
        message_phase: "request_handoff",
        evidence: [ref(4)],
      }),
    ],
  );
}

describe("findHealthJumpTargets", () => {
  it("returns every verifiable candidate for one issue, most specific first", () => {
    const trace = interactionTrace();
    const issue: HealthIssue = {
      code: "incomplete_operation",
      severity: "warning",
      evidence: [ref(4)],
    };

    const { targets, reason } = findHealthJumpTargets(trace, issue);
    expect(reason).toBe("operation");
    expect(targets.map((target) => target.reason)).toEqual(["operation", "relation", "event"]);

    const [operation, relation, event] = targets;
    expect(operation!.selection).toEqual({ kind: "operation", id: "op_tool", runId: RUN_ID });
    expect(operation!.view).toBe("graph");
    expect(operation!.views).toEqual(["events", "graph", "sequence", "trace"]);
    expect(relation!.selection).toEqual({ kind: "relation", id: "rel_req", runId: RUN_ID });
    expect(relation!.views).toEqual(["events", "graph", "trace"]);
    expect(event!.selection).toEqual({ kind: "event", id: "ev_004", runId: RUN_ID });
    expect(event!.views).toEqual(["events", "sequence", "trace"]);
    expect(HEALTH_JUMP_VIEWS.operation).toEqual(["events", "graph", "sequence", "trace"]);
  });

  it("targets the interaction around an evidenced model call", () => {
    const trace = interactionTrace();
    const issue: HealthIssue = {
      code: "incomplete_operation",
      severity: "warning",
      evidence: [ref(2)],
    };

    const { targets } = findHealthJumpTargets(trace, issue);
    expect(targets.map((target) => target.reason)).toEqual([
      "operation",
      "interaction",
      "relation",
      "event",
    ]);

    const interaction = targets.find((target) => target.reason === "interaction")!;
    expect(interaction.selection).toEqual({
      kind: "interaction",
      id: "interaction:op_model",
      runId: RUN_ID,
    });
    expect(interaction.view).toBe("sequence");
    expect(interaction.views).toEqual(["graph", "sequence", "trace"]);
  });

  it("prefers the relation for unresolved_relation issues", () => {
    const trace = interactionTrace();
    const { targets, reason } = findHealthJumpTargets(trace, {
      code: "unresolved_relation",
      severity: "error",
      evidence: [ref(4)],
    });
    expect(reason).toBe("relation");
    expect(targets[0]!.reason).toBe("relation");
    expect(targets[0]!.selection).toEqual({ kind: "relation", id: "rel_req", runId: RUN_ID });
  });

  it("reports a run fallback with a reason when no fact is verifiable", () => {
    const trace = buildTrace([op("op_run", "run", 1, 12)]);
    const { targets, reason } = findHealthJumpTargets(trace, {
      code: "observation_stale",
      severity: "warning",
      evidence: [],
    });

    expect(reason).toBe("run");
    expect(targets).toHaveLength(1);
    const target = targets[0]!;
    expect(target.reason).toBe("run");
    expect(target.selection).toEqual({ kind: "run", id: RUN_ID, runId: RUN_ID });
    expect(target.view).toBe("events");
    expect(target.views).toEqual(["events", "graph", "sequence", "trace"]);
  });

  it("falls back to the first event inside the checked range", () => {
    const trace = buildTrace([op("op_run", "run", 1, 12)]);
    const { targets, reason } = findHealthJumpTargets(trace, {
      code: "retained_history_partial",
      severity: "warning",
      evidence: [],
      range: { from_sequence: 4, through_sequence: 6 },
    });

    expect(reason).toBe("event");
    expect(targets[0]!.selection).toEqual({ kind: "event", id: "ev_004", runId: RUN_ID });
    expect(targets[0]!.view).toBe("events");
    expect(targets[0]!.views).toEqual(["events", "sequence", "trace"]);
  });

  it("keeps findHealthJumpTarget backward compatible with a plain selection shape", () => {
    const trace = interactionTrace();
    const target = findHealthJumpTarget(trace, {
      code: "incomplete_operation",
      severity: "warning",
      evidence: [ref(4)],
    });
    expect(target).toEqual({
      selection: { kind: "operation", id: "op_tool" },
      reason: "operation",
    });

    const missing = findHealthJumpTarget(trace, {
      code: "observation_stale",
      severity: "warning",
      evidence: [],
    });
    expect(missing).toEqual({
      selection: { kind: "run", id: RUN_ID },
      reason: "run",
    });
  });
});
