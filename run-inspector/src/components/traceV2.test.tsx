import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
import type { Selection } from "../types";
import { TraceWaterfall, resetTraceViewState } from "./TraceWaterfall";

const WALL_MS = 80_000;
const TOOL_START_MS = 10_000;
const TOOL_END_MS = 56_100;
const TOOL_DURATION_MS = 46_100;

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

function untimedTiming(): TraceOperation["timing"] {
  return {
    start_at: null,
    end_at: null,
    duration_ms: null,
    basis: "unknown",
    start_evidence: null,
    end_evidence: null,
  };
}

function buildTrace(options: {
  operations: TraceOperation[];
  run?: RunSummary;
  through?: number;
}): TraceState {
  const through = options.through ?? 4;
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: through,
      run:
        options.run ??
        makeRun({
          execution_state: "completed",
          started_at: iso(0),
          ended_at: iso(WALL_MS),
          usage: { input_tokens: 1_000, output_tokens: 500, total_tokens: 1_500 },
        }),
      events: Array.from({ length: through }, (_, index) => makeEvent(index + 1)),
      operations: options.operations,
      relations: [],
      health: makeHealth({ through_sequence: through, checked_at: iso(WALL_MS) }),
    }),
    BASE_MS + through * 1000,
  );
}

function runOperation(): TraceOperation {
  return makeOperation("op_run", {
    kind: "run",
    execution_state: "completed",
    timing: closedTiming(0, WALL_MS, WALL_MS, "committed_lifecycle"),
  });
}

function statsTrace(): TraceState {
  return buildTrace({
    operations: [
      runOperation(),
      makeOperation("op_model", {
        kind: "model",
        execution_state: "completed",
        timing: closedTiming(1_000, 9_000, 8_000),
      }),
      makeOperation("op_tool", {
        kind: "tool",
        execution_state: "failed",
        timing: closedTiming(TOOL_START_MS, TOOL_END_MS, TOOL_DURATION_MS),
        facts: { latency_ms: 45_800 },
      }),
      makeOperation("op_approval", {
        kind: "approval_wait",
        execution_state: "resolved",
        timing: closedTiming(TOOL_END_MS, 58_100, 2_000),
      }),
      makeOperation("op_context", {
        kind: "context",
        execution_state: "completed",
        timing: untimedTiming(),
      }),
    ],
  });
}

function liveTrace(): TraceState {
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: 4,
      run: makeRun({ execution_state: "running", started_at: iso(0), ended_at: null }),
      events: [makeEvent(1), makeEvent(2), makeEvent(3), makeEvent(4)],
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
        makeOperation("op_model", {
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
      relations: [],
      health: makeHealth({ through_sequence: 4, checked_at: iso(4_000) }),
    }),
    BASE_MS + 4_000,
  );
}

function selectable(): ReturnType<typeof vi.fn<(selection: Selection) => void>> {
  return vi.fn((_selection: Selection) => undefined);
}

function readRange(): { startMs: number; endMs: number } {
  const text = screen.getByTestId("trace-active-range").textContent ?? "";
  const values = [...text.matchAll(/([+-]\d+\.\d+) s/g)].map((match) => Number(match[1]));
  expect(values).toHaveLength(2);
  return { startMs: Math.round(values[0] * 1000), endMs: Math.round(values[1] * 1000) };
}

function plotElement(): HTMLElement {
  const container = document.querySelector(".trace-plot");
  if (container === null) throw new Error("missing trace plot");
  return container as HTMLElement;
}

beforeEach(() => {
  resetTraceViewState();
});

afterEach(() => {
  cleanup();
  resetTraceViewState();
});

