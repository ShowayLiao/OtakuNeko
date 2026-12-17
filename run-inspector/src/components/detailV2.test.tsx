import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import type { EvidenceRef } from "../api/contract";
import { InspectorApiError, type InspectorApi, type PayloadResponse } from "../api/inspector";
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
  makePayloadDescriptor,
  makeRelation,
  makeRun,
  makeSnapshot,
} from "../test/factories";
import { EvidencePanel } from "./EvidencePanel";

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

const UNTIMED = {
  start_at: null,
  end_at: null,
  duration_ms: null,
  basis: "unknown" as const,
  start_evidence: null,
  end_evidence: null,
};

function buildTrace(): TraceState {
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: 5,
      run: makeRun({
        execution_state: "completed",
        ended_at: iso(5000),
        last_durable_sequence: 5,
        state_version: 5,
      }),
      events: [
        makeEvent(1, { event_type: "run.started" }),
        makeEvent(2, {
          event_type: "model.started",
          ids: { model_call_id: "mc_main", step_id: "step_1" },
        }),
        makeEvent(3, {
          event_type: "tool.intent",
          ids: { invocation_id: "inv_3", step_id: "step_1" },
          data: { tool_name: "write_file" },
        }),
        makeEvent(4, {
          event_type: "tool.failed",
          ids: { invocation_id: "inv_3", step_id: "step_1" },
          data: { error_category: "permission_denied", latency_ms: 800 },
        }),
        makeEvent(5, { event_type: "run.completed", ids: { step_id: "step_1" } }),
      ],
      operations: [
        makeOperation("op_run", {
          kind: "run",
          execution_state: "completed",
          evidence: [ev(1)],
        }),
        makeOperation("op_model", {
          ids: {
            model_call_id: "mc_main",
            step_id: "step_1",
            context_snapshot_ref: "snap_model_1",
            context_snapshot_hash: "sha256:model1",
            parent_operation_id: "op_run",
          },
          execution_state: "completed",
          evidence: [ev(2)],
          timing: {
            start_at: iso(1000),
            end_at: iso(2500),
            duration_ms: 1500,
            basis: "committed_lifecycle",
            start_evidence: ev(2),
            end_evidence: null,
          },
          facts: { finish_reason: "tool_calls" },
          payload_slots: [
            makePayloadDescriptor("slot:mc_main:request", {
              operation_id: "op_model",
              kind: "model_request",
            }),
            makePayloadDescriptor("slot:mc_main:response", {
              operation_id: "op_model",
              kind: "model_response",
              quality: { redacted: true, truncated: true },
            }),
          ],
        }),
        makeOperation("op_context", {
          kind: "context",
          execution_state: "completed",
          ids: {
            step_id: "step_1",
            context_snapshot_ref: "snap_char_1",
            context_snapshot_hash: "sha256:abc123",
          },
          evidence: [ev(2)],
          timing: UNTIMED,
          facts: { budget_tokens: 32000, source: "memory" },
          payload_slots: ["slot:ctx:snapshot"],
        }),
        makeOperation("op_context_bare", {
          kind: "context",
          execution_state: "completed",
          ids: { step_id: "step_1" },
          evidence: [ev(2)],
          timing: UNTIMED,
        }),
        makeOperation("op_tool", {
          kind: "tool",
          execution_state: "failed",
          safe_code: "permission_denied",
          facts: { tool: "write_file", attempt: 1 },
          ids: { invocation_id: "inv_3", step_id: "step_1" },
          evidence: [ev(4)],
          timing: UNTIMED,
        }),
        makeOperation("op_tool_retry", {
          kind: "tool",
          execution_state: "completed",
          facts: { tool: "write_file", attempt: 2 },
          ids: { invocation_id: "inv_4", step_id: "step_1" },
          evidence: [ev(5)],
          timing: {
            start_at: iso(3000),
            end_at: iso(3600),
            duration_ms: 600,
            basis: "measured_boundary",
            start_evidence: ev(3),
            end_evidence: ev(5),
          },
        }),
        makeOperation("op_tool_named", {
          kind: "tool",
          execution_state: "completed",
          facts: { tool: "read_file" },
          ids: { capability_id: "tmdb.search", action_id: "read", invocation_id: "inv_9" },
          evidence: [ev(4)],
          timing: UNTIMED,
        }),
        makeOperation("op_approval", {
          kind: "approval_wait",
          execution_state: "resolved",
          evidence: [ev(4)],
          timing: UNTIMED,
        }),
      ],
      relations: [
        makeRelation("rel_contains", "op_run", "op_model", { kind: "contains", evidence: [ev(2)] }),
        makeRelation("rel_ctx", "op_model", "op_context", { kind: "context_input", evidence: [ev(2)] }),
        makeRelation("rel_exchange", "op_model", "op_tool", {
          kind: "exchange",
          message_phase: "request_handoff",
          evidence: [ev(3)],
        }),
        makeRelation("rel_derived", "op_run", "op_context", { kind: "contains", evidence: [] }),
      ],
      health: makeHealth({ through_sequence: 5, checked_at: iso(5000) }),
    }),
    BASE_MS + 6000,
  );
}

