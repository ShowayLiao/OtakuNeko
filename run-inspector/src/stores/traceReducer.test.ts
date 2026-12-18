import { describe, expect, it } from "vitest";

import type { TraceEvent } from "../api/contract";
import {
  adjacentPlaybackSequence,
  applyEventBatch,
  applyEventFrame,
  applyEventsPage,
  applyHealthUpdate,
  applySnapshot,
  applySnapshotPage,
  applyWatermark,
  createTrace,
  edgePlaybackSequence,
  isTerminalRun,
  markReplay,
  markStale,
  prefixContainsSelection,
  projectPlaybackTrace,
  projectionsConflict,
  setPlaybackThrough,
  upsertOperations,
  withPhase,
} from "./traceReducer";
import {
  iso,
  makeEvent,
  makeHealth,
  makeOperation,
  makeRelation,
  makeRun,
  makeSnapshot,
  RUN_ID,
  SESSION_ID,
} from "../test/factories";

function traceWith(events: TraceEvent[]) {
  const trace = createTrace(SESSION_ID, RUN_ID, 0);
  return applyEventBatch(trace, events).trace;
}

describe("createTrace", () => {
  it("starts empty in the loading phase", () => {
    const trace = createTrace(SESSION_ID, RUN_ID, 0);
    expect(trace.phase).toBe("loading");
    expect(trace.throughSequence).toBe(0);
    expect(trace.confirmedThrough).toBe(0);
    expect(trace.events).toEqual([]);
    expect(trace.run).toBeNull();
    expect(trace.frozenAtMs).toBeNull();
  });
});

describe("applyEventBatch", () => {
  it("applies contiguous events and advances through_sequence", () => {
    const result = applyEventBatch(
      createTrace(SESSION_ID, RUN_ID, 0),
      [makeEvent(1), makeEvent(2)],
    );
    expect(result.applied).toBe(2);
    expect(result.buffered).toBe(0);
    expect(result.trace.throughSequence).toBe(2);
    expect(result.trace.events.map((event) => event.sequence)).toEqual([1, 2]);
  });

  it("is idempotent for (run_id, sequence, event_id)", () => {
    const first = applyEventBatch(createTrace(SESSION_ID, RUN_ID, 0), [
      makeEvent(1),
      makeEvent(2),
    ]);
    const second = applyEventBatch(first.trace, [makeEvent(1), makeEvent(2)]);
    expect(second.applied).toBe(0);
    expect(second.conflict).toBe(false);
    expect(second.trace.events).toHaveLength(2);
    expect(second.trace.throughSequence).toBe(2);
    expect(second.trace.events).toBe(first.trace.events);
  });

  it("buffers events beyond a gap and scans the buffer after it closes", () => {
    const first = applyEventBatch(createTrace(SESSION_ID, RUN_ID, 0), [makeEvent(1)]);
    const gap = applyEventBatch(first.trace, [makeEvent(3)]);
    expect(gap.applied).toBe(0);
    expect(gap.buffered).toBe(1);
    expect(gap.trace.throughSequence).toBe(1);
    expect(gap.trace.buffered).toHaveLength(1);

    const closed = applyEventBatch(gap.trace, [makeEvent(2)]);
    expect(closed.applied).toBe(2); // seq 2 plus the buffered seq 3
    expect(closed.trace.buffered).toHaveLength(0);
    expect(closed.trace.throughSequence).toBe(3);
    expect(closed.trace.events.map((event) => event.sequence)).toEqual([1, 2, 3]);
  });

  it("flags a conflicting duplicate instead of silently merging", () => {
    const first = applyEventBatch(createTrace(SESSION_ID, RUN_ID, 0), [
      makeEvent(1, { event_id: "ev_a" }),
    ]);
    const conflicting = applyEventBatch(first.trace, [
      makeEvent(1, { event_id: "ev_b" }),
    ]);
    expect(conflicting.conflict).toBe(true);
    expect(conflicting.trace.conflict).toBe(true);
    expect(conflicting.trace.throughSequence).toBe(1);
    expect(conflicting.trace.events).toHaveLength(1);
  });

  it("ignores events from another run", () => {
    const result = applyEventBatch(createTrace(SESSION_ID, RUN_ID, 0), [
      makeEvent(1, { run_id: "run_other" }),
    ]);
    expect(result.applied).toBe(0);
    expect(result.trace.throughSequence).toBe(0);
  });

  it("sorts an out-of-order batch deterministically", () => {
    const result = applyEventBatch(createTrace(SESSION_ID, RUN_ID, 0), [
      makeEvent(2),
      makeEvent(1, { event_id: "ev_b" }),
    ]);
    // seq 1 has ev_b; seq 2 has ev_002. Both are fresh -> contiguous.
    expect(result.trace.throughSequence).toBe(2);
    expect(result.trace.events.map((event) => event.event_id)).toEqual(["ev_b", "ev_002"]);
  });
});