describe("Trace waterfall: evidenced axis and proportional bars (V2-1)", () => {
  it("renders run-relative timing with separate journal and executor labels", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);

    expect(screen.getByText("Evidence waterfall")).toBeDefined();
    // Four timed rows + one untimed row that must not get an axis coordinate.
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(screen.queryByTestId("trace-bar-op_context")).toBeNull();

    const bar = screen.getByTestId("trace-bar-op_tool");
    expect(bar.style.left).toBe("12.5%");
    expect(Number.parseFloat(bar.style.width)).toBeCloseTo(57.625, 3);

    const latency = screen.getByTestId("trace-latency-op_tool");
    expect(latency.textContent).toContain("journal 46.1 s");
    expect(latency.textContent).toContain("executor 45.8 s");
    expect(screen.getByTestId("trace-domain").textContent).toContain("axis from run");
    expect(screen.getByTestId("waterfall-stats").textContent).toContain("5 rows");
  });

  it("shows absolute UTC times in the text table", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);
    fireEvent.click(screen.getByRole("button", { name: "Table" }));

    const table = screen.getByTestId("waterfall-table");
    expect(within(table).getAllByRole("row")).toHaveLength(6);
    expect(table.textContent).toContain("op_tool");
    expect(table.textContent).toContain(formatUtc(iso(TOOL_START_MS)));
    expect(table.textContent).toContain(formatUtc(iso(TOOL_END_MS)));
  });

  it("keeps untimed operations out of the axis but selectable", () => {
    const onSelect = selectable();
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={onSelect} />);

    const untimed = screen.getByTestId("waterfall-untimed");
    expect(untimed.textContent).toContain("op_context");
    fireEvent.click(within(untimed).getByRole("button", { name: "op_context" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_context" });
  });
});

describe("Trace waterfall: range interactions (V2-7)", () => {
  it("zooms around the pointer with the wheel", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);
    expect(readRange()).toEqual({ startMs: 0, endMs: WALL_MS });

    fireEvent.wheel(plotElement(), { clientX: 500, deltaY: -100 });
    expect(readRange()).toEqual({ startMs: 8_000, endMs: 72_000 });

    fireEvent.wheel(plotElement(), { clientX: 500, deltaY: 100 });
    expect(readRange().endMs - readRange().startMs).toBeGreaterThan(64_000);
  });

  it("pans horizontally on the plot", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);
    // Pan needs a zoomed-in window; a full-domain view has nowhere to pan.
    fireEvent.wheel(plotElement(), { clientX: 500, deltaY: -100 });
    expect(readRange()).toEqual({ startMs: 8_000, endMs: 72_000 });

    const plot = plotElement();
    fireEvent.mouseDown(plot, { clientX: 500 });
    fireEvent.mouseMove(window, { clientX: 600 });
    fireEvent.mouseUp(window);
    expect(readRange()).toEqual({ startMs: 1_600, endMs: 65_600 });
  });

  it("brushes a range on the overview", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);
    const overview = screen.getByTestId("trace-overview");
    fireEvent.mouseDown(overview, { clientX: 0 });
    fireEvent.mouseMove(window, { clientX: 500 });
    fireEvent.mouseUp(window);
    expect(readRange()).toEqual({ startMs: 0, endMs: 40_000 });
  });

  it("focuses a span on double-click", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);
    fireEvent.doubleClick(screen.getByTestId("trace-bar-op_tool"));
    const range = readRange();
    expect(Math.abs(range.startMs - 7_695)).toBeLessThan(20);
    expect(Math.abs(range.endMs - 58_405)).toBeLessThan(20);
  });

  it("offers full, slow calls and last-ten-seconds presets", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);

    fireEvent.click(screen.getByRole("button", { name: "Slow calls" }));
    const slow = readRange();
    expect(slow.startMs).toBeLessThanOrEqual(TOOL_START_MS);
    expect(slow.endMs).toBeGreaterThanOrEqual(TOOL_END_MS);

    fireEvent.click(screen.getByRole("button", { name: "Last 10 s" }));
    expect(readRange()).toEqual({ startMs: 70_000, endMs: WALL_MS });

    fireEvent.click(screen.getByRole("button", { name: "Full" }));
    expect(readRange()).toEqual({ startMs: 0, endMs: WALL_MS });
  });

  it("filters by kind and search and sorts by duration", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);

    fireEvent.change(screen.getByLabelText("Operation kind filter"), {
      target: { value: "tool" },
    });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByTestId("trace-row-op_tool")).toBeDefined();

    fireEvent.change(screen.getByLabelText("Operation kind filter"), {
      target: { value: "all" },
    });
    fireEvent.change(screen.getByLabelText("Search operations"), {
      target: { value: "approval" },
    });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);

    fireEvent.change(screen.getByLabelText("Search operations"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Sort operations"), {
      target: { value: "duration" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Table" }));
    const rows = within(screen.getByTestId("waterfall-table")).getAllByRole("row");
    expect(rows[1]?.textContent).toContain("op_run");
    expect(rows[2]?.textContent).toContain("op_tool");
  });

  it("navigates to the slowest operation and focuses its range", () => {
    const onSelect = selectable();
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={onSelect} />);

    fireEvent.click(screen.getByRole("button", { name: "Slowest operation" }));
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "operation", id: "op_tool" });
    expect(readRange().endMs).toBeLessThanOrEqual(WALL_MS);
    expect(readRange().endMs - readRange().startMs).toBeLessThan(WALL_MS);

    fireEvent.click(screen.getByRole("button", { name: "Slowest operation" }));
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "operation", id: "op_model" });
  });

  it("selects a bar with the pointer and with the keyboard", () => {
    const onSelect = selectable();
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={onSelect} />);
    const bar = screen.getByTestId("trace-bar-op_tool");

    fireEvent.click(bar);
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "operation", id: "op_tool" });

    const rowBar = screen.getByTestId("trace-bar-op_approval");
    fireEvent.keyDown(rowBar, { key: "Enter" });
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "operation", id: "op_approval" });
  });
});

