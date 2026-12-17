import { describe, expect, it } from "vitest";

import type {
  EvidenceRef,
  OperationKind,
  OperationRole,
  OperationState,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import { createFixtureInspectorApi, DEMO_LARGE_RUN_ID, DEMO_SESSION_ID } from "../api/fixtures";
import { projectGraph } from "./graphProjection";
import { planGraphLayout } from "./layout";
import { buildRounds } from "./rounds";
import { applyEventsPage, applySnapshot, createTrace } from "../stores/traceReducer";
import {
  RUN_ID,
  SESSION_ID,
  iso,
  makeEvent,
  makeOperation,
  makeRelation,
} from "../test/factories";

const EVIDENCE_SEQUENCES = 40;

function traceOf(
  operations: TraceOperation[],
  relations: TraceRelation[] = [],
  throughSequence = EVIDENCE_SEQUENCES,
) {
  const events = Array.from({ length: throughSequence }, (_, index) => makeEvent(index + 1));
  return applyEventsPage(
    createTrace(SESSION_ID, RUN_ID, 0),
    {
      events,
      operation_upserts: operations,
      relation_upserts: relations,
      through_sequence: throughSequence,
    },
    1000,
  );
}

function eventRef(sequence: number): EvidenceRef {
  return {
    source: "journal_event",
    run_id: RUN_ID,
    event_id: `ev_${String(sequence).padStart(3, "0")}`,
    sequence,
  };
}

interface TimedOperationOptions {
  start?: number;
  end?: number | null;
  state?: OperationState;
  ids?: Record<string, string>;
  role?: OperationRole | null;
  facts?: Record<string, string | number | boolean | null>;
  safeCode?: string;
  payloadSlots?: TraceOperation["payload_slots"];
}

function timedOperation(
  operationId: string,
  kind: OperationKind,
  options: TimedOperationOptions = {},
): TraceOperation {
  const start = options.start ?? 1;
  const end = options.end === undefined ? start + 1 : options.end;
  const startEvidence = eventRef(start);
  const endEvidence = end === null ? null : eventRef(end);
  return makeOperation(operationId, {
    kind,
    execution_state: options.state ?? "completed",
    ids: options.ids ?? {},
    role: options.role ?? null,
    facts: options.facts ?? {},
    safe_code: options.safeCode ?? null,
    evidence: endEvidence ? [startEvidence, endEvidence] : [startEvidence],
    timing: {
      start_at: iso(start * 1000),
      end_at: end === null ? null : iso(end * 1000),
      duration_ms: end === null ? null : (end - start) * 1000,
      basis: "measured_boundary",
      start_evidence: startEvidence,
      end_evidence: endEvidence,
    },
    payload_slots: options.payloadSlots ?? [],
  });
}

function expandedOverrides(roundIds: readonly string[]): Record<string, boolean> {
  return Object.fromEntries(roundIds.map((roundId) => [roundId, false]));
}

describe("planGraphLayout: Round containers", () => {
  it("keeps same-Step tool batches serial: one Round, no concurrency edges or tool-to-tool arrows", () => {
    const trace = traceOf([
      timedOperation("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      timedOperation("op_tool_a", "tool", { ids: { step_id: "step_1" }, start: 2, end: 3 }),
      timedOperation("op_tool_b", "tool", { ids: { step_id: "step_1" }, start: 3, end: 4 }),
    ]);
    const model = projectGraph([trace], "run");
    const rounds = buildRounds(trace);
    expect(rounds).toHaveLength(1);
    const plan = planGraphLayout(model, { overrides: expandedOverrides([rounds[0]!.roundId]) });
    expect(plan.containers).toHaveLength(1);
    const container = plan.containers[0]!;
    expect(container.roundId).toBe(rounds[0]!.roundId);
    expect(container.cards.map((card) => card.role).sort()).toEqual(["model", "tool", "tool"]);
    // Same batch alone never proves concurrency: no relation-derived connectors at all.
    expect(plan.edges).toHaveLength(0);
    expect(container.relationIds).toHaveLength(0);
    expect(container.arrows.every((arrow) => arrow.fromRole !== "tool")).toBe(true);
  });

  it("stacks evidenced Round containers vertically in durable Round order", () => {
    const trace = traceOf([
      timedOperation("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      timedOperation("op_tool_1", "tool", { ids: { step_id: "step_1" }, start: 2, end: 3 }),
      timedOperation("op_model_2", "model", { ids: { step_id: "step_2" }, start: 5, end: 7 }),
      timedOperation("op_tool_2", "tool", { ids: { step_id: "step_2" }, start: 6, end: 7 }),
    ]);
    const model = projectGraph([trace], "run");
    const rounds = buildRounds(trace);
    expect(rounds).toHaveLength(2);
    const plan = planGraphLayout(model);
    expect(plan.containers.map((container) => container.label)).toEqual(["ROUND 01", "ROUND 02"]);
    expect(plan.containers[0]!.roundId).toBe(rounds[0]!.roundId);
    expect(plan.containers[1]!.roundId).toBe(rounds[1]!.roundId);
    expect(plan.containers[1]!.y).toBeGreaterThan(plan.containers[0]!.y);
    // History Rounds are collapsed by default; only the header row is visible.
    expect(plan.containers.every((container) => container.collapsed)).toBe(true);
    expect(plan.containers.every((container) => container.height === 48)).toBe(true);
    const expanded = planGraphLayout(model, {
      overrides: expandedOverrides(rounds.map((round) => round.roundId)),
    });
    expect(expanded.containers.every((container) => !container.collapsed)).toBe(true);
    expect(expanded.containers.every((container) => container.height > 48)).toBe(true);
    expect(expanded.cardCount).toBe(4);
  });

  it("expands the active Round while collapsing completed history", () => {
    const trace = traceOf([
      timedOperation("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      timedOperation("op_model_2", "model", {
        ids: { step_id: "step_2" },
        start: 5,
        end: null,
        state: "started",
      }),
    ]);
    const plan = planGraphLayout(projectGraph([trace], "run"));
    expect(plan.containers).toHaveLength(2);
    expect(plan.containers[0]!.collapsed).toBe(true);
    expect(plan.containers[1]!.collapsed).toBe(false);
    expect(plan.containers[1]!.statusText).toBe("Running · current operation");
    expect(plan.containers[1]!.statusTone).toBe("active");
  });

  it("renders design card content: uppercase kinds, titles, meta and error codes without raw ids", () => {
    const trace = traceOf([
      timedOperation("op_context", "context", {
        ids: { model_call_id: "mc_1", step_id: "step_1" },
        facts: { token_count: 4096 },
        start: 1,
        end: 2,
      }),
      timedOperation("op_model_1", "model", {
        ids: { model_call_id: "mc_1", step_id: "step_1" },
        role: { role: "main", model_call_id: "mc_1" },
        start: 2,
        end: 4.77,
      }),
      timedOperation("op_tool_ok", "tool", {
        ids: { action_id: "read_file", step_id: "step_1", model_call_id: "mc_1" },
        facts: { result_count: 12 },
        start: 5,
        end: 6.89,
      }),
      timedOperation("op_tool_failed", "tool", {
        ids: { action_id: "bash", step_id: "step_1", model_call_id: "mc_1" },
        facts: { tool: "bash" },
        safeCode: "UpstreamError",
        start: 8,
        end: 11.46,
        state: "failed",
      }),
    ]);
    const rounds = buildRounds(trace);
    expect(rounds).toHaveLength(1);
    const plan = planGraphLayout(projectGraph([trace], "run"), {
      overrides: expandedOverrides([rounds[0]!.roundId]),
    });
    const container = plan.containers[0]!;
    const context = container.cards.find((card) => card.role === "context")!;
    expect(context.kindLabel).toBe("CONTEXT");
    expect(context.title).toBe("Context snapshot");
    expect(context.subtitle).toBe("4.1k tokens");
    const model = container.cards.find((card) => card.role === "model")!;
    expect(model.kindLabel).toBe("MODEL #01");
    expect(model.title).toBe("Model inference");
    expect(model.subtitle).toContain("2.77s");
    expect(model.subtitle).toContain("2 tool calls");
    const okTool = container.cards.find((card) => card.operationId === "op_tool_ok")!;
    expect(okTool.kindLabel).toBe("TOOL · COMPLETED");
    expect(okTool.title).toBe("read_file");
    expect(okTool.subtitle).toContain("1.89s");
    expect(okTool.subtitle).toContain("12 results");
    const failedTool = container.cards.find((card) => card.operationId === "op_tool_failed")!;
    expect(failedTool.kindLabel).toBe("TOOL · FAILED");
    expect(failedTool.title).toBe("bash");
    expect(failedTool.failed).toBe(true);
    expect(failedTool.errorCode).toBe("UpstreamError");
    expect(container.statusText).toBe("1 failed");
    expect(container.statusTone).toBe("error");
    // No raw durable IDs replace the design labels.
    expect(container.cards.every((card) => !/round:/.test(card.title))).toBe(true);
    expect(container.cards.every((card) => !/round:/.test(card.kindLabel))).toBe(true);
  });

  it("lays tools horizontally with wrap and draws context -> model -> tool arrows downward", () => {
    const tools = [1, 2, 3, 4].map((index) =>
      timedOperation(`op_tool_${index}`, "tool", {
        ids: { action_id: `tool_${index}`, step_id: "step_1" },
        start: 2 + index,
        end: 3 + index,
      }),
    );
    const trace = traceOf([
      timedOperation("op_context", "context", {
        ids: { step_id: "step_1" },
        facts: { token_count: 2048 },
        start: 1,
        end: 2,
      }),
      timedOperation("op_model_1", "model", {
        ids: { step_id: "step_1" },
        role: { role: "main", model_call_id: "mc_1" },
        start: 2,
        end: 4,
      }),
      ...tools,
    ]);
    const rounds = buildRounds(trace);
    const plan = planGraphLayout(projectGraph([trace], "run"), {
      overrides: expandedOverrides([rounds[0]!.roundId]),
    });
    const container = plan.containers[0]!;
    const toolCards = container.cards.filter((card) => card.role === "tool");
    expect(toolCards).toHaveLength(4);
    const firstRow = toolCards.slice(0, 3);
    expect(firstRow[1]!.y).toBe(firstRow[0]!.y);
    expect(firstRow[2]!.y).toBe(firstRow[0]!.y);
    expect(toolCards[3]!.y).toBeGreaterThan(firstRow[0]!.y);
    expect(firstRow[1]!.x).toBeGreaterThan(firstRow[0]!.x);
    // Structural trunk arrows: context -> model -> first tool, always downward.
    expect(container.arrows.map((arrow) => `${arrow.fromRole}->${arrow.toRole}`)).toEqual([
      "context->model",
      "model->tool",
    ]);
    for (const arrow of container.arrows) {
      expect(arrow.height).toBeGreaterThan(0);
      expect(arrow.width).toBeGreaterThan(0);
    }
    const context = container.cards.find((card) => card.role === "context")!;
    const model = container.cards.find((card) => card.role === "model")!;
    expect(model.y).toBeGreaterThan(context.y);
  });

  it("never draws a star root: the run operation is not a canvas card and contains edges never become stack connectors", () => {
    const trace = traceOf([
      timedOperation("op_run", "run", { start: 1, end: 12 }),
      timedOperation("op_model_1", "model", { ids: { step_id: "step_1" }, start: 2, end: 5 }),
      timedOperation("op_tool_1", "tool", { ids: { step_id: "step_1" }, start: 3, end: 4 }),
    ], [
      makeRelation("rel_run_model", "op_run", "op_model_1", {
        kind: "contains",
        evidence: [eventRef(2)],
      }),
      makeRelation("rel_run_tool", "op_run", "op_tool_1", {
        kind: "contains",
        evidence: [eventRef(3)],
      }),
      makeRelation("rel_caused", "op_model_1", "op_tool_1", {
        kind: "caused",
        evidence: [eventRef(3)],
      }),
    ]);
    const plan = planGraphLayout(projectGraph([trace], "run"));
    expect(plan.containers).toHaveLength(1);
    for (const container of plan.containers) {
      expect(container.cards.some((card) => card.operationId === "op_run")).toBe(false);
      expect(container.cards.some((card) => card.kind === "run")).toBe(false);
    }
    // Run -> child contains edges have no run container to attach to, so they cannot be drawn.
    expect(plan.edges).toHaveLength(0);
  });

  it("draws only evidenced cross-Round relations as container connectors", () => {
    const trace = traceOf([
      timedOperation("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      timedOperation("op_tool_1", "tool", { ids: { step_id: "step_1" }, start: 2, end: 3 }),
      timedOperation("op_model_2", "model", { ids: { step_id: "step_2" }, start: 5, end: 7 }),
      timedOperation("op_tool_2", "tool", { ids: { step_id: "step_2" }, start: 6, end: 7 }),
    ], [
      makeRelation("rel_cross_observed", "op_tool_1", "op_model_2", {
        kind: "caused",
        evidence: [eventRef(2), eventRef(5)],
      }),
      makeRelation("rel_cross_unevidenced", "op_tool_2", "op_model_1", { kind: "reviewed" }),
    ]);
    const rounds = buildRounds(trace);
    expect(rounds).toHaveLength(2);
    const plan = planGraphLayout(projectGraph([trace], "run"));
    expect(plan.edges).toHaveLength(1);
    const connector = plan.edges[0]!;
    expect(connector.relationIds).toEqual(["rel_cross_observed"]);
    expect(connector.fromContainerId).toBe(`container:${rounds[0]!.roundId}`);
    expect(connector.toContainerId).toBe(`container:${rounds[1]!.roundId}`);
    expect(connector.label).toContain("因果");
    expect(connector.basis).toBe("observed");
  });

  it("plans a 240-node fixture interactively", async () => {
    const api = createFixtureInspectorApi();
    const snapshot = await api.fetchSnapshot(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID, null);
    const trace = applySnapshot(createTrace(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID, 0), snapshot, 0);
    const model = projectGraph([trace], "run");
    expect(model.nodes).toHaveLength(240);
    const overrides = expandedOverrides(model.rounds.map((round) => round.roundId));
    const startedAt = performance.now();
    const plan = planGraphLayout(model, { overrides });
    const elapsedMs = performance.now() - startedAt;
    expect(plan.containers.length).toBeGreaterThan(100);
    expect(plan.width).toBeGreaterThan(0);
    expect(plan.height).toBeGreaterThan(0);
    const visibleOperations = model.nodes.filter((node) => node.kind !== "run").length;
    const plannedCards = plan.containers.reduce(
      (count, container) => count + container.cards.length,
      0,
    );
    expect(plannedCards).toBe(visibleOperations);
    expect(elapsedMs).toBeLessThan(2500);
  }, 30000);
});
