import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";

import type {
  EvidenceRef,
  OperationKind,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import { applyEventsPage, createTrace, type TraceState } from "../stores/traceReducer";
import { iso, makeEvent, makeOperation, makeRelation, RUN_ID, SESSION_ID } from "../test/factories";
import { SequenceView } from "../components/SequenceView";
import { buildSequenceModel } from "./sequenceModel";

afterEach(cleanup);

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

function mount(trace: TraceState, handlers: { onLocate?: (selection: unknown) => void } = {}) {
  const onSelect = vi.fn();
  const onLocate = handlers.onLocate ?? vi.fn();
  const utils = render(
    createElement(SequenceView, {
      trace,
      selection: null,
      onSelect,
      onLocate: onLocate as never,
    }),
  );
  return { ...utils, onSelect, onLocate };
}

describe("SequenceView V2", () => {
  it("keeps the observed message direction even when context_input points model -> context", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 9),
        op("op_context", "context", 2, 2, { ids: { step_id: "step_1" } }),
        op("op_model", "model", 4, 6, { ids: { step_id: "step_1" } }),
      ],
      [
        makeRelation("rel_ctx", "op_model", "op_context", {
          kind: "context_input",
          evidence: [ref(2)],
        }),
      ],
    );

    const model = buildSequenceModel(trace);
    const message = model.messages.find((item) => item.id === "message:rel_ctx")!;
    expect(message.fromParticipant).toBe("context");
    expect(message.toParticipant).toBe("model");

    mount(trace);
    const button = screen.getByLabelText("message message:rel_ctx");
    expect(button.textContent).toContain("→");
    expect(button.className).toContain("seq-message--solid");
  });

  it("splits same-participant activations only when their durable intervals overlap", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_tool_1", "tool", 2, 6, { facts: { tool: "read_file" } }),
      op("op_tool_2", "tool", 4, 8, { facts: { tool: "read_file" } }),
    ]);

    const { container } = mount(trace);
    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(3);
    const toolOptions = options.filter((option) =>
      option.textContent?.includes("read_file"),
    );
    expect(toolOptions).toHaveLength(2);
    for (const option of toolOptions) {
      expect(option.getAttribute("data-track-count")).toBe("2");
      const left = Number.parseFloat((option as HTMLElement).style.left);
      const width = Number.parseFloat((option as HTMLElement).style.width);
      const executor = container.querySelector(
        '[data-testid="sequence-participant-header"][data-participant-id="executor"]',
      ) as HTMLElement;
      const columnLeft = Number.parseFloat(executor.style.left);
      const columnWidth = Number.parseFloat(executor.style.width);
      expect(left).toBeGreaterThanOrEqual(columnLeft - 0.01);
      expect(left + width).toBeLessThanOrEqual(columnLeft + columnWidth + 0.01);
    }
    // Two provably overlapping bars get separate temporary tracks.
    expect(toolOptions.map((option) => option.getAttribute("data-track"))).toEqual(["0", "1"]);
  });

  it("keeps sticky participant headers, lifelines and message endpoints on one centerX", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 9),
        op("op_context", "context", 2, 2),
        op("op_model", "model", 4, 6),
      ],
      [
        makeRelation("rel_ctx", "op_model", "op_context", {
          kind: "context_input",
          evidence: [ref(2)],
        }),
      ],
    );

    const { container } = mount(trace);
    const headers = [...container.querySelectorAll('[data-testid="sequence-participant-header"]')];
    const lifelines = [...container.querySelectorAll('[data-testid="sequence-lifeline"]')];
    expect(headers.length).toBeGreaterThan(0);
    expect(lifelines).toHaveLength(headers.length);

    const headingCenter = new Map<string, number>();
    for (const header of headers) {
      const participantId = header.getAttribute("data-participant-id")!;
      const center = Number(header.getAttribute("data-center-x"));
      expect(Number.isFinite(center)).toBe(true);
      headingCenter.set(participantId, center);
    }
    const headerCenters = [...headingCenter.values()];
    const lifelineCenters = lifelines.map((lifeline) =>
      Number(lifeline.getAttribute("data-center-x")),
    );
    expect(lifelineCenters).toEqual(headerCenters);

    const messageButton = screen.getByLabelText("message message:rel_ctx");
    // Durable direction is model -> context; the viewer normalizes context_input to context -> model.
    expect(Number(messageButton.getAttribute("data-from-x"))).toBeCloseTo(
      headingCenter.get("context")!,
      5,
    );
    expect(Number(messageButton.getAttribute("data-to-x"))).toBeCloseTo(
      headingCenter.get("model")!,
      5,
    );
  });

  it("shows Round header labels/status and collapsed member frames", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model_1", "model", 2, 3, {
        ids: { step_id: "step_1", model_call_id: "mc_1" },
        execution_state: "completed",
      }),
      op("op_tool_1", "tool", 4, 5, {
        ids: { step_id: "step_1" },
        execution_state: "completed",
      }),
      op("op_model_2", "model", 6, 8, {
        ids: { step_id: "step_2", model_call_id: "mc_2" },
        execution_state: "failed",
      }),
    ]);

    const { container } = mount(trace);
    const labels = [...container.querySelectorAll('[data-testid="sequence-round-label"]')];
    const statuses = [...container.querySelectorAll('[data-testid="sequence-round-status"]')];
    expect(labels.map((label) => label.textContent)).toEqual(["R01", "R02"]);
    expect(statuses[0]!.textContent).toMatch(/Completed · 2 operations/);
    expect(statuses[1]!.textContent).toMatch(/1 failed/);
    expect(statuses[1]!.className).toContain("tone-error");
  });

  it("dims non-matching activations while searching without dropping keyboard targets", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 3, { ids: { step_id: "step_1" } }),
      op("op_tool", "tool", 4, 5, { ids: { step_id: "step_1" } }),
    ]);

    const { container } = mount(trace);
    fireEvent.change(screen.getByLabelText("Search sequence"), { target: { value: "model call" } });
    const modelOption = container.querySelector("#cell-op_model")!;
    expect(modelOption.className).toContain("is-match");
    expect(container.querySelector("#cell-op_tool")!.className).toContain("is-dimmed");
    expect(screen.getByRole("status").textContent).toContain("match");
  });

  it("keeps the follow-live affordance without breaking selection", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 3, { ids: { step_id: "step_1" } }),
    ]);
    const onSelect = vi.fn();
    render(
      createElement(SequenceView, {
        trace,
        selection: null,
        onSelect,
        followLive: true,
      }),
    );
    expect(screen.getByText(/follow live/).textContent).toContain("●");
    fireEvent.click(screen.getAllByRole("option")[0]!);
    expect(onSelect).toHaveBeenCalled();
  });

  it("renders a failed return as a dashed exception and selects its relation on click", () => {
    const trace = buildTrace(
      [
        op("op_run", "run", 1, 9),
        op("op_model", "model", 4, 6, { execution_state: "failed" }),
      ],
      [
        makeRelation("rel_terminal", "op_model", "op_run", {
          kind: "exchange",
          message_phase: "response_terminal",
          evidence: [ref(6)],
        }),
      ],
    );

    const { onSelect } = mount(trace);
    const button = screen.getByLabelText("message message:rel_terminal");
    expect(button.className).toContain("seq-message--dashed");
    expect(button.className).toContain("seq-message--exception");
    expect(button.textContent).toContain("!");
    fireEvent.click(button);
    expect(onSelect).toHaveBeenCalledWith({ kind: "relation", id: "rel_terminal" });
  });

  it("renders an untimed interaction without inventing sequence positions", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      makeOperation("op_model_untimed", {
        kind: "model",
        evidence: [],
        timing: {
          start_at: null,
          end_at: null,
          duration_ms: null,
          basis: "unknown",
          start_evidence: null,
          end_evidence: null,
        },
        ids: { model_call_id: "mc_1" },
      }),
      op("op_tool", "tool", 3, 4, { ids: { model_call_id: "mc_1" } }),
    ]);

    const model = buildSequenceModel(trace);
    expect(model.rounds).toHaveLength(0);
    expect(model.activations.find((item) => item.operationId === "op_model_untimed")!.timed).toBe(
      false,
    );

    const { onSelect } = mount(trace);
    const untimed = screen.getByRole("button", { name: /untimed · model call/ });
    fireEvent.click(untimed);
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_model_untimed" });
  });

  it("preserves retry attempt ids across retries of the same tool", () => {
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

    mount(trace);
    const options = screen.getAllByRole("option");
    const labels = options.map((option) => option.textContent ?? "");
    expect(labels.some((label) => label.includes("attempt 1"))).toBe(true);
    expect(labels.some((label) => label.includes("attempt 2"))).toBe(true);
  });

  it("collapses historical Rounds by default and expands only on demand", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model_1", "model", 2, 3, {
        ids: { step_id: "step_1", model_call_id: "mc_1" },
        execution_state: "completed",
      }),
      op("op_tool_1", "tool", 4, 5, {
        ids: { step_id: "step_1" },
        execution_state: "completed",
      }),
      op("op_model_2", "model", 6, 8, {
        ids: { step_id: "step_2", model_call_id: "mc_2" },
        execution_state: "started",
      }),
    ]);

    const model = buildSequenceModel(trace);
    expect(model.rounds).toHaveLength(2);
    expect(model.rounds[0]!.collapsedByDefault).toBe(true);
    expect(model.rounds[1]!.collapsedByDefault).toBe(false);

    const { container } = mount(trace);
    expect(container.querySelector("#cell-op_model_1")).toBeNull();
    expect(container.querySelector("#cell-op_model_2")).not.toBeNull();

    const markers = [...container.querySelectorAll(".sequence-round-marker")];
    expect(markers).toHaveLength(2);
    expect(markers[0]!.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(markers[0]!);
    expect(container.querySelector("#cell-op_model_1")).not.toBeNull();
  });

  it("locates the selected activation after a participant filter narrows the layer", () => {
    const trace = buildTrace([
      op("op_run", "run", 1, 9),
      op("op_model", "model", 2, 3, { ids: { step_id: "step_1" } }),
      op("op_tool", "tool", 4, 5, { ids: { step_id: "step_1" } }),
    ]);

    const onLocate = vi.fn();
    const { container, onSelect } = mount(trace, { onLocate });
    fireEvent.click(screen.getByRole("button", { name: /Executor · 1/ }));
    expect(container.querySelector("#cell-op_tool")).toBeNull();

    const modelOption = screen
      .getAllByRole("option")
      .find((option) => option.id === "cell-op_model")!;
    fireEvent.click(modelOption);
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_model" });
    fireEvent.doubleClick(modelOption);
    expect(onLocate).toHaveBeenCalledWith({ kind: "operation", id: "op_model" });
  });
});
