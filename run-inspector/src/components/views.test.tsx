import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { App } from "../App";
import type {
  InspectorApi,
  EventsPage,
  HealthReport,
  PayloadResponse,
  TraceExportResponse,
} from "../api/inspector";
import type { TraceState } from "../stores/traceReducer";
import { applySnapshot, createTrace } from "../stores/traceReducer";
import { projectGraph } from "../graph/graphProjection";
import { GraphTextView } from "./GraphTextView";
import { SequenceView } from "./SequenceView";
import { TraceWaterfall } from "./TraceWaterfall";
import {
  BASE_MS,
  RUN_ID,
  SESSION_ID,
  iso,
  makeEvent,
  makeHealth,
  makeOperation,
  makeRelation,
  makeRun,
  makeSnapshot,
} from "../test/factories";

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

function buildTrace(overrides: Parameters<typeof makeSnapshot>[0] = {}): TraceState {
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: 3,
      events: [makeEvent(1), makeEvent(2), makeEvent(3)],
      operations: [
        makeOperation("op_run", { kind: "run" }),
        makeOperation("op_model", {
          kind: "model",
          timing: {
            start_at: iso(1000),
            end_at: iso(2000),
            duration_ms: 1000,
            basis: "step_lifecycle",
            start_evidence: null,
            end_evidence: null,
          },
        }),
        makeOperation("op_tool", {
          kind: "tool",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_003", sequence: 3 }],
          timing: {
            start_at: iso(3000),
            end_at: null,
            duration_ms: null,
            basis: "unknown",
            start_evidence: null,
            end_evidence: null,
          },
        }),
      ],
      relations: [makeRelation("rel_contains", "op_run", "op_model", { kind: "contains" })],
      health: makeHealth({ through_sequence: 3, checked_at: iso(3000) }),
      ...overrides,
    }),
    BASE_MS + 4000,
  );
}

