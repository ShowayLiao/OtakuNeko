import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { createElement } from "react";

import type {
  EvidenceRef,
  OperationKind,
  OperationState,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import { applyEventsPage, createTrace } from "../stores/traceReducer";
import {
  RUN_ID,
  SESSION_ID,
  iso,
  makeEvent,
  makeOperation,
  makeRelation,
} from "../test/factories";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
// React Flow needs ResizeObserver to mount its canvas; provide it before importing GraphView
// so the module-level CAN_RENDER_FLOW check passes under jsdom.
vi.stubGlobal("ResizeObserver", ResizeObserverStub);
const { GraphView } = await import("../components/GraphView");

const THROUGH = 40;

function eventRef(sequence: number): EvidenceRef {
  return {
    source: "journal_event",
    run_id: RUN_ID,
    event_id: `ev_${String(sequence).padStart(3, "0")}`,
    sequence,
  };
}

function op(
  operationId: string,
  kind: OperationKind,
  options: {
    start?: number;
    end?: number | null;
    state?: OperationState;
    ids?: Record<string, string>;
    role?: TraceOperation["role"];
    facts?: Record<string, string | number | boolean | null>;
    safeCode?: string;
  } = {},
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
  });
}

function traceOf(operations: TraceOperation[], relations: TraceRelation[] = []) {
  const events = Array.from({ length: THROUGH }, (_, index) => makeEvent(index + 1));
  return applyEventsPage(
    createTrace(SESSION_ID, RUN_ID, 0),
    {
      events,
      operation_upserts: operations,
      relation_upserts: relations,
      through_sequence: THROUGH,
    },
    1000,
  );
}

function renderGraph(
  trace: ReturnType<typeof traceOf>,
  onSelect = vi.fn(),
): ReturnType<typeof render> {
  return render(
    createElement(GraphView, {
      trace,
      selection: null,
      onSelect,
      density: "standard" as const,
    }),
  );
}

afterEach(() => {
  cleanup();
});