describe("applySnapshot", () => {
  it("hydrates the initial fragment and opens catching_up", () => {
    const snapshot = makeSnapshot({
      through_sequence: 3,
      events: [makeEvent(1), makeEvent(2), makeEvent(3)],
      health: makeHealth({ through_sequence: 3 }),
    });
    const trace = applySnapshot(createTrace(SESSION_ID, RUN_ID, 0), snapshot, 5000);
    expect(trace.phase).toBe("catching_up");
    expect(trace.throughSequence).toBe(3);
    expect(trace.confirmedThrough).toBe(3);
    expect(trace.events).toHaveLength(3);
    expect(trace.operations.map((op) => op.operation_id)).toEqual(["op_run"]);
    expect(trace.lastEventId).toBe(`v1.${RUN_ID}.3`);
    expect(trace.lastUpdatedAtMs).toBe(5000);
  });

  it("accepts an opaque string resume cursor", () => {
    const trace = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({ through_sequence: 2, resume_cursor: "opaque-cursor" }),
      1000,
    );
    expect(trace.lastEventId).toBe("opaque-cursor");
  });

  it("keeps the contiguous frontier per page instead of jumping to the watermark", () => {
    const first = makeSnapshot({
      through_sequence: 5,
      events: [makeEvent(1), makeEvent(2)],
      next_page_token: "page-2",
      health: makeHealth({ through_sequence: 5 }),
    });
    const trace = applySnapshot(createTrace(SESSION_ID, RUN_ID, 0), first, 1000);
    // The watermark covers the authorized prefix; only two events are loaded yet.
    expect(trace.throughSequence).toBe(2);
    expect(trace.confirmedThrough).toBe(5);
    expect(trace.pageToken).toBe("page-2");

    const second = applySnapshotPage(
      trace,
      makeSnapshot({
        through_sequence: 5,
        events: [makeEvent(3), makeEvent(4), makeEvent(5)],
        next_page_token: null,
        health: makeHealth({ through_sequence: 5 }),
      }),
      2000,
    );
    expect(second.events.map((event) => event.sequence)).toEqual([1, 2, 3, 4, 5]);
    expect(second.throughSequence).toBe(5);
    expect(second.confirmedThrough).toBe(5);
    expect(second.pageToken).toBeNull();
    // Historical pages are not conflicts: they fill the durable history.
    expect(second.conflict).toBe(false);
  });

  it("does not let a later page lower the contiguous frontier", () => {
    const first = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({ through_sequence: 3, events: [makeEvent(1), makeEvent(2), makeEvent(3)] }),
      1000,
    );
    const later = applySnapshotPage(
      first,
      makeSnapshot({ through_sequence: 3, events: [makeEvent(2), makeEvent(3)], next_page_token: null }),
      2000,
    );
    expect(later.throughSequence).toBe(3);
    expect(later.conflict).toBe(false);
  });

  it("applies follow-up event frames without duplicating snapshot events", () => {
    const trace = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({ through_sequence: 2, events: [makeEvent(1), makeEvent(2)] }),
      1000,
    );
    const live = applyEventFrame(
      trace,
      { event: makeEvent(3), cursor: `v1.${RUN_ID}.3` },
      2000,
    );
    expect(live.throughSequence).toBe(3);
    // Events arriving on the live subscription keep catching_up until the
    // watermark confirms the client has caught up with the durable log.
    expect(live.phase).toBe("catching_up");
    const confirmed = applyWatermark(
      live,
      {
        type: "watermark",
        run: makeRun({ last_durable_sequence: 3 }),
        through_sequence: 3,
        checked_at: iso(3000),
        terminal: false,
      },
      3500,
    );
    expect(confirmed.phase).toBe("live");
    const duplicate = applyEventFrame(
      confirmed,
      { event: makeEvent(2), cursor: `v1.${RUN_ID}.2` },
      3000,
    );
    expect(duplicate.events).toHaveLength(3);
  });

  it("does not advance the resume position from streamed frames", () => {
    const trace = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({ through_sequence: 2, events: [makeEvent(1), makeEvent(2)] }),
      1000,
    );
    expect(trace.lastEventId).toBe(`v1.${RUN_ID}.2`);
    const advanced = applyEventFrame(
      trace,
      { event: makeEvent(3), cursor: `v1.${RUN_ID}.3` },
      2000,
    );
    // A frame cursor may refer to an event that is only buffered (or that the
    // server replays later), so it cannot become the reconnect position.
    expect(advanced.lastEventId).toBe(`v1.${RUN_ID}.2`);
    expect(advanced.throughSequence).toBe(3);
  });

  it("keeps a gap buffered until the missing page arrives", () => {
    const trace = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({ through_sequence: 1 }),
      1000,
    );
    const gap = applyEventFrame(
      trace,
      { event: makeEvent(3), cursor: null },
      2000,
    );
    expect(gap.buffered).toHaveLength(1);
    expect(gap.throughSequence).toBe(1);
    const filled = applyEventsPage(
      gap,
      { events: [makeEvent(2)], through_sequence: 3 },
      3000,
    );
    expect(filled.throughSequence).toBe(3);
    expect(filled.buffered).toHaveLength(0);
  });
});

