import { describe, expect, it } from "vitest";

import type {
  EvidenceRef,
  OperationKind,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import { applyEventsPage, createTrace, type TraceState } from "../stores/traceReducer";
import { iso, makeEvent, makeOperation, makeRelation, RUN_ID, SESSION_ID } from "../test/factories";
import { buildSequenceModel } from "./sequenceModel";
import { fitWidthZoom, layoutSequence } from "./sequenceLayout";

function eventId(sequence: number): string {
  return `ev_${String(sequence).padStart(3, "0")}`;
}

function ref(sequence: number): EvidenceRef {
  return { source: "journal_event", run_id: RUN_ID, event_id: eventId(sequence), sequence };
}

function op(
  operationId: string,
  kind: OperationKind,
  startSequence: number | null,
  endSequence: number | null,
  overrides: Partial<TraceOperation> = {},
): TraceOperation {
  if (startSequence === null) {
    return makeOperation(operationId, {
      kind,
      evidence: [],
      timing: {
        start_at: null,
        end_at: null,
        duration_ms: null,
        basis: "unknown",
        start_evidence: null,
        end_evidence: null,
      },
      ...overrides,
    });
  }
  return makeOperation(operationId, {
    kind,
    execution_state: "completed",
    evidence: endSequence !== null && endSequence !== startSequence
      ? [ref(startSequence), ref(endSequence)]
      : [ref(startSequence)],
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
  return applyEventsPage(
    createTrace(SESSION_ID, RUN_ID, 0),
    {
      events: Array.from({ length: through }, (_, index) => makeEvent(index + 1)),
      operation_upserts: [...operations],
      relation_upserts: [...relations],
      through_sequence: through,
    },
    1000,
  );
}

function sequenceTrace(): TraceState {
  return buildTrace(
    [
      op("op_run", "run", 1, 9),
      op("op_context", "context", 2, 2),
      op("op_model", "model", 4, 6),
      op("op_tool", "tool", 5, 7, { facts: { tool: "read_file" } }),
    ],
    [
      makeRelation("rel_request", "op_run", "op_model", {
        kind: "exchange",
        message_phase: "request_handoff",
        evidence: [ref(4)],
      }),
      makeRelation("rel_ctx", "op_model", "op_context", {
        kind: "context_input",
        evidence: [ref(2)],
      }),
    ],
  );
}

function barFor(layout: ReturnType<typeof layoutSequence>, operationId: string) {
  return layout.bars.find((bar) => bar.operationId === operationId)!;
}

describe("layoutSequence", () => {
  it("is deterministic for the same model and options", () => {
    const model = buildSequenceModel(sequenceTrace());
    const options = { zoom: 1, availableWidth: 1200 } as const;
    expect(layoutSequence(model, options)).toEqual(layoutSequence(model, options));
  });

  it("gives every message its own row and spans activations between evidence rows", () => {
    const model = buildSequenceModel(sequenceTrace());
    const layout = layoutSequence(model);

    const messageRows = layout.rows.filter((row) => row.kind === "message");
    expect(messageRows).toHaveLength(layout.messages.length);
    expect(messageRows.length).toBeGreaterThan(0);
    for (const row of messageRows) {
      expect(row.height).toBe(layout.metrics.messageRowHeight);
    }
    expect(messageRows[0]!.height).toBe(layout.metrics.messageRowHeight);

    const message = layout.messages[0]!;
    expect(message.rowId).toBe(messageRows[0]!.id);
    expect(message.lineY).toBeGreaterThan(message.y);
    expect(message.lineY).toBeLessThan(message.y + message.height);

    const modelBar = barFor(layout, "op_model");
    expect(modelBar.milestone).toBe(false);
    const startRow = layout.rows.find((row) => row.kind === "activation" && row.activationId !== null && row.y === modelBar.y - layout.metrics.rowHeight / 2);
    expect(startRow).toBeDefined();
    expect(modelBar.y).toBeLessThan(modelBar.y + modelBar.height);
    const endRow = layout.rows.find((row) => row.kind === "activation-end");
    expect(endRow).toBeDefined();
    expect(endRow!.y).toBeGreaterThan(modelBar.y);
  });

  it("aligns participant headers, lifelines and message endpoints on one centerX", () => {
    const model = buildSequenceModel(sequenceTrace());
    const layout = layoutSequence(model);

    const centers = layout.columns.map((column) => column.centerX);
    expect(new Set(centers).size).toBe(centers.length);
    for (const column of layout.columns) {
      expect(column.centerX).toBeCloseTo(column.x + column.width / 2, 5);
    }

    for (const message of layout.messages) {
      const from = layout.columns.find((column) => column.id === message.message.fromParticipant)!;
      const to = layout.columns.find((column) => column.id === message.message.toParticipant)!;
      expect(message.fromX).toBeCloseTo(from.centerX, 5);
      expect(message.toX).toBeCloseTo(to.centerX, 5);
    }

    for (const bar of layout.bars) {
      const column = layout.columns.find((item) => item.id === bar.participantId)!;
      expect(bar.x).toBeGreaterThanOrEqual(column.x - 0.01);
      expect(bar.x + bar.width).toBeLessThanOrEqual(column.x + column.width + 0.01);
    }
  });

  it("splits only provably overlapping same-participant activations into tracks", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 12),
      op("op_a", "tool", 2, 8, { facts: { tool: "read_file" } }),
      op("op_b", "tool", 4, 6, { facts: { tool: "read_file" } }),
      op("op_c", "tool", 9, 10, { facts: { tool: "read_file" } }),
    ]);
    const layout = layoutSequence(buildSequenceModel(trace));

    const barA = barFor(layout, "op_a");
    const barB = barFor(layout, "op_b");
    const barC = barFor(layout, "op_c");
    expect(new Set([barA.track, barB.track])).toEqual(new Set([0, 1]));
    expect(barA.trackCount).toBeGreaterThanOrEqual(2);
    expect(barB.trackCount).toBeGreaterThanOrEqual(2);
    expect(barA.x).not.toBeCloseTo(barB.x, 1);
    // op_c starts after op_a ends, so it reuses track 0 instead of inventing a track.
    expect(barC.track).toBe(0);

    const executor = layout.columns.find((column) => column.id === "executor")!;
    for (const bar of [barA, barB, barC]) {
      expect(bar.x).toBeGreaterThanOrEqual(executor.x - 0.01);
      expect(bar.x + bar.width).toBeLessThanOrEqual(executor.x + executor.width + 0.01);
    }
  });

  it("renders single-evidence activations as milestones instead of invented intervals", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 6),
      op("op_tool_milestone", "tool", 3, 3, { facts: { tool: "read_file" } }),
    ]);
    const layout = layoutSequence(buildSequenceModel(trace));

    const bar = barFor(layout, "op_tool_milestone");
    expect(bar.milestone).toBe(true);
    expect(bar.width).toBeCloseTo(bar.height, 5);
    expect(bar.width).toBeLessThan(layout.metrics.rowHeight);
    expect(
      layout.rows.some(
        (row) => row.kind === "activation-end" && row.activationId === bar.activation.id,
      ),
    ).toBe(false);
  });

  it("scales every coordinate uniformly with zoom", () => {
    const model = buildSequenceModel(sequenceTrace());
    const base = layoutSequence(model, { zoom: 1, availableWidth: 4000 });
    const zoomed = layoutSequence(model, { zoom: 2, availableWidth: 4000 });

    expect(zoomed.metrics.rowHeight).toBeCloseTo(base.metrics.rowHeight * 2, 5);
    expect(zoomed.metrics.messageRowHeight).toBeCloseTo(base.metrics.messageRowHeight * 2, 5);
    expect(zoomed.metrics.headerHeight).toBeCloseTo(base.metrics.headerHeight * 2, 5);
    expect(zoomed.columns[0]!.width).toBeCloseTo(base.columns[0]!.width * 2, 5);
    expect(zoomed.rows.map((row) => row.y)).toEqual(
      base.rows.map((row) => Number((row.y * 2).toFixed(4))),
    );
    expect(zoomed.messages[0]!.lineY).toBeCloseTo(base.messages[0]!.lineY * 2, 4);
    expect(barFor(zoomed, "op_model").height).toBeCloseTo(barFor(base, "op_model").height * 2, 4);
  });

  it("fits participant columns to the available width before applying zoom", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 8),
      op("op_context", "context", 2, 2),
      op("op_model", "model", 3, 5),
      op("op_tool", "tool", 4, 6),
    ]);
    const model = buildSequenceModel(trace);
    const zoom = fitWidthZoom(model, 600);
    expect(zoom).toBeGreaterThan(0.8);
    expect(zoom).toBeLessThanOrEqual(1);

    const layout = layoutSequence(model, { zoom, availableWidth: 600 });
    expect(layout.canvasWidth).toBeLessThanOrEqual(600.01);
    const lastColumn = layout.columns[layout.columns.length - 1]!;
    expect(lastColumn.x + lastColumn.width).toBeGreaterThan(560);
  });

  it("collapses historical Round frames to their header row and hides member rows", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model_1", "model", 2, 3, {
        ids: { step_id: "step_1", model_call_id: "mc_1" },
      }),
      op("op_tool_1", "tool", 4, 5, { ids: { step_id: "step_1" } }),
      op("op_model_2", "model", 6, 8, {
        ids: { step_id: "step_2", model_call_id: "mc_2" },
        execution_state: "started",
      }),
    ]);
    const model = buildSequenceModel(trace);
    expect(model.rounds).toHaveLength(2);
    const collapsedRound = model.rounds[0]!;

    const collapsed = layoutSequence(model, { collapsedRounds: new Set([collapsedRound.roundId]) });
    const collapsedPlan = collapsed.rounds.find(
      (round) => round.roundId === collapsedRound.roundId,
    )!;
    expect(collapsedPlan.collapsed).toBe(true);
    expect(collapsedPlan.frameBottom).toBeCloseTo(
      collapsedPlan.y + collapsed.metrics.roundHeaderHeight,
      5,
    );
    expect(collapsed.bars.some((bar) => bar.activation.roundId === collapsedRound.roundId)).toBe(
      false,
    );

    const expanded = layoutSequence(model, { collapsedRounds: new Set<string>() });
    const expandedPlan = expanded.rounds.find(
      (round) => round.roundId === collapsedRound.roundId,
    )!;
    expect(expandedPlan.collapsed).toBe(false);
    expect(expandedPlan.frameBottom).toBeGreaterThan(
      expandedPlan.y + expanded.metrics.roundHeaderHeight,
    );
    expect(expanded.bars.some((bar) => bar.activation.roundId === collapsedRound.roundId)).toBe(
      true,
    );
    expect(collapsedPlan.label).toMatch(/^R\d{2}$/);
  });

  it("hides a filtered participant column together with its bars and messages", () => {
    const trace = sequenceTrace();
    const model = buildSequenceModel(trace);
    const hidden = layoutSequence(model, { hiddenParticipants: new Set(["executor"]) });
    const visible = layoutSequence(model);

    expect(hidden.columns.map((column) => column.id)).not.toContain("executor");
    expect(visible.columns.map((column) => column.id)).toContain("executor");
    expect(hidden.bars.some((bar) => bar.participantId === "executor")).toBe(false);
    expect(hidden.canvasHeight).toBeLessThan(visible.canvasHeight);
  });

  it("lists untimed activations after durable rows and never gives them a sequence", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 4),
      op("op_untimed", "model", null, null),
    ]);
    const layout = layoutSequence(buildSequenceModel(trace));

    expect(layout.untimed).toHaveLength(1);
    expect(layout.untimed[0]!.label).toContain("op_untimed");
    const untimedRow = layout.rows.find((row) => row.id === layout.untimed[0]!.rowId)!;
    expect(untimedRow.kind).toBe("untimed");
    expect(untimedRow.sequence).toBeNull();
    expect(untimedRow.y + untimedRow.height).toBe(layout.contentBottom);
    expect(layout.untimed[0]!.y).toBeGreaterThanOrEqual(untimedRow.y);
  });

  it("renders evidence-backed wait frames inside the canvas", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 3, { ids: { step_id: "step_1", model_call_id: "mc_1" } }),
      op("op_approval", "approval_wait", 4, null, {
        execution_state: "waiting",
        ids: { step_id: "step_1", invocation_id: "inv_approval" },
      }),
    ]);
    const model = buildSequenceModel(trace);
    expect(
      model.fragments.some(
        (fragment) => fragment.kind === "approval" || fragment.kind === "wait",
      ),
    ).toBe(true);

    const layout = layoutSequence(model);
    expect(layout.fragments.length).toBeGreaterThan(0);
    const wait = layout.fragments.find(
      (fragment) => fragment.fragment.kind === "approval" || fragment.fragment.kind === "wait",
    )!;
    expect(wait).toBeDefined();
    expect(wait.width).toBeLessThanOrEqual(layout.canvasWidth);
    expect(wait.x).toBeGreaterThanOrEqual(0);
    expect(wait.y).toBeGreaterThanOrEqual(layout.contentTop);
    expect(wait.height).toBeGreaterThan(0);
  });
});