describe("GraphTextView", () => {
  it("lists every projected operation and relation and selects them", () => {
    const trace = buildTrace();
    const model = projectGraph([trace], "run");
    const onSelect = vi.fn();
    render(<GraphTextView model={model} selection={null} onSelect={onSelect} />);

    const ops = screen.getByTestId("graph-text-ops");
    expect(within(ops).getByRole("button", { name: "op_run" })).toBeTruthy();
    expect(within(ops).getByRole("button", { name: "op_model" })).toBeTruthy();
    expect(within(ops).getByRole("button", { name: "op_tool" })).toBeTruthy();

    const relations = screen.getByTestId("graph-text-relations");
    expect(within(relations).getByRole("button", { name: "rel_contains" })).toBeTruthy();
    expect(within(relations).getByText("op_model")).toBeTruthy();

    fireEvent.click(within(ops).getByRole("button", { name: "op_tool" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_tool" });
    fireEvent.click(within(relations).getByRole("button", { name: "rel_contains" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "relation", id: "rel_contains" });
  });

  it("warns about dangling relations instead of inventing nodes", () => {
    const trace = buildTrace({
      relations: [makeRelation("rel_dangling", "op_run", "op_missing", { kind: "caused" })],
    });
    const model = projectGraph([trace], "run");
    expect(model.stats.danglingRelationCount).toBe(1);
    render(<GraphTextView model={model} selection={null} onSelect={() => undefined} />);
    expect(screen.getByText(/1 relation\(s\) reference operations outside this projection/)).toBeTruthy();
    expect(model.edges).toHaveLength(0);
  });
});

describe("SequenceView", () => {
  it("renders one cell per operation and moves focus with the keyboard", () => {
    const trace = buildTrace();
    render(<SequenceView trace={trace} selection={null} onSelect={() => undefined} />);
    const listbox = screen.getByRole("listbox");
    const cells = screen.getAllByRole("option");
    expect(cells).toHaveLength(3);

    const initial = listbox.getAttribute("aria-activedescendant");
    expect(initial).toMatch(/^cell-op_/);
    fireEvent.keyDown(cells[0], { key: "ArrowRight" });
    const second = listbox.getAttribute("aria-activedescendant");
    expect(second).not.toBe(initial);
    fireEvent.keyDown(cells[1], { key: "ArrowRight" });
    const third = listbox.getAttribute("aria-activedescendant");
    expect(third).not.toBe(second);
    fireEvent.keyDown(cells[2], { key: "Home" });
    expect(listbox.getAttribute("aria-activedescendant")).toBe(initial);
  });

  it("selects an operation and its evidence can be reached from the panel", () => {
    const trace = buildTrace();
    const onSelect = vi.fn();
    render(<SequenceView trace={trace} selection={null} onSelect={onSelect} />);
    const cells = screen.getAllByRole("option");
    fireEvent.click(cells[1]);
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_model" });
    const copy = screen.getByRole("button", { name: "Copy evidence IDs for op_tool" });
    expect(copy).toBeTruthy();
  });
});

describe("TraceWaterfall", () => {
  it("renders a timeline row per operation and a readable table alternative", () => {
    const trace = buildTrace();
    render(<TraceWaterfall trace={trace} selection={null} onSelect={() => undefined} nowMs={BASE_MS + 5000} />);

    expect(screen.getByText("Evidence waterfall")).toBeTruthy();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByTestId("waterfall-stats").textContent).toContain("3 rows");
    expect(screen.getByTestId("waterfall-stats").textContent).toContain("open intervals tracked live");

    fireEvent.click(screen.getByRole("button", { name: "Table" }));
    const table = screen.getByTestId("waterfall-table");
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    const text = table.textContent ?? "";
    expect(text).toContain("op_tool");
    expect(text).toContain("missing end");
  });

  it("reports a frozen watermark for a stale trace", () => {
    const trace = buildTrace({ through_sequence: 2, events: [makeEvent(1), makeEvent(2)] });
    const stale: TraceState = {
      ...trace,
      phase: "stale",
      frozenAtMs: BASE_MS + 2500,
      confirmedThrough: 2,
    };
    render(<TraceWaterfall trace={stale} selection={null} onSelect={() => undefined} nowMs={BASE_MS + 90_000} />);
    expect(screen.getByTestId("waterfall-stats").textContent).toContain("frozen at observation watermark");
  });
});

describe("App shell", () => {
  it("loads the run located by the URL and renders the terminal phase", async () => {
    window.history.replaceState(
      {},
      "",
      `/?session_id=${SESSION_ID}&run_id=${RUN_ID}&view=events`,
    );
    const subscribe = vi.fn();
    const api: InspectorApi = {
      mode: "fixture",
      fetchRuns: async () => ({
        schema_version: "1",
        runs: [makeRun({ execution_state: "completed", last_durable_sequence: 2 })],
        next_cursor: null,
      }),
      fetchSnapshot: async () =>
        makeSnapshot({
          through_sequence: 2,
          run: makeRun({ execution_state: "completed", last_durable_sequence: 2 }),
          events: [makeEvent(1), makeEvent(2)],
          health: makeHealth({ through_sequence: 2, checked_at: iso(2000) }),
        }),
      fetchEvents: async (): Promise<EventsPage> => {
        throw new Error("terminal run must not catch up");
      },
      subscribeEvents: subscribe,
      fetchPayload: async (): Promise<PayloadResponse> => {
        throw new Error("not used");
      },
      fetchHealth: async (): Promise<HealthReport> => ({
        schema_version: "1",
        health: makeHealth({ through_sequence: 2 }),
      }),
      exportTrace: async (): Promise<TraceExportResponse> => {
        throw new Error("not used");
      },
    };

    render(<App api={api} />);
    expect(await screen.findByText("Harness Run Inspector")).toBeTruthy();
    expect(await screen.findByText(`run ${RUN_ID}`)).toBeTruthy();
    const badge = await screen.findByTestId("phase-badge");
    expect(badge.getAttribute("data-phase")).toBe("replay");
    const rows = screen.getAllByTestId("event-row");
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent ?? "").toContain("run.started");
    expect(subscribe).not.toHaveBeenCalled();
    window.history.replaceState({}, "", "/");
  });
});