function stubApi(
  overrides: { fetchPayload?: InspectorApi["fetchPayload"] } = {},
): InspectorApi {
  return {
    fetchPayload:
      overrides.fetchPayload ??
      vi.fn(async (): Promise<PayloadResponse> => ({
        descriptor: makePayloadDescriptor("slot:test"),
        body: null,
      })),
  } as unknown as InspectorApi;
}

interface PanelOptions {
  trace?: TraceState;
  api?: InspectorApi;
  selection?: Selection | null;
  visibleThrough?: number;
  onSelect?: (selection: Selection) => void;
  onLocate?: (selection: Selection) => void;
}

function renderPanel(options: PanelOptions = {}) {
  const props = {
    trace: options.trace ?? buildTrace(),
    selection: options.selection === undefined ? { kind: "operation" as const, id: "op_model" } : options.selection,
    api: options.api ?? stubApi(),
    visibleThrough: options.visibleThrough ?? 5,
    onSelect: options.onSelect ?? (() => undefined),
    onLocate: options.onLocate ?? (() => undefined),
  };
  const view = render(<EvidencePanel {...props} />);
  return {
    ...view,
    rerenderPanel(selection: Selection | null) {
      view.rerender(<EvidencePanel {...props} selection={selection} />);
    },
  };
}

describe("EvidencePanel operation detail", () => {
  it("renders the operation tabs and explicit unknown timing for an untimed operation", () => {
    const { rerenderPanel } = renderPanel();
    expect(screen.getByTestId("operation-detail")).toBeTruthy();
    for (const name of ["Overview", "Input", "Output", "Error", "Evidence"]) {
      expect(screen.getByRole("tab", { name })).toBeTruthy();
    }
    expect(screen.getByTestId("timing-duration").textContent).toBe("1.50 s");
    expect(screen.getByText("Call id")).toBeTruthy();
    expect(screen.getByTestId("timing-duration")).toBeTruthy();

    rerenderPanel({ kind: "operation", id: "op_context" });
    expect(screen.getByTestId("timing-duration").textContent).toBe("unknown");
    expect(screen.getByTestId("timing-basis").textContent).toBe("未知");
    const rows = screen.getByTestId("timing-duration").parentElement?.parentElement;
    expect(rows?.textContent).toContain("not recorded");
  });

  it("names a tool by capability and action in the header and overview", () => {
    renderPanel({ selection: { kind: "operation", id: "op_tool_named" } });

    const detail = screen.getByTestId("operation-detail");
    expect(detail.querySelector("h2")?.textContent).toContain("tmdb.search · read");
    expect(screen.getByTestId("detail-tool-name").textContent).toContain("tmdb.search · read");
  });

  it("locates the selected operation through the cross-view callback", () => {
    const onLocate = vi.fn();
    renderPanel({ onLocate });
    fireEvent.click(screen.getByTestId("detail-locate"));
    expect(onLocate).toHaveBeenCalledWith({ kind: "operation", id: "op_model" });
  });

  it("locates a durable evidence reference to its journal event", () => {
    const onLocate = vi.fn();
    renderPanel({ onLocate, selection: { kind: "operation", id: "op_context" } });
    fireEvent.click(screen.getByRole("button", { name: /Locate evidence event ev_002 @seq 2/ }));
    expect(onLocate).toHaveBeenCalledWith({ kind: "event", id: "ev_002" });
  });

  it("shows safe error facts and the real retry link for a failed tool operation", () => {
    const onSelect = vi.fn();
    const { rerenderPanel } = renderPanel({ onSelect, selection: { kind: "operation", id: "op_tool" } });
    fireEvent.click(screen.getByRole("tab", { name: "Error" }));
    expect(screen.getByTestId("error-safe-code").textContent).toBe("permission_denied");
    expect(screen.getByTestId("error-facts").textContent).toContain("write_file");

    rerenderPanel({ kind: "operation", id: "op_tool_retry" });
    expect(screen.getByTestId("operation-retry")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Inspect previous attempt/ }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_tool" });
  });

  it("loads operation input payloads lazily when the Input tab is opened", async () => {
    const fetchPayload = vi.fn(
      async (_sessionId: string, _runId: string, slotId: string): Promise<PayloadResponse> => ({
        descriptor: makePayloadDescriptor(slotId, { operation_id: "op_model" }),
        body: { encoding: "utf-8", content: JSON.stringify({ model: "main", slot: slotId }) },
      }),
    );
    renderPanel({ api: stubApi({ fetchPayload }) });
    expect(fetchPayload).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("tab", { name: "Input" }));
    await screen.findAllByTestId("payload-json-tree");
    expect(fetchPayload).toHaveBeenCalledTimes(1);
    expect(fetchPayload).toHaveBeenCalledWith(
      SESSION_ID,
      RUN_ID,
      "slot:mc_main:request",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(screen.getByTestId("payload-badge-redacted")).toBeTruthy();
    expect(screen.getByTestId("payload-json-tree").textContent).toContain("main");
  });

  it("shows an explicit missing state when the selected operation is outside the visible prefix", () => {
    const onLocate = vi.fn();
    renderPanel({ onLocate, selection: { kind: "operation", id: "op_missing" } });
    expect(screen.getByTestId("detail-missing")).toBeTruthy();
    expect(screen.getByTestId("detail-empty").textContent).toContain("op_missing");
    fireEvent.click(screen.getByTestId("detail-locate"));
    expect(onLocate).toHaveBeenCalledWith({ kind: "operation", id: "op_missing" });
  });
});

