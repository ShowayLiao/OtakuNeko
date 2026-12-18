import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthIssue } from "../api/contract";
import { applySnapshot, createTrace } from "../stores/traceReducer";
import { findHealthJumpTarget, scrollSelectionIntoView } from "./healthJump";
import {
  makeEvent,
  makeHealth,
  makeOperation,
  makeRelation,
  makeSnapshot,
  RUN_ID,
  SESSION_ID,
} from "../test/factories";

function jumpTrace() {
  return applySnapshot(
    createTrace(SESSION_ID, RUN_ID, 0),
    makeSnapshot({
      through_sequence: 6,
      events: [1, 2, 3, 4, 5, 6].map((sequence) => makeEvent(sequence)),
      operations: [
        makeOperation("op_run", {
          kind: "run",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_001", sequence: 1 }],
        }),
        makeOperation("op_tool", {
          kind: "tool",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_005", sequence: 5 }],
        }),
      ],
      relations: [
        makeRelation("rel_unresolved", "op_run", "op_tool", {
          kind: "caused",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_006", sequence: 6 }],
        }),
      ],
      health: makeHealth({ through_sequence: 6 }),
    }),
    0,
  );
}

describe("findHealthJumpTarget", () => {
  it("prefers the relation for unresolved_relation issues", () => {
    const issue: HealthIssue = {
      code: "unresolved_relation",
      severity: "warning",
      evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_006", sequence: 6 }],
      range: null,
    };
    expect(findHealthJumpTarget(jumpTrace(), issue)).toMatchObject({
      reason: "relation",
      selection: { kind: "relation", id: "rel_unresolved" },
    });
  });

  it("jumps to the operation whose evidence matches the issue", () => {
    const issue: HealthIssue = {
      code: "incomplete_operation",
      severity: "warning",
      evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_005", sequence: 5 }],
      range: null,
    };
    expect(findHealthJumpTarget(jumpTrace(), issue)).toMatchObject({
      reason: "operation",
      selection: { kind: "operation", id: "op_tool" },
    });
  });

  it("falls back to the first event inside the issue range", () => {
    const issue: HealthIssue = {
      code: "retained_history_partial",
      severity: "info",
      evidence: [],
      range: { from_sequence: 4, through_sequence: 6 },
    };
    expect(findHealthJumpTarget(jumpTrace(), issue)).toMatchObject({
      reason: "event",
      selection: { kind: "event", id: "ev_004" },
    });
  });

  it("falls back to the run when nothing more specific is known", () => {
    const issue: HealthIssue = {
      code: "observation_stale",
      severity: "info",
      evidence: [],
      range: null,
    };
    expect(findHealthJumpTarget(jumpTrace(), issue)).toEqual({
      reason: "run",
      selection: { kind: "run", id: RUN_ID },
    });
  });
});

describe("scrollSelectionIntoView", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("scrolls the selected projection card, but is safe with no selection", () => {
    scrollSelectionIntoView();
    const card = document.createElement("div");
    card.className = "is-selected";
    const scrollIntoView = vi.fn();
    card.scrollIntoView = scrollIntoView;
    document.body.appendChild(card);
    scrollSelectionIntoView();
    expect(scrollIntoView).toHaveBeenCalledWith({ block: "center" });
  });
});
