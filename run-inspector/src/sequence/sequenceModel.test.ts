import { describe, expect, it } from "vitest";

import type {
  EvidenceRef,
  OperationKind,
  TraceEvent,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import { operationStateLabel } from "../lib/format";
import { applyEventsPage, createTrace, type TraceState } from "../stores/traceReducer";
import { iso, makeEvent, makeOperation, makeRelation, RUN_ID, SESSION_ID } from "../test/factories";
import { buildSequenceModel, evidenceIdsForCell } from "./sequenceModel";

function eventId(sequence: number): string {
  return `ev_${String(sequence).padStart(3, "0")}`;
}

function ref(sequence: number): EvidenceRef {
  return {
    source: "journal_event",
    run_id: RUN_ID,
    event_id: eventId(sequence),
    sequence,
  };
}

function timingFor(startSequence: number, endSequence: number | null): TraceOperation["timing"] {
  return {
    start_at: iso(startSequence * 1000),
    end_at: endSequence === null ? null : iso(endSequence * 1000),
    duration_ms: endSequence === null ? null : (endSequence - startSequence) * 1000,
    basis: "measured_boundary",
    start_evidence: ref(startSequence),
    end_evidence: endSequence === null ? null : ref(endSequence),
  };
}

function op(
  operationId: string,
  kind: OperationKind,
  startSequence: number,
  endSequence: number | null,
  overrides: Partial<TraceOperation> = {},
): TraceOperation {
  return makeOperation(operationId, {
    kind,
    evidence: [ref(startSequence)],
    timing: timingFor(startSequence, endSequence),
    ...overrides,
  });
}

function buildTrace(
  operations: readonly TraceOperation[],
  relations: readonly TraceRelation[] = [],
  overrides: { through?: number; events?: TraceEvent[] } = {},
): TraceState {
  const through = overrides.through ?? 12;
  const events =
    overrides.events ??
    Array.from({ length: through }, (_, index) => makeEvent(index + 1));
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

describe("buildSequenceModel", () => {
  it("shows participants only from evidence and orders activations by durable sequence", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_tool_a", "tool", 2, 3, { ids: { step_id: "step_1" }, facts: { tool: "read_file" } }),
      op("op_model", "model", 4, 6, { ids: { step_id: "step_1" }, execution_state: "completed" }),
      op("op_approval", "approval_wait", 5, null, { ids: { step_id: "step_1" }, execution_state: "waiting" }),
      op("op_child", "child_wait", 9, null, { ids: { child_run_id: "run_child" } }),
    ]);

    const model = buildSequenceModel(trace);
    expect(model.participants.map((participant) => participant.id)).toEqual([
      "runtime",
      "model",
      "executor",
      "user",
      "subagent",
    ]);
    expect(model.activations.map((activation) => activation.operationId)).toEqual([
      "op_run",
      "op_tool_a",
      "op_model",
      "op_approval",
      "op_child",
    ]);

    const modelActivation = model.activations.find((item) => item.operationId === "op_model")!;
    expect(modelActivation.startSequence).toBe(4);
    expect(modelActivation.endSequence).toBe(6);
    expect(modelActivation.timed).toBe(true);
    expect(modelActivation.roundId).toBe(`round:${RUN_ID}:op_model`);

    const approval = model.activations.find((item) => item.operationId === "op_approval")!;
    expect(approval.open).toBe(true);
    expect(approval.openLabel).toBe("in flight / open");

    expect(model.steps).toEqual([
      { stepId: "step_1", fromSequence: 2, toSequence: 6 },
    ]);
    // A child wait without step/Round attribution keeps its own identity, never a Round.
    expect(model.activations.find((item) => item.operationId === "op_child")!.roundId).toBeNull();
  });

  it("maps observed message phases with durable direction and interaction identity", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 9),
        op("op_ctx", "context", 2, 2, { ids: { step_id: "step_1" } }),
        op("op_model", "model", 4, 6, { ids: { step_id: "step_1" }, execution_state: "completed" }),
      ],
      [
        makeRelation("rel_ctx", "op_ctx", "op_model", {
          kind: "context_input",
          evidence: [ref(2)],
        }),
        makeRelation("rel_req", "op_run", "op_model", {
          kind: "exchange",
          message_phase: "request_handoff",
          evidence: [ref(4)],
        }),
        makeRelation("rel_opened", "op_model", "op_run", {
          kind: "exchange",
          message_phase: "response_opened",
          evidence: [ref(5)],
        }),
        makeRelation("rel_terminal", "op_model", "op_run", {
          kind: "exchange",
          message_phase: "response_terminal",
          evidence: [ref(6)],
        }),
      ],
    );

    const model = buildSequenceModel(trace);
    expect(model.messages.map((message) => message.id)).toEqual([
      "message:rel_ctx",
      "message:rel_req",
      "message:rel_opened",
      "message:rel_terminal",
    ]);
    expect(model.messages.map((message) => message.kind)).toEqual([
      "request",
      "request",
      "return",
      "return",
    ]);
    expect(model.messages.map((message) => message.style)).toEqual([
      "solid",
      "solid",
      "dashed",
      "dashed",
    ]);

    const contextInput = model.messages.find((message) => message.id === "message:rel_ctx")!;
    expect(contextInput.fromParticipant).toBe("context");
    expect(contextInput.toParticipant).toBe("model");
    expect(contextInput.interactionId).toBeNull();

    for (const id of ["message:rel_req", "message:rel_opened", "message:rel_terminal"]) {
      const message = model.messages.find((item) => item.id === id)!;
      expect(message.interactionId).toBe("interaction:op_model");
      expect(message.relationId).toBe(id.replace("message:", ""));
    }
    expect(model.messages.find((message) => message.id === "message:rel_terminal")!.label).toBe(
      "响应终止",
    );
  });

  it("renders a failed terminal response as a dashed exception with its state basis", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 9),
        op("op_model", "model", 4, 6, {
          ids: { step_id: "step_1" },
          execution_state: "failed",
        }),
      ],
      [
        makeRelation("rel_terminal", "op_model", "op_run", {
          kind: "exchange",
          message_phase: "response_terminal",
          evidence: [ref(6)],
        }),
      ],
    );

    const message = buildSequenceModel(trace).messages.find(
      (item) => item.id === "message:rel_terminal",
    )!;
    expect(message.kind).toBe("exception");
    expect(message.style).toBe("dashed");
    expect(message.label).toContain(operationStateLabel("failed"));
    expect(message.text).toContain("kind=exception");
  });

  it("names a tool activation by capability and action", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_tool", "tool", 2, 3, {
        ids: { step_id: "step_1", capability_id: "tmdb.search", action_id: "read" },
      }),
    ]);

    const model = buildSequenceModel(trace);
    const activation = model.activations.find((candidate) => candidate.operationId === "op_tool");
    expect(activation?.name).toBe("tmdb.search · read");
  });

  it("keeps duplicate tool names on separate tracks and preserves retry identity", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_tool_1", "tool", 2, 3, {
        ids: { invocation_id: "inv_1" },
        facts: { tool: "read_file", attempt: 1 },
        execution_state: "failed",
      }),
      op("op_tool_2", "tool", 4, 5, {
        ids: { invocation_id: "inv_2" },
        facts: { tool: "read_file", attempt: 2 },
        execution_state: "completed",
      }),
    ]);

    const model = buildSequenceModel(trace);
    const tools = model.activations.filter((activation) => activation.kind === "tool");
    expect(tools.map((activation) => activation.name)).toEqual(["read_file", "read_file"]);
    expect(tools.map((activation) => activation.attempt)).toEqual([1, 2]);
    expect(tools.map((activation) => activation.invocationId)).toEqual(["inv_1", "inv_2"]);
    expect(tools.map((activation) => activation.track)).toEqual([0, 1]);
    const executor = model.participants.find((participant) => participant.id === "executor")!;
    expect(executor.tracks).toBe(2);
    expect(executor.operationIds).toEqual(["op_tool_1", "op_tool_2"]);
    expect(model.textRows.some((row) => row.includes("attempt=1"))).toBe(true);
  });

  it("keeps untimed facts ordered last instead of borrowing a neighbour position", () => {
    const untimed = makeOperation("op_untimed", {
      kind: "tool",
      evidence: [],
      timing: {
        start_at: null,
        end_at: null,
        duration_ms: null,
        basis: "unknown",
        start_evidence: null,
        end_evidence: null,
      },
      ids: {},
    });
    const trace = buildTrace([op("op_run", "run", 1, 9), untimed]);

    const model = buildSequenceModel(trace);
    const activation = model.activations.find((item) => item.operationId === "op_untimed")!;
    expect(model.activations[model.activations.length - 1]!.operationId).toBe("op_untimed");
    expect(activation.timed).toBe(false);
    expect(activation.startSequence).toBeNull();
    expect(activation.endSequence).toBeNull();
    expect(activation.open).toBe(true);
  });

  it("derives a tool invocation request only from the durable model_call_id rule", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 3, { ids: { model_call_id: "mc_1" } }),
      op("op_tool", "tool", 4, 5, {
        ids: { model_call_id: "mc_1" },
        facts: { tool: "read_file" },
      }),
    ]);

    const model = buildSequenceModel(trace);
    const derived = model.messages.find(
      (message) => message.id === "derived:tool_invocation:op_model:op_tool",
    )!;
    expect(derived.kind).toBe("request");
    expect(derived.style).toBe("solid");
    expect(derived.basis).toBe("derived");
    expect(derived.derivedRule).toBe("tool_invocation/model_call_id");
    expect(derived.fromParticipant).toBe("model");
    expect(derived.toParticipant).toBe("executor");
    expect(derived.interactionId).toBe("interaction:op_model");
    // Sharing the model call does not prove concurrency: no PAR fragment.
    expect(model.fragments.some((fragment) => fragment.kind === "par")).toBe(false);
  });

  it("keeps resumed/continued facts as event markers with durable sequence", () => {
    const trace = buildTrace(
      [op("op_run", "run", 1, 9)],
      [],
      {
        through: 9,
        events: Array.from({ length: 9 }, (_, index) => {
          const sequence = index + 1;
          if (sequence === 7) return makeEvent(7, { event_type: "agent.run.resumed" });
          if (sequence === 8) return makeEvent(8, { event_type: "agent.run.continued" });
          return makeEvent(sequence);
        }),
      },
    );

    const model = buildSequenceModel(trace);
    expect(model.markers.map((marker) => marker.kind)).toEqual(["resumed", "continued"]);
    expect(model.markers.map((marker) => marker.eventId)).toEqual(["ev_007", "ev_008"]);
    expect(model.textRows).toContain("marker resumed ev_007 sequence=7");
  });

  it("prioritises the selected evidence id inside a cell without dropping the rest", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_tool", "tool", 2, 3, { evidence: [ref(3), ref(2)] }),
    ]);
    const activation = buildSequenceModel(trace).activations.find(
      (item) => item.operationId === "op_tool",
    )!;
    expect(activation.evidenceIds).toEqual(["ev_002", "ev_003"]);
    expect(evidenceIdsForCell(activation, "ev_003")).toEqual(["ev_003", "ev_002"]);
    expect(evidenceIdsForCell(activation, "ev_001")).toEqual(["ev_002", "ev_003"]);
  });
});