describe("EvidencePanel context inspection", () => {
  it("renders the context snapshot identity and all recorded facts", async () => {
    const fetchPayload = vi.fn(
      async (_sessionId: string, _runId: string, slotId: string): Promise<PayloadResponse> => ({
        descriptor: makePayloadDescriptor(slotId, {
          kind: "context_fragment",
          operation_id: "op_context",
        }),
        body: { encoding: "utf-8", content: JSON.stringify({ fragment: "context" }) },
      }),
    );
    renderPanel({ api: stubApi({ fetchPayload }), selection: { kind: "operation", id: "op_context" } });
    fireEvent.click(screen.getByRole("tab", { name: "Input" }));

    const contextFacts = screen.getByTestId("context-facts");
    expect(contextFacts.textContent).toContain("Context snapshot ref");
    expect(contextFacts.textContent).toContain("snap_char_1");
    expect(contextFacts.textContent).toContain("Context snapshot hash");
    expect(contextFacts.textContent).toContain("sha256:abc123");
    expect(contextFacts.textContent).toContain("budget_tokens");
    expect(contextFacts.textContent).toContain("32000");
    expect(contextFacts.textContent).toContain("source");
    expect(screen.queryByTestId("context-facts-empty")).toBeNull();
    expect(await screen.findByTestId("payload-panel")).toBeTruthy();
  });

  it("keeps the honest not-recorded note when only the snapshot identity exists", () => {
    renderPanel({ selection: { kind: "operation", id: "op_context_bare" } });
    fireEvent.click(screen.getByRole("tab", { name: "Input" }));
    expect(screen.getByTestId("context-facts-empty").textContent).toContain("not recorded");
  });

  it("renders string payload slots without a descriptor as an explicit fallback group", async () => {
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => {
      throw new InspectorApiError("payload capture expired", 410, "capture_expired");
    });
    renderPanel({
      api: stubApi({ fetchPayload }),
      selection: { kind: "operation", id: "op_context" },
    });
    fireEvent.click(screen.getByRole("tab", { name: "Input" }));

    const fallback = screen.getByTestId("payload-slots-without-descriptor");
    expect(fallback.textContent).toContain("Payload slots without descriptor");
    expect(fallback.textContent).toContain("slot:ctx:snapshot");
    const unavailable = await screen.findByTestId("payload-unavailable");
    expect(unavailable.textContent).toContain("Capture expired");
    expect(screen.queryByTestId("payload-error")).toBeNull();
  });

  it("groups descriptor-backed payload slots by kind and boundary", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("tab", { name: "Input" }));
    const panel = screen.getByTestId("operation-detail");
    expect(panel.textContent).toContain("Model input");
    expect(panel.textContent).toContain("Source: provider_adapter");
  });

  it("renders context snapshot ids and bounded unknown ids in the overview", () => {
    renderPanel();
    const panel = screen.getByTestId("operation-detail");
    expect(panel.textContent).toContain("Context snapshot ref");
    expect(panel.textContent).toContain("snap_model_1");
    expect(panel.textContent).toContain("Context snapshot hash");
    expect(panel.textContent).toContain("sha256:model1");
    expect(panel.textContent).toContain("parent_operation_id");
  });
});

