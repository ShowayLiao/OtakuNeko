import { describe, expect, it } from "vitest";

import type {
  EvidenceRef,
  OperationKind,
  TraceEvent,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import { createFixtureInspectorApi, DEMO_LARGE_RUN_ID, DEMO_SESSION_ID } from "../api/fixtures";
import { relationIsDrawable } from "../lib/relations";
import { applyEventsPage, applySnapshot, createTrace, type TraceState } from "../stores/traceReducer";
import { iso, makeEvent, makeOperation, makeRelation, RUN_ID, SESSION_ID } from "../test/factories";
import {
  collapseGraphModel,
  graphNodeId,
  graphRoundNodeId,
  projectGraph,
} from "./graphProjection";
import { layoutGraph, layoutInputFingerprint } from "./layout";
import { buildRounds, roundForOperation } from "./rounds";

function eventId(sequence: number): string {
  return `ev_${String(sequence).padStart(3, "0")}`;
}

function ref(sequence: number): EvidenceRef {
  return { source: "journal_event", run_id: RUN_ID, event_id: eventId(sequence), sequence };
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
  eventOverrides: Readonly<Record<number, Partial<TraceEvent>>> = {},
): TraceState {
  const events = Array.from({ length: through }, (_, index) =>
    makeEvent(index + 1, eventOverrides[index + 1] ?? {}),
  );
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

describe("graph projection V2", () => {
  it("never turns same-batch or same-Step membership into concurrency or data flow", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 3, {
        ids: { model_call_id: "mc_1", step_id: "step_1" },
        execution_state: "completed",
      }),
      op("op_tool_a", "tool", 4, 5, { ids: { step_id: "step_1" }, execution_state: "completed" }),
      op("op_tool_b", "tool", 6, 7, { ids: { step_id: "step_1" }, execution_state: "completed" }),
    ]);

    const model = projectGraph([trace]);
    expect(model.edges).toHaveLength(0);
    expect(model.stats.derivedEdgeCount).toBe(0);
    // They still group into one Round by verifiable step attribution — grouping is not an arrow.
    expect(model.rounds).toHaveLength(1);
    const roundOperationIds = model.nodes
      .filter((node) => node.roundId === model.rounds[0]!.roundId)
      .map((node) => node.operationId);
    expect(roundOperationIds).toEqual(["op_model", "op_tool_a", "op_tool_b"]);
    expect(model.textRows.some((row) => row.text.includes("derived relation"))).toBe(false);
  });

  it("shows a tool's capability and action instead of the bare action id", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 6),
        op("op_tool", "tool", 2, 3, {
          ids: { capability_id: "tmdb.search", action_id: "read", invocation_id: "inv_1" },
        }),
      ],
      [],
      6,
    );

    const graph = projectGraph([trace], "run");
    const node = graph.nodes.find((candidate) => candidate.operationId === "op_tool");
    expect(node?.title).toBe("tmdb.search · read");
    expect(node?.toolName).toBe("tmdb.search · read");
  });

  it("keeps observed relations and the documented derived model_call_id rule separate", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 9),
        op("op_context", "context", 2, 2, { ids: { step_id: "step_1" } }),
        op("op_model", "model", 2, 3, {
          ids: { model_call_id: "mc_1", step_id: "step_1" },
          execution_state: "completed",
        }),
        op("op_tool_observed", "tool", 4, 5, { ids: { step_id: "step_1" } }),
        op("op_tool_derived", "tool", 6, 7, {
          ids: { model_call_id: "mc_1", step_id: "step_1" },
        }),
      ],
      [
        makeRelation("rel_observed", "op_model", "op_tool_observed", {
          kind: "caused",
          evidence: [ref(4)],
        }),
        makeRelation("rel_context", "op_model", "op_context", {
          kind: "context_input",
          evidence: [ref(2)],
        }),
      ],
    );

    const model = projectGraph([trace]);
    const observed = model.edges.find((edge) => edge.relationId === "rel_observed")!;
    expect(observed.basis).toBe("observed");
    expect(observed.category).toBe("control_flow");
    expect(observed.drawable).toBe(true);
    expect(observed.derivedRule).toBeNull();
    expect(observed.evidenceIds).toEqual(["ev_004"]);

    // context_input is stored model -> context by the Host; the UI arrow flows context -> model.
    const contextEdge = model.edges.find((edge) => edge.relationId === "rel_context")!;
    expect(contextEdge.arrowSource).toBe(graphNodeId(RUN_ID, "op_context"));
    expect(contextEdge.arrowTarget).toBe(graphNodeId(RUN_ID, "op_model"));

    const derivedId = `derived:model_call_id:${RUN_ID}:op_model:op_tool_derived`;
    const derived = model.edges.find((edge) => edge.relationId === derivedId)!;
    expect(derived.basis).toBe("derived");
    expect(derived.kind).toBe("model_proposed");
    expect(derived.category).toBe("data_flow");
    expect(derived.drawable).toBe(true);
    expect(derived.derivedRule).toBe("model_call_id");
    expect(derived.evidenceIds).toEqual(["ev_002", "ev_006"]);
    expect(derived.inputs).toContain("model_call_id:mc_1");
    expect(derived.inputs).toContain("op_model");
    expect(derived.inputs).toContain("op_tool_derived");
    expect(derived.arrowSource).toBe(graphNodeId(RUN_ID, "op_model"));
    expect(derived.arrowTarget).toBe(graphNodeId(RUN_ID, "op_tool_derived"));
    expect(model.stats.derivedEdgeCount).toBe(1);
    // The observed relation already explains op_model -> op_tool_observed; no duplicate derived arrow.
    expect(model.edges.filter((edge) => edge.relationId.includes("op_tool_observed"))).toHaveLength(0);
    expect(model.textRows.some((row) => row.text.includes("rule=model_call_id"))).toBe(true);
  });

  it("drops relations with a missing endpoint and marks evidence-less relations as not drawable", () => {
    const dangling = projectGraph([
      buildTrace(
        [op("op_run", "run", 1, 9), op("op_model", "model", 2, 3)],
        [makeRelation("rel_dangling", "op_run", "op_missing", { evidence: [ref(1)] })],
      ),
    ]);
    expect(dangling.edges).toHaveLength(0);
    expect(dangling.stats.danglingRelationCount).toBe(1);
    expect(dangling.textRows.some((row) => row.text.includes("rel_dangling"))).toBe(false);

    const unevidencedTrace = buildTrace(
      [op("op_run", "run", 1, 9), op("op_model", "model", 2, 3)],
      [makeRelation("rel_no_evidence", "op_run", "op_model", { kind: "caused" })],
    );
    const unevidenced = projectGraph([unevidencedTrace]);
    expect(unevidenced.edges).toHaveLength(1);
    expect(unevidenced.edges[0]!.drawable).toBe(false);
    expect(unevidenced.edges[0]!.basis).toBe("derived");
    expect(unevidenced.stats.unevidencedRelationCount).toBe(1);
    expect(unevidenced.stats.danglingRelationCount).toBe(0);
    expect(
      relationIsDrawable(
        unevidencedTrace.relations[0]!,
        new Set(unevidencedTrace.operations.map((operation) => operation.operation_id)),
      ),
    ).toBe(false);
    expect(unevidenced.textRows.some((row) => row.text.includes("drawable=no"))).toBe(true);
  });

  it("groups Rounds by verifiable attribution, keeps stable ids and collapses history", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_context", "context", 2, 2, {
        ids: { step_id: "step_1" },
        execution_state: "completed",
      }),
      op("op_model", "model", 3, 5, {
        ids: { step_id: "step_1", model_call_id: "mc_1" },
        execution_state: "completed",
      }),
      op("op_tool", "tool", 6, 7, { ids: { step_id: "step_1" }, execution_state: "completed" }),
      op("op_orphan", "tool", 8, 9, { execution_state: "completed" }),
    ]);

    const model = projectGraph([trace]);
    expect(model.rounds).toHaveLength(1);
    const round = model.rounds[0]!;
    expect(round.roundId).toBe(`round:${RUN_ID}:op_model`);
    expect(round.index).toBe(1);
    expect(round.basis).toBe("model_call");
    expect(round.stepId).toBe("step_1");
    expect(round.modelOperationId).toBe("op_model");
    expect(
      model.nodes
        .filter((node) => node.roundId === round.roundId)
        .map((node) => node.operationId),
    ).toEqual(["op_context", "op_model", "op_tool"]);
    expect(round.startSequence).toBe(2);
    expect(round.endSequence).toBe(7);
    expect(round.open).toBe(false);
    expect(round.active).toBe(false);
    expect(round.error).toBe(false);
    expect(round.defaultCollapsed).toBe(true);

    const roundIdByOperation = new Map(
      model.nodes.map((node) => [node.operationId, node.roundId] as const),
    );
    expect(roundIdByOperation.get("op_model")).toBe(round.roundId);
    expect(roundIdByOperation.get("op_orphan")).toBeNull();
    expect(roundIdByOperation.get("op_run")).toBeNull();
    expect(graphRoundNodeId(round.roundId)).toBe(`round-node:${round.roundId}`);

    const collapsed = collapseGraphModel(model, new Set([round.roundId]));
    expect(collapsed.nodes).toHaveLength(3);
    const summary = collapsed.nodes.find((node) => node.isRoundSummary)!;
    expect(summary.id).toBe(graphRoundNodeId(round.roundId));
    expect(summary.operationId).toBe("op_model");
    expect(summary.label).toBe("Round 01 · 3 ops");
    expect(summary.roundId).toBe(round.roundId);
    expect(collapsed.rounds[0]!.collapsed).toBe(true);
    expect(collapsed.rounds[0]!.nodeIds).toEqual([summary.id]);
    expect(collapsed.stats.nodeCount).toBe(3);
  });

  it("joins only through durable evidence-event attribution and leaves unverifiable operations alone", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 20),
        op("op_model_1", "model", 2, 3, {
          ids: { model_call_id: "mc_1", step_id: "step_1" },
          execution_state: "completed",
        }),
        op("op_model_2", "model", 5, 6, {
          ids: { model_call_id: "mc_2", step_id: "step_2" },
          execution_state: "completed",
        }),
        op("op_approval", "approval_wait", 12, 13, {
          ids: { review_id: "ap_1", invocation_id: "inv_5" },
          execution_state: "resolved",
        }),
        op("op_child", "child_wait", 14, 15, {
          ids: { child_run_id: "run_child" },
          execution_state: "resolved",
        }),
        op("op_tool_evidence", "tool", 16, 17, {
          ids: { invocation_id: "inv_9" },
          execution_state: "completed",
        }),
        op("op_compaction", "compaction", 18, 19, {
          ids: { compaction_id: "cmp_1" },
          execution_state: "completed",
        }),
        op("op_approval_relation", "approval_wait", 10, 11, {
          ids: { review_id: "ap_rel", invocation_id: "inv_6" },
          execution_state: "resolved",
        }),
        op("op_wait_on_run", "approval_wait", 6, 7, {
          ids: { review_id: "ap_run" },
          execution_state: "waiting",
        }),
      ],
      [
        makeRelation("rel_wait", "op_model_2", "op_approval_relation", {
          kind: "requested_wait",
          evidence: [ref(10)],
        }),
        makeRelation("rel_run_wait", "op_run", "op_wait_on_run", {
          kind: "requested_wait",
          evidence: [ref(6)],
        }),
      ],
      20,
      {
        12: { ids: { run_id: RUN_ID, review_id: "ap_1", step_id: "step_2" } },
        14: { ids: { run_id: RUN_ID, child_run_id: "run_child", step_id: "step_2" } },
        16: { ids: { run_id: RUN_ID, invocation_id: "inv_9", model_call_id: "mc_2" } },
        18: { ids: { run_id: RUN_ID, compaction_id: "cmp_1" } },
      },
    );

    const rounds = buildRounds(trace);
    expect(rounds).toHaveLength(2);
    const secondRound = rounds.find((round) => round.modelOperationId === "op_model_2")!;
    expect(roundForOperation(rounds, "op_approval")?.roundId).toBe(secondRound.roundId);
    expect(roundForOperation(rounds, "op_child")?.roundId).toBe(secondRound.roundId);
    expect(roundForOperation(rounds, "op_tool_evidence")?.roundId).toBe(secondRound.roundId);
    // Explicit Host wait relations attribute too, but a relation that only touches the
    // run root does not: the run is not a Round member.
    expect(roundForOperation(rounds, "op_approval_relation")?.roundId).toBe(secondRound.roundId);
    expect(roundForOperation(rounds, "op_wait_on_run")).toBeNull();
    // No durable event carries an attribution fact for the compaction — honest
    // degradation, it stays outside every Round.
    expect(roundForOperation(rounds, "op_compaction")).toBeNull();
    // Grouping is not a data-flow claim: attribution creates no derived arrows.
    const projected = projectGraph([trace]);
    expect(projected.stats.derivedEdgeCount).toBe(0);
    expect(projected.edges.filter((edge) => edge.kind === "caused")).toHaveLength(0);
  });

  it("projects and lays out the 240-node fixture, and collapse genuinely shrinks it", async () => {
    const api = createFixtureInspectorApi();
    const snapshot = await api.fetchSnapshot(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID, null);
    const trace = applySnapshot(
      createTrace(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID, 0),
      snapshot,
      0,
    );
    const model = projectGraph([trace]);
    expect(model.nodes).toHaveLength(240);
    expect(model.rounds.length).toBeGreaterThan(100);
    expect(layoutInputFingerprint(model)).toBe(
      layoutInputFingerprint(projectGraph([trace])),
    );

    const collapsedIds = new Set(
      model.rounds.filter((round) => round.defaultCollapsed).map((round) => round.roundId),
    );
    expect(collapsedIds.size).toBeGreaterThan(0);
    const collapsed = collapseGraphModel(model, collapsedIds);
    expect(collapsed.nodes.length).toBeLessThan(model.nodes.length);
    expect(collapsed.nodes.length).toBeGreaterThanOrEqual(model.rounds.length);

    const result = await layoutGraph(model, { timeoutMs: 20000 });
    expect(result.ok).toBe(true);
    expect(result.nodes).toHaveLength(240);
  }, 30000);
});