describe("GraphView Round containers", () => {
  it("renders Round containers stacked in durable Round order with history collapsed", async () => {
    const trace = traceOf([
      op("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      op("op_tool_1", "tool", { ids: { step_id: "step_1" }, start: 2, end: 3 }),
      op("op_model_2", "model", { ids: { step_id: "step_2" }, start: 5, end: 7 }),
      op("op_tool_2", "tool", { ids: { step_id: "step_2" }, start: 6, end: 7 }),
    ]);
    const { getAllByTestId, findAllByTestId } = renderGraph(trace);
    const containers = await findAllByTestId("round-container");
    expect(containers.length).toBeGreaterThanOrEqual(2);
    const labels = containers.map(
      (container) => container.querySelector('[data-testid="round-label"]')?.textContent,
    );
    expect(labels.slice(0, 2)).toEqual(["ROUND 01", "ROUND 02"]);
    // Completed history Rounds are collapsed: header only, no cards.
    expect(containers[0]!.getAttribute("data-collapsed")).toBe("true");
    expect(containers[1]!.getAttribute("data-collapsed")).toBe("true");
    expect(containers[0]!.querySelectorAll('[data-testid="round-card"]')).toHaveLength(0);
    fireEvent.click(
      containers[0]!.querySelector('[data-testid="round-toggle"]') as HTMLButtonElement,
    );
    await waitFor(() => {
      expect(getAllByTestId("round-container")[0]!.getAttribute("data-collapsed")).toBe("false");
    });
    expect(
      getAllByTestId("round-container")[0]!.querySelectorAll('[data-testid="round-card"]'),
    ).toHaveLength(2);
  });

  it("shows failed Round status and the running model card while keeping history collapsed", async () => {
    const trace = traceOf([
      op("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      op("op_tool_failed", "tool", {
        ids: { action_id: "bash", step_id: "step_1" },
        start: 2,
        end: 3,
        state: "failed",
        safeCode: "UpstreamError",
      }),
      op("op_model_2", "model", { ids: { step_id: "step_2" }, start: 5, end: null, state: "started" }),
    ]);
    const { findAllByTestId } = renderGraph(trace, vi.fn());
    const containers = await findAllByTestId("round-container");
    const failed = containers.find(
      (container) =>
        container.querySelector('[data-testid="round-label"]')?.textContent === "ROUND 01",
    );
    expect(failed).toBeDefined();
    expect(
      failed!.querySelector('[data-testid="round-status"]')?.textContent,
    ).toBe("1 failed");
    // Rounds with failures are expanded by default.
    expect(failed!.getAttribute("data-collapsed")).toBe("false");
    const active = containers.find(
      (container) =>
        container.querySelector('[data-testid="round-label"]')?.textContent === "ROUND 02",
    );
    expect(active).toBeDefined();
    expect(active!.getAttribute("data-collapsed")).toBe("false");
    expect(
      active!.querySelector('[data-testid="round-status"]')?.textContent,
    ).toBe("Running · current operation");
    expect(
      active!.querySelector('[data-testid="round-card-running"]')?.textContent,
    ).toBe("Running · current operation");
  });

  it("lays tools horizontally with wrap and draws downward trunk arrows without a run root card", async () => {
    const tools = [1, 2, 3, 4].map((index) =>
      op(`op_tool_${index}`, "tool", {
        ids: { action_id: `tool_${index}`, step_id: "step_1" },
        start: 2 + index,
        end: 3 + index,
      }),
    );
    const trace = traceOf([
      op("op_run", "run", { start: 1, end: 12 }),
      op("op_context", "context", {
        ids: { step_id: "step_1" },
        facts: { token_count: 2048 },
        start: 1,
        end: 2,
      }),
      op("op_model_1", "model", {
        ids: { step_id: "step_1" },
        role: { role: "main", model_call_id: "mc_1" },
        start: 2,
        end: 4,
      }),
      ...tools,
    ], [
      makeRelation("rel_run_tool", "op_run", "op_tool_1", {
        kind: "contains",
        evidence: [eventRef(2)],
      }),
    ]);
    const { findAllByTestId, findByRole } = renderGraph(trace, vi.fn());
    const containers = await findAllByTestId("round-container");
    expect(containers).toHaveLength(1);
    const container = containers[0]!;
    // Completed history Rounds are collapsed by default; expand to inspect the trunk.
    expect(container.getAttribute("data-collapsed")).toBe("true");
    fireEvent.click(await findByRole("button", { name: "Expand all" }));
    await waitFor(() => {
      expect(container.getAttribute("data-collapsed")).toBe("false");
    });
    // The run operation is a summary line, never a canvas card/root.
    expect(container.querySelector('[data-operation-id="op_run"]')).toBeNull();
    const cards = [...container.querySelectorAll<HTMLElement>('[data-testid="round-card"]')];
    const toolCards = cards.filter((card) => card.getAttribute("data-role") === "tool");
    expect(toolCards).toHaveLength(4);
    const tops = toolCards.map((card) => Number.parseFloat(card.style.top));
    expect(tops[1]).toBe(tops[0]);
    expect(tops[2]).toBe(tops[0]);
    expect(tops[3]).toBeGreaterThan(tops[0]!);
    const arrows = [...container.querySelectorAll<HTMLElement>('[data-testid="round-arrow"]')];
    expect(arrows.map((arrow) => arrow.getAttribute("data-from-role"))).toEqual([
      "context",
      "model",
    ]);
    expect(arrows.map((arrow) => arrow.getAttribute("data-to-role"))).toEqual(["model", "tool"]);
    expect(arrows.every((arrow) => arrow.getAttribute("data-direction") === "down")).toBe(true);
    // The run root summary is a top line, not a canvas node.
    expect(document.querySelector('[data-testid="graph-run-summary"]')?.textContent).toContain(
      "Run ·",
    );
  });

  it("selects the operation when a card is clicked, and the relation from a Round relation chip", async () => {
    const trace = traceOf([
      op("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
      op("op_tool_1", "tool", { ids: { action_id: "read_file", step_id: "step_1" }, start: 2, end: 3 }),
    ], [
      makeRelation("rel_caused", "op_model_1", "op_tool_1", {
        kind: "caused",
        evidence: [eventRef(2)],
      }),
    ]);
    const onSelect = vi.fn();
    const { findAllByTestId } = renderGraph(trace, onSelect);
    const containers = await findAllByTestId("round-container");
    const container = containers[0]!;
    // Completed history round is collapsed by default; expand it first.
    fireEvent.click(
      container.querySelector('[data-testid="round-toggle"]') as HTMLButtonElement,
    );
    await waitFor(() => {
      expect(container.querySelectorAll('[data-testid="round-card"]').length).toBe(2);
    });
    const toolCard = container.querySelector<HTMLElement>('[data-operation-id="op_tool_1"]')!;
    fireEvent.click(toolCard);
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_tool_1" });
    fireEvent.keyDown(toolCard, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledTimes(2);
    const chip = container.querySelector<HTMLButtonElement>('[aria-label="relation rel_caused"]');
    expect(chip).not.toBeNull();
    fireEvent.click(chip!);
    expect(onSelect).toHaveBeenCalledWith({ kind: "relation", id: "rel_caused" });
  });

  it("keeps zoom, fit and text-alternative controls available", async () => {
    const trace = traceOf([
      op("op_model_1", "model", { ids: { step_id: "step_1" }, start: 1, end: 3 }),
    ]);
    const { findByRole, findAllByTestId } = renderGraph(trace, vi.fn());
    await findAllByTestId("round-container");
    for (const name of ["Zoom in", "Zoom out"]) {
      const button = await findByRole("button", { name });
      fireEvent.click(button);
    }
    fireEvent.click(await findByRole("button", { name: "Fit" }));
    fireEvent.click(await findByRole("button", { name: "Text alternative" }));
    await waitFor(() => {
      expect(document.querySelectorAll('[data-testid="round-container"]')).toHaveLength(0);
    });
    expect(document.querySelector('[data-testid="graph-text-ops"]')).not.toBeNull();
  });
});