describe("applyWatermark", () => {
  it("moves confirmed_through but never through_sequence", () => {
    const trace = traceWith([makeEvent(1)]);
    const marked = applyWatermark(
      trace,
      {
        type: "watermark",
        run: makeRun({ last_durable_sequence: 3, execution_state: "running" }),
        through_sequence: 3,
        checked_at: iso(3000),
        terminal: false,
      },
      4000,
    );
    expect(marked.confirmedThrough).toBe(3);
    expect(marked.throughSequence).toBe(1);
    // The confirmed watermark is ahead of the contiguous prefix: the client is
    // catching up, not live.
    expect(marked.phase).toBe("catching_up");
    expect(marked.frozenAtMs).toBeNull();
  });

  it("keeps buffered events until the catch-up page closes the gap", () => {
    const trace = applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({ through_sequence: 1 }),
      1000,
    );
    const ahead = applyEventFrame(trace, { event: makeEvent(3), cursor: `v1.${RUN_ID}.3` }, 2000);
    expect(ahead.buffered.map((event) => event.sequence)).toEqual([3]);

    const marked = applyWatermark(
      ahead,
      {
        type: "watermark",
        run: makeRun({ last_durable_sequence: 3 }),
        through_sequence: 3,
        checked_at: iso(3000),
        terminal: false,
      },
      3500,
    );
    // Durable history that arrived ahead of the gap is not a loss: it must be
    // retained until the missing range is fetched.
    expect(marked.buffered.map((event) => event.sequence)).toEqual([3]);
    expect(marked.throughSequence).toBe(1);
    expect(marked.phase).toBe("catching_up");

    const filled = applyEventsPage(marked, { events: [makeEvent(2)], through_sequence: 3 }, 4000);
    expect(filled.buffered).toHaveLength(0);
    expect(filled.throughSequence).toBe(3);
    const live = applyWatermark(
      filled,
      {
        type: "watermark",
        run: makeRun({ last_durable_sequence: 3 }),
        through_sequence: 3,
        checked_at: iso(4000),
        terminal: false,
      },
      4500,
    );
    expect(live.phase).toBe("live");
  });

  it("freezes terminal runs at the watermark time (replay)", () => {
    const trace = traceWith([makeEvent(1)]);
    const done = applyWatermark(
      trace,
      {
        type: "watermark",
        run: makeRun({
          last_durable_sequence: 1,
          execution_state: "completed",
          ended_at: iso(1500),
        }),
        through_sequence: 1,
        checked_at: iso(2000),
        terminal: true,
      },
      9000,
    );
    expect(done.phase).toBe("replay");
    expect(done.frozenAtMs).toBe(Date.parse(iso(2000)));
    expect(done.run?.execution_state).toBe("completed");
  });

  it("ignores a state_version regression on the run summary", () => {
    const snapshot = makeSnapshot({ through_sequence: 1 });
    const trace = applySnapshot(createTrace(SESSION_ID, RUN_ID, 0), snapshot, 1000);
    const marked = applyWatermark(
      trace,
      {
        type: "watermark",
        run: makeRun({ state_version: 0 }),
        through_sequence: 1,
        checked_at: iso(1000),
        terminal: false,
      },
      2000,
    );
    expect(marked.run?.state_version).toBe(1);
  });
});

