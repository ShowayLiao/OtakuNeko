import { describe, expect, it } from "vitest";
import type { RunSummary, TraceOperation } from "../api/contract";
import { formatUtc } from "../lib/format";
import { applySnapshot, createTrace } from "../stores/traceReducer";
import type { TraceState } from "../stores/traceReducer";
import {
  BASE_MS,
  RUN_ID,
  SESSION_ID,
  iso,
  makeEvent,
  makeHealth,
  makeOperation,
  makeRun,
  makeSnapshot,
} from "../test/factories";
import {
  buildTicks,
  buildWaterfall,
  fitRange,
  formatAxisOffset,
  rowPositionInRange,
  slowCallRange,
  sortWaterfallRows,
  zoomTimeRange,
} from "./traceModel";

const WALL_MS = 80_000;
const TOOL_START_MS = 10_000;
const TOOL_END_MS = 56_100;
const TOOL_DURATION_MS = 46_100;

interface SnapshotFixture {
  run: RunSummary;
  events: ReturnType<typeof makeEvent>[];
  operations: TraceOperation[];
  health: ReturnType<typeof makeHealth>;
  through?: number;
}

function buildTrace(fixture: SnapshotFixture): TraceState {
  const through = fixture.through ?? 3;
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: through,
      run: fixture.run,
      events: fixture.events,
      operations: fixture.operations,
      relations: [],
      health: fixture.health,
    }),
    BASE_MS + through * 1000,
  );
}

function closedTiming(
  startMs: number,
  endMs: number,
  durationMs: number | null,
  basis: TraceOperation["timing"]["basis"] = "measured_boundary",
): TraceOperation["timing"] {
  return {
    start_at: iso(startMs),
    end_at: iso(endMs),
    duration_ms: durationMs,
    basis,
    start_evidence: null,
    end_evidence: null,
  };
}

/**
 * The backend emits a nested safe-usage object under `facts.usage`, while the
 * published TS contract types `facts` as scalar values only (reported to the
 * Lead as a contract gap). Narrow at the fixture edge so the model can be
 * tested against the real backend shape.
 */
function modelFacts(usage: {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
}): TraceOperation["facts"] {
  return { usage } as unknown as TraceOperation["facts"];
}

function terminalRun(overrides: Partial<RunSummary> = {}): RunSummary {
  return makeRun({
    execution_state: "completed",
    started_at: iso(0),
    ended_at: iso(WALL_MS),
    ...overrides,
  });
}

function terminalTrace(): TraceState {
  return buildTrace({
    run: terminalRun(),
    events: [makeEvent(1), makeEvent(2), makeEvent(3)],
    operations: [
      makeOperation("op_run", {
        kind: "run",
        execution_state: "completed",
        timing: closedTiming(0, WALL_MS, WALL_MS, "committed_lifecycle"),
      }),
      makeOperation("op_tool", {
        kind: "tool",
        execution_state: "completed",
        timing: closedTiming(TOOL_START_MS, TOOL_END_MS, TOOL_DURATION_MS),
        facts: { latency_ms: 45_800 },
      }),
      makeOperation("op_model", {
        kind: "model",
        execution_state: "completed",
        timing: closedTiming(1_000, 9_000, 8_000),
      }),
    ],
    health: makeHealth({ through_sequence: 3, checked_at: iso(WALL_MS) }),
  });
}