describe("Trace waterfall: stats, anomalies and per-run state (V2-7)", () => {
  it("shows the full statistic set and flags partial aggregates", () => {
    render(<TraceWaterfall trace={statsTrace()} selection={null} onSelect={selectable()} />);
    const stats = screen.getByTestId("trace-stats").textContent ?? "";

    expect(stats).toContain("Wall 1m 20s");
    expect(stats).toContain("Model 8.00 s");
    expect(stats).toContain("Tool 46.1 s");
    expect(stats).toContain("Approval 2.00 s");
    expect(stats).toContain("Longest op_tool 46.1 s");
    expect(stats).toContain("Tokens 1500");
    expect(stats).toContain("Failed 1");
    expect(stats).toContain("Untimed 1");
    expect(stats).toContain("(partial)");
  });

  it("marks wall and model stats partial on a live run", () => {
    render(<TraceWaterfall trace={liveTrace()} selection={null} onSelect={selectable()} />);
    const stats = screen.getByTestId("trace-stats").textContent ?? "";
    expect(stats).toContain("Wall 4.00 s (partial)");
    expect(stats).toContain("Model 0 ms (partial)");
    expect(screen.getByTestId("waterfall-stats").textContent).toContain(
      "open intervals tracked live",
    );
  });

  it("keeps a reversed endpoint as a selectable clock-skew anomaly", () => {
    const onSelect = selectable();
    const trace = buildTrace({
      through: 1,
      operations: [
        runOperation(),
        makeOperation("op_skew", {
          kind: "tool",
          execution_state: "completed",
          timing: closedTiming(60_000, 1_000, null),
        }),
      ],
    });
    render(<TraceWaterfall trace={trace} selection={null} onSelect={onSelect} />);

    const anomalies = screen.getByTestId("trace-anomalies");
    expect(anomalies.textContent).toContain("op_skew");
    expect(anomalies.textContent).toContain("59.0 s");
    expect(screen.getByTestId("trace-domain").textContent).toContain("axis from run");

    fireEvent.click(within(anomalies).getByRole("button", { name: "op_skew" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_skew" });
  });

  it("saves range and search state per run", () => {
    const traceA = statsTrace();
    const traceB: TraceState = { ...traceA, runId: "run_other" };
    const onSelect = selectable();

    const { rerender } = render(
      <TraceWaterfall trace={traceA} selection={null} onSelect={onSelect} />,
    );
    fireEvent.change(screen.getByLabelText("Search operations"), { target: { value: "tool" } });
    fireEvent.click(screen.getByRole("button", { name: "Last 10 s" }));
    expect(readRange()).toEqual({ startMs: 70_000, endMs: WALL_MS });

    rerender(<TraceWaterfall trace={traceB} selection={null} onSelect={onSelect} />);
    expect((screen.getByLabelText("Search operations") as HTMLInputElement).value).toBe("");
    expect(readRange()).toEqual({ startMs: 0, endMs: WALL_MS });

    rerender(<TraceWaterfall trace={traceA} selection={null} onSelect={onSelect} />);
    expect((screen.getByLabelText("Search operations") as HTMLInputElement).value).toBe("tool");
    expect(readRange()).toEqual({ startMs: 70_000, endMs: WALL_MS });
  });
});