describe("upserts and projections", () => {
  it("keeps array identity when an upsert changes nothing", () => {
    const operation = makeOperation("op_model_1");
    const first = upsertOperations([], [operation]);
    const second = upsertOperations(first, [{ ...operation }]);
    expect(second).toBe(first);
  });

  it("detects conflicting projections for the same operation_id", () => {
    const current = [makeOperation("op_model_1", { kind: "model" })];
    expect(
      projectionsConflict(current, [], [makeOperation("op_model_1", { kind: "tool" })], []),
    ).toBe(true);
    expect(
      projectionsConflict(current, [], [makeOperation("op_model_2", { kind: "tool" })], []),
    ).toBe(false);
  });

  it("upserts relations idempotently", () => {
    const relation = makeRelation("rel_1", "op_run", "op_model_1");
    const trace = applyEventsPage(
      createTrace(SESSION_ID, RUN_ID, 0),
      {
        events: [makeEvent(1)],
        relation_upserts: [relation],
        operation_upserts: [makeOperation("op_run", { kind: "run" })],
        through_sequence: 1,
      },
      1000,
    );
    const again = applyEventsPage(
      trace,
      {
        events: [makeEvent(1)],
        relation_upserts: [relation],
        through_sequence: 1,
      },
      2000,
    );
    expect(again.relations).toHaveLength(1);
    expect(again.relations).toBe(trace.relations);
    expect(again.operations).toBe(trace.operations);
  });
});

describe("markStale", () => {
  it("freezes open intervals at the last observed timestamp", () => {
    const trace = traceWith([makeEvent(1)]);
    const live = withPhase(trace, "live", 5000);
    const stale = markStale(live);
    expect(stale.phase).toBe("stale");
    expect(stale.frozenAtMs).toBe(5000);
    expect(markStale(stale)).toBe(stale);
  });
});

describe("isTerminalRun", () => {
  it("recognizes Journal terminal execution states", () => {
    expect(isTerminalRun(null)).toBe(false);
    expect(isTerminalRun(makeRun({ execution_state: "running" }))).toBe(false);
    expect(isTerminalRun(makeRun({ execution_state: "queued" }))).toBe(false);
    expect(isTerminalRun(makeRun({ execution_state: "waiting_approval" }))).toBe(false);
    expect(isTerminalRun(makeRun({ execution_state: "succeeded" }))).toBe(true);
    expect(isTerminalRun(makeRun({ execution_state: "timed_out" }))).toBe(true);
    expect(isTerminalRun(makeRun({ execution_state: "completed" }))).toBe(true);
    expect(isTerminalRun(makeRun({ execution_state: "failed" }))).toBe(true);
    expect(isTerminalRun(makeRun({ execution_state: "cancelled" }))).toBe(true);
    expect(isTerminalRun(makeRun({ execution_state: "interrupted" }))).toBe(true);
  });
});

describe("playback prefix", () => {
  function replayTrace() {
    return applySnapshot(
      createTrace(SESSION_ID, RUN_ID, 0),
      makeSnapshot({
        through_sequence: 4,
        events: [makeEvent(1), makeEvent(2), makeEvent(3), makeEvent(4)],
        operations: [
          makeOperation("op_run", { kind: "run" }),
          makeOperation("op_late", {
            evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_004", sequence: 4 }],
          }),
        ],
        relations: [
          makeRelation("rel_late", "op_run", "op_late", {
            evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_003", sequence: 3 }],
          }),
        ],
        health: makeHealth({ through_sequence: 4 }),
      }),
      1000,
    );
  }

  it("clamps the frozen prefix to the observed range", () => {
    const trace = replayTrace();
    expect(setPlaybackThrough(trace, 2).playbackThrough).toBe(2);
    expect(setPlaybackThrough(trace, 999).playbackThrough).toBe(4);
    expect(setPlaybackThrough(trace, 0).playbackThrough).toBe(1);
    expect(setPlaybackThrough(trace, null).playbackThrough).toBeNull();
  });

  it("projects only events and projections inside the prefix without mutating ingestion", () => {
    const frozen = setPlaybackThrough(replayTrace(), 2);
    const visible = projectPlaybackTrace(frozen);
    expect(visible.events.map((event) => event.sequence)).toEqual([1, 2]);
    expect(visible.operations.map((operation) => operation.operation_id)).toEqual(["op_run"]);
    expect(visible.relations).toEqual([]);
    expect(frozen.events).toHaveLength(4);
    expect(frozen.throughSequence).toBe(4);
    expect(frozen.playbackThrough).toBe(2);
  });

  it("steps through durable events and jumps to the edges", () => {
    const trace = setPlaybackThrough(replayTrace(), 2);
    expect(adjacentPlaybackSequence(trace, 1)).toBe(3);
    expect(adjacentPlaybackSequence(trace, -1)).toBe(1);
    expect(edgePlaybackSequence(trace, "first")).toBe(1);
    expect(edgePlaybackSequence(trace, "last")).toBe(4);
  });

  it("raises the confirmed watermark and freezes terminal observation", () => {
    const updated = applyHealthUpdate(
      replayTrace(),
      makeHealth({ through_sequence: 6, checked_at: iso(6000) }),
      9000,
    );
    expect(updated.confirmedThrough).toBe(6);
    expect(updated.health?.through_sequence).toBe(6);
    const frozen = markReplay(updated, 5000, 9000);
    expect(frozen.phase).toBe("replay");
    expect(frozen.frozenAtMs).toBe(5000);
  });
});