describe("trace model: evidenced time domain (V2-1)", () => {
  it("keeps a terminal run's axis identical when read at 80s and one hour later", () => {
    const trace = terminalTrace();
    const atEnd = buildWaterfall(trace, BASE_MS + WALL_MS);
    const anHourLater = buildWaterfall(trace, BASE_MS + 3_600_000);

    // Domain is exactly the evidenced run interval — no wall-clock stretching.
    expect(atEnd.rangeSource).toBe("run");
    expect(atEnd.rangeIncomplete).toBe(false);
    expect(atEnd.domainStartMs).toBe(BASE_MS);
    expect(atEnd.domainEndMs).toBe(BASE_MS + WALL_MS);
    expect(anHourLater.domainStartMs).toBe(atEnd.domainStartMs);
    expect(anHourLater.domainEndMs).toBe(atEnd.domainEndMs);
    expect(anHourLater.spanMs).toBe(atEnd.spanMs);
    expect(anHourLater.ticks).toEqual(atEnd.ticks);
    expect(
      anHourLater.rows.map((row) => [row.operationId, row.leftPercent, row.widthPercent]),
    ).toEqual(atEnd.rows.map((row) => [row.operationId, row.leftPercent, row.widthPercent]));
  });

  it("places a 46.1s tool at 57.625% on a no-padding logical axis", () => {
    const model = buildWaterfall(terminalTrace(), BASE_MS + WALL_MS);
    const tool = model.rows.find((row) => row.operationId === "op_tool");
    expect(tool).toBeDefined();
    if (tool === undefined) return;

    // The old implementation padded the domain by 2% and stretched to "now",
    // which moved this bar; the evidenced axis must not.
    expect(model.domainStartMs).toBe(BASE_MS);
    expect(model.domainEndMs).toBe(BASE_MS + WALL_MS);
    expect(tool.interval).toBe("closed");
    expect(tool.leftPercent).toBeCloseTo(12.5, 6);
    expect(tool.widthPercent).toBeCloseTo(57.625, 6);
    expect(tool.durationMs).toBe(TOOL_DURATION_MS);
    expect(tool.startLabel).toBe(formatUtc(iso(TOOL_START_MS)));
    expect(tool.endLabel).toBe(formatUtc(iso(TOOL_END_MS)));
    // Journal interval and the measured executor latency stay separate facts.
    expect(tool.journalSpanMs).toBe(TOOL_DURATION_MS);
    expect(tool.executorLatencyMs).toBe(45_800);
  });

  it("gives an untimed operation no axis coordinate and no duration", () => {
    const trace = buildTrace({
      run: terminalRun(),
      events: [makeEvent(1)],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "completed",
          timing: closedTiming(0, WALL_MS, WALL_MS),
        }),
        makeOperation("op_context", {
          kind: "context",
          execution_state: "completed",
          timing: {
            start_at: null,
            end_at: null,
            duration_ms: null,
            basis: "unknown",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 1, checked_at: iso(WALL_MS) }),
    });
    const model = buildWaterfall(trace, BASE_MS + WALL_MS);
    const untimed = model.rows.find((row) => row.operationId === "op_context");
    expect(untimed).toBeDefined();
    if (untimed === undefined) return;

    expect(untimed.interval).toBe("untimed");
    expect(untimed.untimed).toBe(true);
    expect(untimed.renderStartMs).toBeNull();
    expect(untimed.renderEndMs).toBeNull();
    expect(untimed.leftPercent).toBeNull();
    expect(untimed.widthPercent).toBeNull();
    expect(untimed.durationMs).toBeNull();
    expect(model.stats.untimedCount).toBe(1);
    expect(model.textRows.some((row) => row.includes("interval=untimed"))).toBe(true);
  });

  it("flags reversed endpoints as a locatable clock-skew anomaly without corrupting the domain", () => {
    const trace = buildTrace({
      run: terminalRun(),
      events: [makeEvent(1)],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "completed",
          timing: closedTiming(0, WALL_MS, WALL_MS),
        }),
        makeOperation("op_skew", {
          kind: "tool",
          execution_state: "completed",
          timing: closedTiming(60_000, 1_000, null),
        }),
      ],
      health: makeHealth({ through_sequence: 1, checked_at: iso(WALL_MS) }),
    });
    const model = buildWaterfall(trace, BASE_MS + WALL_MS);
    const row = model.rows.find((candidate) => candidate.operationId === "op_skew");
    expect(row).toBeDefined();
    if (row === undefined) return;

    expect(model.domainStartMs).toBe(BASE_MS);
    expect(model.domainEndMs).toBe(BASE_MS + WALL_MS);
    expect(row.clockSkew).toBe(true);
    expect(row.interval).toBe("incomplete");
    expect(row.leftPercent).not.toBeNull();
    expect(model.anomalies).toHaveLength(1);
    const anomaly = model.anomalies[0];
    expect(anomaly.operationId).toBe("op_skew");
    expect(anomaly.selection).toEqual({ kind: "operation", id: "op_skew" });
    expect(anomaly.skewMs).toBe(59_000);
    expect(anomaly.text).toContain("clock skew");
  });

  it("does not extend a terminal operation's missing end to observation time", () => {
    const trace = buildTrace({
      run: terminalRun({ ended_at: iso(40_000) }),
      events: [makeEvent(1)],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "completed",
          timing: closedTiming(0, 40_000, 40_000),
        }),
        makeOperation("op_hook", {
          kind: "hook",
          execution_state: "completed",
          timing: {
            start_at: iso(10_000),
            end_at: null,
            duration_ms: null,
            basis: "committed_lifecycle",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 1, checked_at: iso(40_000) }),
    });
    const model = buildWaterfall(trace, BASE_MS + 3_600_000);
    const row = model.rows.find((candidate) => candidate.operationId === "op_hook");
    expect(row).toBeDefined();
    if (row === undefined) return;

    expect(row.interval).toBe("incomplete");
    expect(row.renderStartMs).toBe(BASE_MS + 10_000);
    expect(row.renderEndMs).toBe(BASE_MS + 10_000);
    expect(row.renderEndMs).not.toBe(model.domainEndMs);
    expect(row.durationMs).toBeNull();
    expect(row.flags.join(" ")).toContain("missing end");
  });

  it("clamps live open intervals at the server-confirmed watermark and keeps it on disconnect", () => {
    const live = buildTrace({
      run: makeRun({
        execution_state: "running",
        started_at: iso(0),
        ended_at: null,
      }),
      events: [makeEvent(1), makeEvent(2), makeEvent(3)],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "started",
          timing: {
            start_at: iso(0),
            end_at: null,
            duration_ms: null,
            basis: "committed_lifecycle",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 3, checked_at: iso(3_000) }),
    });
    const open = buildWaterfall(live, BASE_MS + 5_000);
    const openRow = open.rows.find((row) => row.operationId === "op_run");
    expect(openRow?.open).toBe(true);
    expect(openRow?.frozen).toBe(false);
    expect(openRow?.renderEndMs).toBe(BASE_MS + 3_000);
    expect(open.watermarkMs).toBe(BASE_MS + 3_000);

    // Disconnect: the client's own clock must never advance the open end.
    const stale: TraceState = {
      ...live,
      phase: "stale",
      frozenAtMs: BASE_MS + 90_000,
      lastUpdatedAtMs: BASE_MS + 90_000,
    };
    const frozen = buildWaterfall(stale, BASE_MS + 90_000);
    const frozenRow = frozen.rows.find((row) => row.operationId === "op_run");
    expect(frozen.frozen).toBe(true);
    expect(frozenRow?.frozen).toBe(true);
    expect(frozenRow?.renderEndMs).toBe(BASE_MS + 3_000);
    expect(frozen.watermarkMs).toBe(BASE_MS + 3_000);
  });

  it("gives a single real point a minimum visual width while keeping the true duration", () => {
    const trace = buildTrace({
      run: terminalRun(),
      events: [makeEvent(1)],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "completed",
          timing: closedTiming(0, WALL_MS, WALL_MS),
        }),
        makeOperation("op_point", {
          kind: "hook",
          execution_state: "completed",
          timing: closedTiming(20_000, 20_000, 0),
        }),
        makeOperation("op_milestone", {
          kind: "tool",
          execution_state: "completed",
          timing: {
            start_at: null,
            end_at: iso(40_000),
            duration_ms: null,
            basis: "step_lifecycle",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 1, checked_at: iso(WALL_MS) }),
    });
    const model = buildWaterfall(trace, BASE_MS + WALL_MS);
    const point = model.rows.find((row) => row.operationId === "op_point");
    const milestone = model.rows.find((row) => row.operationId === "op_milestone");
    expect(point).toBeDefined();
    expect(milestone).toBeDefined();
    if (point === undefined || milestone === undefined) return;

    expect(point.widthPercent).toBe(0);
    expect(point.visualWidthPercent).toBeGreaterThan(0);
    expect(point.durationMs).toBe(0);
    expect(point.durationLabel).toBe("0 ms");

    expect(milestone.interval).toBe("milestone");
    expect(milestone.milestone).toBe(true);
    expect(milestone.missingStart).toBe(true);
    expect(milestone.leftPercent).toBeCloseTo(50, 6);
    expect(milestone.durationMs).toBeNull();
  });

  it("falls back to the visible-fact range and marks it incomplete when run bounds are missing", () => {
    const trace = buildTrace({
      run: makeRun({ started_at: null, ended_at: null, execution_state: "running" }),
      events: [makeEvent(1), makeEvent(2)],
      operations: [
        makeOperation("op_model", {
          kind: "model",
          execution_state: "started",
          timing: {
            start_at: iso(2_000),
            end_at: null,
            duration_ms: null,
            basis: "committed_lifecycle",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 2, checked_at: iso(2_000) }),
    });
    const model = buildWaterfall(trace, BASE_MS + 5_000);
    expect(model.rangeSource).toBe("visible-facts");
    expect(model.rangeIncomplete).toBe(true);
    // Visible facts include event times, the open operation start and the watermark.
    expect(model.domainStartMs).toBe(BASE_MS + 1_000);
    expect(model.domainEndMs).toBe(BASE_MS + 2_000);
    expect(model.watermarkMs).toBe(BASE_MS + 2_000);
  });
});

