import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import type {
  EvidenceRef,
  HealthIssue,
  TraceEvent,
  TraceHealth,
  TraceOperation,
} from "../api/contract";
import type { InspectorApi, TraceExportResponse } from "../api/inspector";
import type { TraceState } from "../stores/traceReducer";
import { applySnapshot, createTrace } from "../stores/traceReducer";
import type { Selection } from "../types";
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
import type { EventRound } from "./EventsView";
import { EVENT_PAGE_SIZE, EventsView } from "./EventsView";

beforeEach(() => {
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:test"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

function ev(sequence: number): EvidenceRef {
  return {
    source: "journal_event",
    run_id: RUN_ID,
    event_id: `ev_${String(sequence).padStart(3, "0")}`,
    sequence,
  };
}

function buildExport(through: number, events: TraceEvent[] = []): TraceExportResponse {
  return {
    schema_version: "1.0",
    generated_at: iso(0),
    run: makeRun({ run_id: RUN_ID }),
    through_sequence: through,
    earliest_sequence: 1,
    truncated_events: false,
    health: makeHealth(),
    events,
    operations: [],
    relations: [],
  };
}

function stubApi(exportTrace?: InspectorApi["exportTrace"]): InspectorApi {
  return {
    exportTrace: exportTrace ?? vi.fn(async () => buildExport(0)),
  } as unknown as InspectorApi;
}

function sampleEvents(): TraceEvent[] {
  return [
    makeEvent(1, {
      event_type: "run.started",
      ids: { step_id: "step_1" },
      data: { run_kind: "agent" },
    }),
    makeEvent(2, {
      event_type: "model.started",
      ids: { model_call_id: "mc_main", step_id: "step_1" },
      data: { model: "main" },
    }),
    makeEvent(3, {
      event_type: "tool.intent",
      ids: { invocation_id: "inv_2", step_id: "step_1" },
      data: { tool_name: "bash" },
    }),
    makeEvent(4, {
      event_type: "tool.failed",
      ids: { invocation_id: "inv_2", step_id: "step_1" },
      data: { error_category: "permission_denied" },
    }),
    makeEvent(5, {
      event_type: "model.completed",
      ids: { model_call_id: "mc_main", step_id: "step_1" },
      data: { finish_reason: "stop" },
    }),
  ];
}

function sampleOperations(): TraceOperation[] {
  return [
    makeOperation("op_root", { kind: "run", evidence: [ev(1)] }),
    makeOperation("op_model", {
      ids: { model_call_id: "mc_main", step_id: "step_1" },
      evidence: [ev(2), ev(5)],
    }),
    makeOperation("op_tool", {
      kind: "tool",
      ids: { invocation_id: "inv_2", step_id: "step_1" },
      evidence: [ev(3), ev(4)],
    }),
  ];
}

function buildTrace(
  events: TraceEvent[],
  options: {
    through?: number;
    operations?: TraceOperation[];
    health?: TraceHealth;
  } = {},
): TraceState {
  const through = options.through ?? Math.max(1, ...events.map((event) => event.sequence));
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: through,
      events,
      operations: options.operations ?? sampleOperations(),
      relations: [],
      health: options.health ?? makeHealth({ through_sequence: through }),
    }),
    BASE_MS + 4000,
  );
}

interface ViewOptions {
  api?: InspectorApi;
  visibleThrough?: number;
  followLive?: boolean;
  onFollowLiveChange?: (followLive: boolean) => void;
  onSelect?: (selection: Selection) => void;
  onLocate?: (selection: Selection) => void;
  selection?: Selection | null;
  rounds?: readonly EventRound[];
}

function viewProps(trace: TraceState, options: ViewOptions = {}) {
  return {
    trace,
    selection: options.selection ?? null,
    api: options.api ?? stubApi(),
    visibleThrough: options.visibleThrough ?? trace.throughSequence,
    followLive: options.followLive ?? false,
    onFollowLiveChange: options.onFollowLiveChange ?? (() => undefined),
    onSelect: options.onSelect ?? (() => undefined),
    onLocate: options.onLocate ?? (() => undefined),
    rounds: options.rounds,
  };
}