describe("EvidencePanel relation and interaction detail", () => {
  it("renders relation category, basis badge and selectable endpoints", () => {
    const onSelect = vi.fn();
    const { rerenderPanel } = renderPanel({
      onSelect,
      selection: { kind: "relation", id: "rel_contains" },
    });
    expect(screen.getByTestId("relation-category").textContent).toContain("control_flow");
    expect(screen.getByTestId("relation-basis").textContent).toBe("observed");
    expect(screen.getByTestId("relation-message-phase").textContent).toBe("not a message relation");
    fireEvent.click(screen.getByRole("button", { name: "op_model" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_model" });

    rerenderPanel({ kind: "relation", id: "rel_derived" });
    expect(screen.getByTestId("relation-basis").textContent).toBe("derived");
    expect(screen.getByTestId("evidence-empty")).toBeTruthy();
  });

  it("renders the request/return direction and derived-or-observed basis of an interaction", () => {
    const onSelect = vi.fn();
    renderPanel({ onSelect, selection: { kind: "interaction", id: "interaction:op_model" } });
    expect(screen.getByTestId("interaction-detail")).toBeTruthy();
    expect(screen.getByTestId("interaction-basis").textContent).toBe("observed");
    expect(screen.getByTestId("interaction-request").textContent).toContain("rel_exchange");
    expect(screen.getByTestId("interaction-direction").textContent).toContain(
      "request/return partially observed",
    );
    fireEvent.click(screen.getByRole("button", { name: "op_model" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_model" });
  });

  it("renders an explicit missing state for an interaction with no model operation", () => {
    renderPanel({ selection: { kind: "interaction", id: "interaction:op_absent" } });
    expect(screen.getByTestId("detail-missing")).toBeTruthy();
  });
});

describe("EvidencePanel event detail", () => {
  it("renders the safe event JSON as received without inventing fields", () => {
    renderPanel({ selection: { kind: "event", id: "ev_004" } });
    expect(screen.getByTestId("event-detail")).toBeTruthy();
    expect(screen.getByTestId("event-sequence").textContent).toBe("4");
    expect(screen.getByTestId("event-type").textContent).toBe("tool.failed");
    const json = screen.getByTestId("event-safe-json").textContent ?? "";
    expect(json).toContain('"error_category": "permission_denied"');
    expect(json).toContain('"latency_ms": 800');
    expect(json).not.toContain("output_preview");
  });

  it("selects related operations from the event and locates the event", () => {
    const onSelect = vi.fn();
    const onLocate = vi.fn();
    renderPanel({ onSelect, onLocate, selection: { kind: "event", id: "ev_004" } });
    fireEvent.click(screen.getByRole("button", { name: "op_tool" }));
    expect(onSelect).toHaveBeenCalledWith({ kind: "operation", id: "op_tool" });

    const evidence = screen.getByTestId("evidence-list");
    fireEvent.click(within(evidence).getByRole("button", { name: /Locate evidence event ev_004 @seq 4/ }));
    expect(onLocate).toHaveBeenCalledWith({ kind: "event", id: "ev_004" });
  });
});

describe("EvidencePanel run and empty states", () => {
  it("renders the run overview from the projected summary", () => {
    renderPanel({ selection: { kind: "run", id: RUN_ID } });
    expect(screen.getByTestId("run-detail")).toBeTruthy();
    expect(screen.getByTestId("run-state").textContent).toBe("已完成");
    expect(screen.getByTestId("run-visible-through").textContent).toBe("5");
  });

  it("renders explicit empty states for no trace and no selection", () => {
    const { rerenderPanel } = renderPanel({ selection: null });
    expect(screen.getByTestId("detail-empty").textContent).toContain("Select a run");
    rerenderPanel(null);
    expect(screen.getByTestId("detail-empty")).toBeTruthy();

    const noTrace = stubApi();
    cleanup();
    render(
      <EvidencePanel
        trace={null}
        selection={null}
        api={noTrace}
        visibleThrough={0}
        onSelect={() => undefined}
        onLocate={() => undefined}
      />,
    );
    expect(screen.getByTestId("detail-empty").textContent).toContain("No run trace is loaded");
  });
});

function usageTrace(
  facts: Record<string, unknown>,
  options: { kind?: "model" | "tool"; operationId?: string } = {},
): TraceState {
  const kind = options.kind ?? "model";
  const operationId = options.operationId ?? "op_model";
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID),
    makeSnapshot({
      through_sequence: 1,
      run: makeRun({
        execution_state: "completed",
        ended_at: iso(1000),
        last_durable_sequence: 1,
        state_version: 1,
      }),
      events: [makeEvent(1, { event_type: "model.completed" })],
      operations: [
        makeOperation("op_run", { kind: "run", execution_state: "completed", evidence: [ev(1)] }),
        makeOperation(operationId, {
          kind,
          execution_state: "completed",
          facts,
          evidence: [ev(1)],
        }),
      ],
      relations: [],
      health: makeHealth({ through_sequence: 1, checked_at: iso(1000) }),
    }),
    BASE_MS + 2000,
  );
}

describe("EvidencePanel model usage", () => {
  it("renders the structured usage section for a model operation", () => {
    renderPanel({
      trace: usageTrace({
        usage: { input_tokens: 1000, output_tokens: 40, total_tokens: 1040 },
        first_token_latency_ms: 420,
      }),
    });
    expect(screen.getByTestId("model-usage")).toBeTruthy();
    expect(screen.getByTestId("usage-total").textContent).toBe("1040");
    expect(screen.getByTestId("usage-input").textContent).toBe("1000");
    expect(screen.getByTestId("usage-output").textContent).toBe("40");
    expect(screen.getByTestId("usage-first-token-latency").textContent).toBe("420 ms");
  });

  it("renders unknown counters as an em dash without inventing zeros", () => {
    renderPanel({
      trace: usageTrace({
        usage: { input_tokens: 1000, cache_read_tokens: 996 },
      }),
    });
    expect(screen.getByTestId("usage-total").textContent).toBe("—");
    expect(screen.getByTestId("usage-output").textContent).toBe("—");
    expect(screen.getByTestId("usage-reasoning").textContent).toBe("—");
    expect(screen.getByTestId("usage-cache-hit-rate").textContent).toBe("99.6%");
  });

  it("renders a real zero as 0 and never claims a hit rate without input", () => {
    renderPanel({
      trace: usageTrace({
        usage: { input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_miss_tokens: 0 },
      }),
    });
    expect(screen.getByTestId("usage-input").textContent).toBe("0");
    expect(screen.getByTestId("usage-output").textContent).toBe("0");
    expect(screen.getByTestId("usage-cache-read").textContent).toBe("0");
    expect(screen.getByTestId("usage-cache-hit-rate").textContent).toBe("—");
    expect(screen.getByTestId("usage-uncached-input").textContent).toBe("0");
  });

  it("shows an explicit uncached input and derived fallback", () => {
    renderPanel({
      trace: usageTrace({ usage: { input_tokens: 1000, cache_read_tokens: 900, cache_miss_tokens: 100 } }),
    });
    expect(screen.getByTestId("usage-uncached-input").textContent).toBe("100");

    cleanup();
    renderPanel({
      trace: usageTrace({ usage: { input_tokens: 1000, cache_read_tokens: 900 } }),
    });
    expect(screen.getByTestId("usage-uncached-input").textContent).toBe("100");
  });

  it("renders the whitelisted raw provider usage counters", () => {
    renderPanel({
      trace: usageTrace({
        usage: { input_tokens: 1200, total_tokens: 1240 },
        provider_usage: {
          prompt_tokens: 1200,
          "prompt_tokens_details.cached_tokens": 996,
          "completion_tokens_details.reasoning_tokens": 12,
        },
      }),
    });
    expect(screen.getByText("Raw provider usage")).toBeTruthy();
    expect(screen.getByTestId("usage-provider-prompt_tokens").textContent).toBe("1200");
    expect(screen.getByTestId("usage-provider-prompt_tokens_details.cached_tokens").textContent).toBe(
      "996",
    );
    expect(screen.queryByTestId("usage-provider-note")).toBeNull();
  });

  it("keeps the usage section out of non-model operations", () => {
    renderPanel({ selection: { kind: "operation", id: "op_tool" } });
    expect(screen.queryByTestId("model-usage")).toBeNull();

    cleanup();
    renderPanel({ selection: { kind: "operation", id: "op_context" } });
    expect(screen.queryByTestId("model-usage")).toBeNull();
  });
});