describe("trace model: statistics (V2-7)", () => {
  function statsTrace(): TraceState {
    return buildTrace({
      run: terminalRun({
        usage: { input_tokens: 1_000, output_tokens: 500, total_tokens: 1_500 },
      }),
      events: [makeEvent(1), makeEvent(2), makeEvent(3), makeEvent(4)],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "completed",
          timing: closedTiming(0, WALL_MS, WALL_MS),
        }),
        makeOperation("op_model_a", {
          kind: "model",
          execution_state: "completed",
          timing: closedTiming(1_000, 9_000, 8_000),
          facts: modelFacts({ input_tokens: 40, output_tokens: 10, total_tokens: 50 }),
        }),
        makeOperation("op_model_b", {
          kind: "model",
          execution_state: "completed",
          timing: closedTiming(9_000, 12_000, 3_000),
          facts: modelFacts({ input_tokens: 20, output_tokens: 5, total_tokens: 25 }),
        }),
        makeOperation("op_tool", {
          kind: "tool",
          execution_state: "failed",
          timing: closedTiming(12_000, 58_100, 46_100),
          facts: { latency_ms: 45_800 },
        }),
        // Duplicate projection of the same failed operation must not double count.
        makeOperation("op_tool", {
          kind: "tool",
          execution_state: "failed",
          timing: closedTiming(12_000, 58_100, 46_100),
        }),
        makeOperation("op_approval", {
          kind: "approval_wait",
          execution_state: "resolved",
          timing: closedTiming(58_100, 60_100, 2_000),
        }),
        makeOperation("op_context", {
          kind: "context",
          execution_state: "completed",
          timing: {
            start_at: null,
            end_at: null,
            duration_ms: null,
            basis: "unknown",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 4, checked_at: iso(WALL_MS) }),
      through: 4,
    });
  }

  it("aggregates wall/model/tool/approval durations separately and excludes the run root from longest", () => {
    const model = buildWaterfall(statsTrace(), BASE_MS + WALL_MS);
    const stats = model.stats;

    expect(stats.wallTimeMs).toBe(WALL_MS);
    expect(stats.wallTimePartial).toBe(false);
    expect(stats.modelDurationMs).toBe(11_000);
    expect(stats.modelDurationPartial).toBe(false);
    expect(stats.toolDurationMs).toBe(46_100);
    expect(stats.approvalWaitMs).toBe(2_000);
    expect(stats.longest?.operationId).toBe("op_tool");
    expect(stats.longest?.durationMs).toBe(46_100);
    // A duplicated projection of the same operation is still one failed operation.
    expect(stats.failedCount).toBe(1);
    expect(stats.untimedCount).toBe(1);
    expect(stats.rowCount).toBe(6);
    // The untimed row cannot win longest, so the stat is partial.
    expect(stats.longestPartial).toBe(true);
    expect(stats.partialFields).toContain("longest");
  });

  it("never double counts the run token total and per-model usage", () => {
    const model = buildWaterfall(statsTrace(), BASE_MS + WALL_MS);
    expect(model.stats.tokens.source).toBe("run");
    expect(model.stats.tokens.totalTokens).toBe(1_500);
    expect(model.stats.tokens.partial).toBe(false);
  });

  it("sums per-operation usage only when the run has no token total", () => {
    const trace = buildTrace({
      run: terminalRun(),
      events: [makeEvent(1)],
      operations: [
        makeOperation("op_model_a", {
          kind: "model",
          execution_state: "completed",
          timing: closedTiming(0, 1_000, 1_000),
          facts: modelFacts({ input_tokens: 40, output_tokens: 10, total_tokens: 50 }),
        }),
        makeOperation("op_model_b", {
          kind: "model",
          execution_state: "completed",
          timing: closedTiming(1_000, 2_000, 1_000),
          facts: modelFacts({ input_tokens: 20, output_tokens: 5 }),
        }),
      ],
      health: makeHealth({ through_sequence: 1, checked_at: iso(WALL_MS) }),
    });
    const model = buildWaterfall(trace, BASE_MS + WALL_MS);
    expect(model.stats.tokens.source).toBe("operations");
    expect(model.stats.tokens.totalTokens).toBe(75);
    expect(model.stats.tokens.partial).toBe(false);
  });

  it("marks partial stats when coverage is incomplete", () => {
    const live = buildTrace({
      run: makeRun({ execution_state: "running", started_at: iso(0), ended_at: null }),
      events: [makeEvent(1), makeEvent(2), makeEvent(3), makeEvent(4)],
      operations: [
        makeOperation("op_model_open", {
          kind: "model",
          execution_state: "started",
          timing: {
            start_at: iso(0),
            end_at: null,
            duration_ms: null,
            basis: "committed_lifecycle",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 4, checked_at: iso(4_000) }),
      through: 4,
    });
    const model = buildWaterfall(live, BASE_MS + 5_000);
    expect(model.stats.wallTimePartial).toBe(true);
    expect(model.stats.wallTimeMs).toBe(4_000);
    expect(model.stats.modelDurationPartial).toBe(true);
    expect(model.stats.modelDurationMs).toBe(0);
    expect(model.stats.partial).toBe(true);
    expect(model.stats.partialFields).toContain("wallTime");
    expect(model.stats.partialFields).toContain("modelDuration");
  });
});

describe("trace model: range, sort and zoom helpers (V2-7)", () => {
  it("sorts by execution order or duration with untimed rows last", () => {
    const trace = buildTrace({
      run: terminalRun(),
      events: [makeEvent(1)],
      operations: [
        makeOperation("op_model", {
          kind: "model",
          execution_state: "completed",
          timing: closedTiming(1_000, 4_000, 3_000),
        }),
        makeOperation("op_tool", {
          kind: "tool",
          execution_state: "completed",
          timing: closedTiming(4_000, WALL_MS, 76_000),
        }),
        makeOperation("op_context", {
          kind: "context",
          execution_state: "completed",
          timing: {
            start_at: null,
            end_at: null,
            duration_ms: null,
            basis: "unknown",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      health: makeHealth({ through_sequence: 1, checked_at: iso(WALL_MS) }),
    });
    const model = buildWaterfall(trace, BASE_MS + WALL_MS);
    const execution = sortWaterfallRows(model.rows, "execution").map((row) => row.operationId);
    expect(execution).toEqual(["op_model", "op_tool", "op_context"]);
    const duration = sortWaterfallRows(model.rows, "duration").map((row) => row.operationId);
    expect(duration).toEqual(["op_tool", "op_model", "op_context"]);
  });

  it("clips and zooms ranges without leaving the evidenced domain", () => {
    const range = fitRange(BASE_MS + 10_000, BASE_MS + 50_000, BASE_MS, BASE_MS + WALL_MS, 800);
    expect(range).toEqual({ startMs: BASE_MS + 10_000, endMs: BASE_MS + 50_000 });

    const outside = fitRange(BASE_MS - 5_000, BASE_MS + 10_000, BASE_MS, BASE_MS + WALL_MS, 800);
    expect(outside.startMs).toBe(BASE_MS);
    expect(outside.endMs - outside.startMs).toBe(15_000);

    const tiny = fitRange(BASE_MS, BASE_MS + 1, BASE_MS, BASE_MS + WALL_MS, 800);
    expect(tiny.endMs - tiny.startMs).toBe(800);

    const zoomed = zoomTimeRange(
      { startMs: BASE_MS, endMs: BASE_MS + WALL_MS },
      0.5,
      0.5,
      BASE_MS,
      BASE_MS + WALL_MS,
      800,
    );
    expect(zoomed.startMs).toBe(BASE_MS + 20_000);
    expect(zoomed.endMs).toBe(BASE_MS + 60_000);
  });

  it("positions rows inside a zoomed range and drops rows outside it", () => {
    const model = buildWaterfall(terminalTrace(), BASE_MS + WALL_MS);
    const tool = model.rows.find((row) => row.operationId === "op_tool");
    expect(tool).toBeDefined();
    if (tool === undefined) return;

    const full = rowPositionInRange(tool, model.domainStartMs, model.domainStartMs + model.spanMs);
    expect(full?.leftPercent).toBeCloseTo(12.5, 6);
    expect(full?.widthPercent).toBeCloseTo(57.625, 6);

    const zoomed = rowPositionInRange(tool, BASE_MS + TOOL_START_MS, BASE_MS + TOOL_END_MS);
    expect(zoomed?.leftPercent).toBeCloseTo(0, 6);
    expect(zoomed?.widthPercent).toBeCloseTo(100, 6);

    const outside = rowPositionInRange(tool, BASE_MS + 60_000, BASE_MS + 80_000);
    expect(outside).toBeNull();
  });

  it("builds a slow-calls range that covers slow operations plus padding", () => {
    const model = buildWaterfall(terminalTrace(), BASE_MS + WALL_MS);
    const range = slowCallRange(model.rows, model.domainStartMs, model.domainStartMs + model.spanMs);
    expect(range).not.toBeNull();
    if (range === null) return;
    expect(range.startMs).toBeLessThanOrEqual(BASE_MS + TOOL_START_MS);
    expect(range.endMs).toBeGreaterThanOrEqual(BASE_MS + TOOL_END_MS);
    expect(range.startMs).toBeGreaterThanOrEqual(model.domainStartMs);
    expect(range.endMs).toBeLessThanOrEqual(model.domainStartMs + model.spanMs);
  });

  it("labels axis ticks relative to the run start", () => {
    const ticks = buildTicks(BASE_MS, BASE_MS + WALL_MS, BASE_MS, 4);
    expect(ticks).toHaveLength(5);
    expect(ticks[0]?.label).toBe("+0.00 s");
    expect(ticks[1]?.label).toBe("+20.00 s");
    expect(ticks[4]?.label).toBe("+80.00 s");
    expect(formatAxisOffset(-2_500)).toBe("-2.50 s");
  });
});