function renderView(trace: TraceState, options: ViewOptions = {}) {
  return render(<EventsView {...viewProps(trace, options)} />);
}

function rowSequences(): string[] {
  return screen
    .getAllByTestId("event-row")
    .map((row) => within(row).getAllByRole("cell")[0].textContent ?? "");
}

describe("EventsView journal ordering", () => {
  it("renders rows in durable sequence order regardless of projection order", () => {
    const trace = buildTrace(sampleEvents());
    const reversed: TraceState = { ...trace, events: [...trace.events].reverse() };
    renderView(reversed);

    const rows = screen.getAllByTestId("event-row");
    expect(rows).toHaveLength(5);
    expect(rowSequences()).toEqual(["1", "2", "3", "4", "5"]);
    expect(screen.getByTestId("events-page-status").textContent).toBe("Rows 1–5 of 5");
  });

  it("selects a row as an event selection and highlights the active selection", () => {
    const onSelect = vi.fn();
    renderView(buildTrace(sampleEvents()), {
      onSelect,
      selection: { kind: "event", id: "ev_003" },
    });

    const rows = screen.getAllByTestId("event-row");
    expect(rows[2].getAttribute("data-selected")).toBe("true");
    expect(rows[0].getAttribute("data-selected")).toBe("false");
    fireEvent.click(rows[3]);
    expect(onSelect).toHaveBeenCalledWith({ kind: "event", id: "ev_004" });
  });
});

describe("EventsView safe projection", () => {
  it("renders an unknown event type verbatim and locates it", () => {
    const onLocate = vi.fn();
    const events = [
      makeEvent(1),
      makeEvent(2, {
        event_type: "vendor.mystery.event",
        ids: { custom_scope_id: "scope_9" },
        data: { custom_field: "value", count: 3 },
      }),
    ];
    renderView(buildTrace(events), { onLocate });

    const rows = screen.getAllByTestId("event-row");
    expect(within(rows[1]).getByText("vendor.mystery.event")).toBeTruthy();
    const row = rows[1];
    expect(within(row).getByText(/custom_field/)).toBeTruthy();
    fireEvent.click(within(row).getByRole("button", { name: "Locate event ev_002" }));
    expect(onLocate).toHaveBeenCalledWith({ kind: "event", id: "ev_002" });
  });
});