describe("V2-2 frozen prefix hides everything it cannot prove", () => {
  function frozenTrace() {
    const snapshot = makeSnapshot({
      through_sequence: 3,
      events: [makeEvent(1), makeEvent(2), makeEvent(3)],
      operations: [
        makeOperation("op_visible", {
          kind: "tool",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_001", sequence: 1 }],
          payload_slots: ["slot:op_visible:result"],
          timing: {
            start_at: iso(1000),
            end_at: iso(1500),
            duration_ms: 500,
            basis: "measured_boundary",
            start_evidence: {
              source: "journal_event",
              run_id: RUN_ID,
              event_id: "ev_001",
              sequence: 1,
            },
            end_evidence: {
              source: "journal_event",
              run_id: RUN_ID,
              event_id: "ev_002",
              sequence: 2,
            },
          },
        }),
        makeOperation("op_future", {
          kind: "tool",
          execution_state: "completed",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_003", sequence: 3 }],
          timing: {
            start_at: iso(2000),
            end_at: iso(2600),
            duration_ms: 600,
            basis: "measured_boundary",
            start_evidence: {
              source: "journal_event",
              run_id: RUN_ID,
              event_id: "ev_003",
              sequence: 3,
            },
            end_evidence: {
              source: "journal_event",
              run_id: RUN_ID,
              event_id: "ev_003",
              sequence: 3,
            },
          },
          payload_slots: ["slot:op_future:result"],
        }),
      ],
      relations: [
        makeRelation("rel_visible", "op_visible", "op_future", {
          kind: "caused",
          evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_003", sequence: 3 }],
        }),
      ],
      health: makeHealth({
        through_sequence: 3,
        checked_at: iso(3000),
        issues: [
          {
            code: "unsupported_event",
            severity: "info",
            evidence: [],
            range: { from_sequence: 1, through_sequence: 1 },
          },
          {
            code: "unresolved_relation",
            severity: "warning",
            evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_003", sequence: 3 }],
            range: { from_sequence: 3, through_sequence: 3 },
          },
        ],
      }),
    });
    return setPlaybackThrough(applySnapshot(createTrace(SESSION_ID, RUN_ID, 0), snapshot, 3000), 1);
  }

  it("projects only facts with sequence <= playbackThrough", () => {
    const frozen = frozenTrace();
    const visible = projectPlaybackTrace(frozen);
    expect(visible.events.map((event) => event.sequence)).toEqual([1]);
    expect(visible.operations.map((operation) => operation.operation_id)).toEqual(["op_visible"]);
    expect(visible.relations).toEqual([]);
    expect(visible.health?.issues.map((issue) => issue.code)).toEqual(["unsupported_event"]);
    expect(visible.health?.through_sequence).toBe(1);
  });

  it("does not claim a terminal endpoint that lies beyond the prefix", () => {
    const visible = projectPlaybackTrace(frozenTrace());
    const operation = visible.operations.find((item) => item.operation_id === "op_visible");
    expect(operation?.execution_state).toBe("started");
    expect(operation?.timing.end_at).toBeNull();
    expect(operation?.timing.duration_ms).toBeNull();
    expect(operation?.timing.end_evidence).toBeNull();
  });

  it("answers whether a selection is provable in the frozen prefix", () => {
    const frozen = frozenTrace();
    expect(prefixContainsSelection(frozen, { kind: "event", id: "ev_001" })).toBe(true);
    expect(prefixContainsSelection(frozen, { kind: "event", id: "ev_003" })).toBe(false);
    expect(prefixContainsSelection(frozen, { kind: "operation", id: "op_visible" })).toBe(true);
    expect(prefixContainsSelection(frozen, { kind: "operation", id: "op_future" })).toBe(false);
    expect(prefixContainsSelection(frozen, { kind: "payload", id: "slot:op_visible:result" })).toBe(
      true,
    );
    expect(prefixContainsSelection(frozen, { kind: "payload", id: "slot:op_future:result" })).toBe(
      false,
    );
    expect(prefixContainsSelection(frozen, { kind: "run", id: RUN_ID })).toBe(true);
  });
});
