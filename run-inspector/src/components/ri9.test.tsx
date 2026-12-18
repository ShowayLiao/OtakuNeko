import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { App } from "../App";
import {
  InspectorNotFoundError,
  type InspectorApi,
  type TraceExportResponse,
} from "../api/inspector";
import { applySnapshot, createTrace } from "../stores/traceReducer";
import {
  BASE_MS,
  iso,
  makeEvent,
  makeHealth,
  makeOperation,
  makeRun,
  makeSnapshot,
  RUN_ID,
  SESSION_ID,
} from "../test/factories";

function terminalApi(overrides: Partial<InspectorApi> = {}): InspectorApi {
  const health = makeHealth({
    through_sequence: 2,
    checked_at: iso(2000),
    issues: [],
  });
  return {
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
        health,
      }),
    fetchEvents: async () => {
      throw new Error("terminal run must not catch up");
    },
    subscribeEvents: vi.fn(),
    fetchPayload: async () => {
      throw new Error("not used");
    },
    fetchHealth: async () => ({ schema_version: "1", health }),
    exportTrace: async () => {
      throw new Error("not used");
    },
    ...overrides,
  };
}

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

describe("RI9 deep links", () => {
  it("shows the unified unavailable-or-not-found state for hidden runs", async () => {
    window.history.replaceState(
      {},
      "",
      `/?session_id=${SESSION_ID}&run_id=run_hidden&view=graph&selection=operation%3Aop_model_1`,
    );
    const api = terminalApi({
      fetchSnapshot: async () => {
        throw new InspectorNotFoundError();
      },
    });

    render(<App api={api} />);

    const warning = await screen.findByText(/does not exist or the current identity/i);
    expect(warning.textContent ?? "").toContain("never grants access");
    expect((await screen.findByTestId("phase-badge")).getAttribute("data-phase")).toBe(
      "unobservable",
    );
    expect(screen.getByText(/run run_hidden/)).toBeTruthy();
  });
});

describe("RI9 export", () => {
  it("downloads the authorized export JSON through a transient object URL", async () => {
    window.history.replaceState({}, "", `/?session_id=${SESSION_ID}&run_id=${RUN_ID}`);
    const createObjectURL = vi.fn(() => "blob:ri9-export");
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    let anchorDownload = "";
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      anchorDownload = this.download;
    });
    const trace = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, BASE_MS),
      makeSnapshot({
        through_sequence: 2,
        run: makeRun({ execution_state: "completed", last_durable_sequence: 2 }),
        events: [makeEvent(1), makeEvent(2)],
        operations: [makeOperation("op_run", { kind: "run" })],
        health: makeHealth({ through_sequence: 2, checked_at: iso(2000) }),
      }),
      BASE_MS + 1000,
    );
    const exported: TraceExportResponse = {
      schema_version: "1",
      generated_at: iso(2000),
      run: trace.run!,
      through_sequence: 2,
      earliest_sequence: 1,
      truncated_events: false,
      health: makeHealth({ through_sequence: 2, checked_at: iso(2000) }),
      events: trace.events,
      operations: trace.operations,
      relations: [],
    };
    const api = terminalApi({ exportTrace: async () => exported });

    render(<App api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Export JSON/ }));

    await vi.waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(1));
    expect(anchorDownload).toContain(`run-inspector-${RUN_ID}-`);
    expect(anchorDownload.endsWith(".json")).toBe(true);
    expect(document.querySelector("a")).toBeNull();
  });
});

describe("RI9 health panel", () => {
  it("lists issues and jumps to the matching event in the rendered view", async () => {
    window.history.replaceState(
      {},
      "",
      `/?session_id=${SESSION_ID}&run_id=${RUN_ID}&view=events`,
    );
    const health = makeHealth({
      through_sequence: 2,
      checked_at: iso(2000),
      phase: "degraded",
      coverage: "durable_only",
      checked_range: { from_sequence: 2, through_sequence: 2 },
      issues: [
        {
          code: "retained_history_partial",
          severity: "info",
          evidence: [],
          range: { from_sequence: 2, through_sequence: 2 },
        },
      ],
    });
    const api = terminalApi({
      fetchSnapshot: async () =>
        makeSnapshot({
          through_sequence: 2,
          run: makeRun({ execution_state: "completed", last_durable_sequence: 2 }),
          events: [makeEvent(1), makeEvent(2)],
          health,
        }),
      fetchHealth: async () => ({ schema_version: "1", health }),
    });

    render(<App api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Health/ }));

    const panel = await screen.findByTestId("health-panel");
    expect(panel.textContent ?? "").toContain("degraded");
    expect(screen.getByTestId("health-phase").textContent ?? "").toContain("degraded");
    expect(screen.getByTestId("health-coverage").textContent ?? "").toContain("durable_only");

    const issueButton = screen.getByTestId(/health-issue-retained_history_partial/);
    fireEvent.click(issueButton);

    await vi.waitFor(() => {
      const selected = screen
        .getAllByTestId("event-row")
        .find((row) => row.getAttribute("data-selected") === "true");
      expect(selected).toBeTruthy();
      expect(selected?.textContent ?? "").toContain("run.started");
    });
  });
});

describe("RI9 replay UI", () => {
  it("freezes the prefix from the replay bar and keeps ingestion intact", async () => {
    window.history.replaceState({}, "", `/?session_id=${SESSION_ID}&run_id=${RUN_ID}`);
    const api = terminalApi();
    render(<App api={api} />);

    fireEvent.click(await screen.findByRole("button", { name: /Freeze prefix/ }));
    expect(screen.getByTestId("replay-position").textContent ?? "").toContain("seq 2 / 2");
    expect(screen.getByTestId("live-status").textContent ?? "").toContain("paused");
    expect(screen.getByTestId("confirmed-watermark").textContent ?? "").toContain("2");
  });
});