describe("EventsView filters and search", () => {
  it("filters by search text, event type and related operation", () => {
    const trace = buildTrace(sampleEvents(), { operations: sampleOperations() });
    renderView(trace);

    fireEvent.change(screen.getByLabelText("Search events"), { target: { value: "permission" } });
    expect(screen.getAllByTestId("event-row")).toHaveLength(1);
    expect(screen.getByTestId("event-row").textContent).toContain("tool.failed");
    expect(screen.getByTestId("events-page-status").textContent).toBe("Rows 1–1 of 1");

    fireEvent.change(screen.getByLabelText("Search events"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Event type"), { target: { value: "tool.intent" } });
    expect(screen.getAllByTestId("event-row")).toHaveLength(1);
    expect(rowSequences()).toEqual(["3"]);

    fireEvent.change(screen.getByLabelText("Event type"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Operation"), { target: { value: "op_model" } });
    expect(rowSequences()).toEqual(["2", "5"]);

    fireEvent.change(screen.getByLabelText("Operation"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Search events"), { target: { value: "absent-token" } });
    expect(screen.getByTestId("events-empty")).toBeTruthy();
    expect(screen.queryByTestId("event-row")).toBeNull();
  });

  it("filters to health anomaly ranges when anomalies only is enabled", () => {
    const issues: HealthIssue[] = [
      {
        code: "sequence_gap",
        severity: "warning",
        range: { from_sequence: 3, through_sequence: 4 },
        evidence: [],
      },
    ];
    const trace = buildTrace(sampleEvents(), {
      health: makeHealth({ through_sequence: 5, phase: "degraded", issues }),
    });
    renderView(trace);
    expect(screen.getByTestId("events-health-banner").textContent).toContain("Trace health: degraded");

    fireEvent.click(screen.getByLabelText("Anomalies only"));
    expect(rowSequences()).toEqual(["3", "4"]);
  });

  it("renders the round filter only when rounds are provided", () => {
    const trace = buildTrace(sampleEvents());
    renderView(trace);
    expect(screen.queryByLabelText("Round")).toBeNull();
    cleanup();

    const rounds: EventRound[] = [{ id: "round_1", label: "Round 1", fromSequence: 1, throughSequence: 2 }];
    renderView(trace, { rounds });
    fireEvent.change(screen.getByLabelText("Round"), { target: { value: "round_1" } });
    expect(rowSequences()).toEqual(["1", "2"]);
  });
});

describe("EventsView coverage and export", () => {
  it("shows a retention gap banner from the earliest visible sequence", () => {
    const trace: TraceState = { ...buildTrace(sampleEvents()), earliestSequence: 40 };
    renderView(trace, { visibleThrough: 5 });
    const banner = screen.getByTestId("events-retention-banner");
    expect(banner.textContent).toContain("Retention gap");
    expect(banner.textContent).toContain("before sequence 40");
  });

  it("exports exactly the visible durable prefix", async () => {
    const exportTrace = vi.fn(
      async (_sessionId: string, _runId: string, options?: { through?: number | null }) =>
        buildExport(options?.through ?? 0, [makeEvent(1), makeEvent(2)]),
    );
    const api = { exportTrace } as unknown as InspectorApi;
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

    renderView(buildTrace(sampleEvents()), { api, visibleThrough: 2 });
    expect(screen.getAllByTestId("event-row")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Export visible prefix" }));
    const feedback = await screen.findByTestId("events-feedback");
    expect(exportTrace).toHaveBeenCalledWith(SESSION_ID, RUN_ID, { through: 2 });
    expect(feedback.textContent).toContain("Exported 2 events through sequence 2.");
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    clickSpy.mockRestore();
  });
});

describe("EventsView mounted row cap", () => {
  it("keeps 10,000 projected events to one bounded page of rows", { timeout: 30_000 }, () => {
    const events = Array.from({ length: 10000 }, (_unused, index) =>
      makeEvent(index + 1, {
        event_type: index % 2 === 0 ? "model.started" : "tool.completed",
      }),
    );
    const trace = buildTrace(events, {
      through: 10000,
      operations: [makeOperation("op_run", { kind: "run", evidence: [ev(1)] })],
    });

    renderView(trace, { visibleThrough: 10000 });
    const rows = screen.getAllByTestId("event-row");
    expect(rows).toHaveLength(EVENT_PAGE_SIZE);
    expect(EVENT_PAGE_SIZE).toBeLessThanOrEqual(250);
    expect(screen.getByTestId("events-page-status").textContent).toBe("Rows 1–200 of 10000");
    expect(rowSequences()[0]).toBe("1");
    expect(rowSequences()[199]).toBe("200");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const nextRows = screen.getAllByTestId("event-row");
    expect(nextRows).toHaveLength(EVENT_PAGE_SIZE);
    expect(rowSequences()[0]).toBe("201");
    expect(screen.getByTestId("events-page-status").textContent).toBe("Rows 201–400 of 10000");

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(rowSequences()[0]).toBe("1");
  });
});

describe("EventsView live follow", () => {
  it("reports follow-live changes and reflects the controlled value", () => {
    const onChange = vi.fn();
    const trace = buildTrace(sampleEvents());
    const baseProps = viewProps(trace, { followLive: false, onFollowLiveChange: onChange });
    const { rerender } = render(<EventsView {...baseProps} />);

    const checkbox = screen.getByLabelText("Follow live") as HTMLInputElement;
    expect(checkbox.checked).toBe(false);
    fireEvent.click(checkbox);
    expect(onChange).toHaveBeenCalledWith(true);

    rerender(<EventsView {...viewProps(trace, { followLive: true, onFollowLiveChange: onChange })} />);
    expect((screen.getByLabelText("Follow live") as HTMLInputElement).checked).toBe(true);
  });
});
