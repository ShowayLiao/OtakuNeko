import { describe, expect, it } from "vitest";

import type {
  EventsPage,
  EventSubscription,
  FetchEventsParams,
  FetchOptions,
  HealthReport,
  InspectorApi,
  PayloadResponse,
  RunListPage,
  SnapshotResponse,
  StreamFrame,
  StreamHandlers,
  SubscribeOptions,
  TraceExportResponse,
} from "../api/inspector";
import { InspectorNotFoundError } from "../api/inspector";
import { createInspectorStore, selectActiveTrace, traceKey } from "./inspectorStore";
import {
  BASE_MS,
  iso,
  makeCursor,
  makeEvent,
  makeHealth,
  makeOperation,
  makeRelation,
  makeRun,
  makeSnapshot,
  RUN_ID,
  SESSION_ID,
} from "../test/factories";

interface ScheduledTask {
  callback: () => void;
  delayMs: number;
  cancelled: boolean;
}

function manualScheduler() {
  const tasks: ScheduledTask[] = [];
  return {
    tasks,
    schedule(callback: () => void, delayMs: number): unknown {
      const task = { callback, delayMs, cancelled: false };
      tasks.push(task);
      return task;
    },
    cancel(handle: unknown): void {
      (handle as ScheduledTask).cancelled = true;
    },
    runNext(): void {
      const task = tasks.find((item) => !item.cancelled);
      if (!task) throw new Error("no scheduled task");
      task.cancelled = true;
      task.callback();
    },
    pending(): number {
      return tasks.filter((task) => !task.cancelled).length;
    },
  };
}

async function flush(): Promise<void> {
  for (let index = 0; index < 4; index += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

class ControlledApi implements InspectorApi {
  readonly mode = "fixture" as const;
  snapshotCalls: (string | null)[] = [];
  subscriptions: { options: SubscribeOptions; handlers: StreamHandlers }[] = [];
  closedSubscriptions = 0;
  eventsCalls: FetchEventsParams[] = [];
  payloadCalls = 0;
  healthCalls = 0;
  health = makeHealth({ through_sequence: 2 });
  eventsQueue: EventsPage[] = [];
  snapshotError: Error | null = null;
  healthError: Error | null = null;

  constructor(
    private readonly snapshot = makeSnapshot({
      through_sequence: 2,
      events: [makeEvent(1), makeEvent(2)],
      operations: [
        makeOperation("op_run", { kind: "run" }),
        makeOperation("op_model_1"),
      ],
      relations: [makeRelation("rel_1", "op_run", "op_model_1", { kind: "contains" })],
      health: makeHealth({ through_sequence: 2 }),
    }),
  ) {}

  async fetchRuns(_options?: FetchOptions): Promise<RunListPage> {
    return {
      schema_version: "1",
      runs: [
        makeRun({ run_id: RUN_ID, last_durable_sequence: 2 }),
        makeRun({ run_id: "run_done", execution_state: "completed" }),
      ],
      next_cursor: null,
    };
  }

  async fetchSnapshot(
    _sessionId: string,
    _runId: string,
    pageToken: string | null,
  ): Promise<SnapshotResponse> {
    this.snapshotCalls.push(pageToken);
    if (this.snapshotError) throw this.snapshotError;
    return this.snapshot;
  }

  async fetchEvents(
    _sessionId: string,
    _runId: string,
    params: FetchEventsParams = {},
  ): Promise<EventsPage> {
    this.eventsCalls.push(params);
    const next = this.eventsQueue.shift();
    if (!next) {
      return {
        schema_version: "1",
        events: [],
        operation_upserts: [],
        relation_upserts: [],
        through_sequence: params.through ?? 0,
        next_cursor: null,
        next_page_token: null,
      };
    }
    return next;
  }

  subscribeEvents(
    _sessionId: string,
    _runId: string,
    options: SubscribeOptions,
    handlers: StreamHandlers,
  ): EventSubscription {
    this.subscriptions.push({ options, handlers });
    return {
      close: () => {
        this.closedSubscriptions += 1;
      },
    };
  }

  async fetchPayload(): Promise<PayloadResponse> {
    this.payloadCalls += 1;
    return { descriptor: null, body: null } as unknown as PayloadResponse;
  }

  async fetchHealth(): Promise<HealthReport> {
    this.healthCalls += 1;
    if (this.healthError) throw this.healthError;
    return { schema_version: "1", health: this.health };
  }

  async exportTrace(): Promise<TraceExportResponse> {
    throw new Error("not used");
  }

  emit(frame: StreamFrame, subscriptionIndex = this.subscriptions.length - 1): void {
    this.subscriptions[subscriptionIndex]?.handlers.onFrame(frame);
  }
}

function createStore(api: ControlledApi, scheduler = manualScheduler(), nowRef = { value: BASE_MS }) {
  const store = createInspectorStore({
    api,
    now: () => nowRef.value,
    schedule: (callback, delayMs) => scheduler.schedule(callback, delayMs),
    cancel: (handle) => scheduler.cancel(handle),
    staleAfterMs: 60_000,
  });
  return { store, scheduler, nowRef };
}

describe("inspectorStore", () => {
  it("loads the run list and opens a run at the snapshot watermark", async () => {
    const api = new ControlledApi();
    const { store } = createStore(api);
    await store.getState().loadRuns();
    expect(store.getState().runs).toHaveLength(2);
    expect(store.getState().runsLoading).toBe(false);

    await store.getState().openRun(SESSION_ID, RUN_ID);
    const trace = selectActiveTrace(store.getState());
    if (!trace) throw new Error("trace not opened");
    expect(trace.phase).toBe("catching_up");
    expect(trace.throughSequence).toBe(2);
    expect(api.subscriptions).toHaveLength(1);
    expect(api.subscriptions[0].options.after).toBe(`v1.${RUN_ID}.2`);
    expect(store.getState().activeKey).toBe(traceKey(SESSION_ID, RUN_ID));
  });

  it("applies streamed events idempotently and moves to live after a watermark", async () => {
    const api = new ControlledApi();
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);

    api.emit({ type: "event", event: makeEvent(3), cursor: `v1.${RUN_ID}.3` });
    api.emit({ type: "event", event: makeEvent(3), cursor: `v1.${RUN_ID}.3` });
    let trace = selectActiveTrace(store.getState());
    expect(trace?.throughSequence).toBe(3);
    expect(trace?.events).toHaveLength(3);

    api.emit({
      type: "watermark",
      run: makeRun({ last_durable_sequence: 3 }),
      through_sequence: 3,
      checked_at: iso(3000),
      terminal: false,
    });
    trace = selectActiveTrace(store.getState());
    expect(trace?.phase).toBe("live");
    expect(trace?.confirmedThrough).toBe(3);
  });

  it("reconnects after a clean stream end without duplicating events", async () => {
    const api = new ControlledApi();
    const { store, scheduler } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    api.emit({ type: "event", event: makeEvent(3), cursor: `v1.${RUN_ID}.3` });
    api.emit({ type: "stream_end" });

    expect(scheduler.pending()).toBe(1);
    expect(selectActiveTrace(store.getState())?.phase).toBe("stale");
    scheduler.runNext();
    expect(api.subscriptions).toHaveLength(2);
    // Streamed frames never move the resume position: the reconnect replays
    // from the verified snapshot watermark so the server can re-deliver
    // anything the client only buffered.
    expect(api.subscriptions[1].options.after).toBe(`v1.${RUN_ID}.2`);

    api.emit({ type: "event", event: makeEvent(3), cursor: `v1.${RUN_ID}.3` });
    const trace = selectActiveTrace(store.getState());
    expect(trace?.events).toHaveLength(3);
    expect(trace?.throughSequence).toBe(3);
  });

  it("marks a quiet live trace stale after the stale window", async () => {
    const api = new ControlledApi();
    const nowRef = { value: BASE_MS + 1000 };
    const { store } = createStore(api, manualScheduler(), nowRef);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    api.emit({
      type: "watermark",
      run: makeRun({ last_durable_sequence: 2 }),
      through_sequence: 2,
      checked_at: iso(2000),
      terminal: false,
    });
    expect(selectActiveTrace(store.getState())?.phase).toBe("live");

    nowRef.value += 61_000;
    store.getState().checkStale();
    const trace = selectActiveTrace(store.getState());
    expect(trace?.phase).toBe("stale");
    expect(trace?.frozenAtMs).not.toBeNull();
    expect(trace?.frozenAtMs).toBeLessThanOrEqual(nowRef.value);
  });

  it("recovers from snapshot_required by refetching the snapshot", async () => {
    const api = new ControlledApi();
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    expect(api.snapshotCalls).toHaveLength(1);

    api.emit({ type: "event", event: makeEvent(3), cursor: `v1.${RUN_ID}.3` });
    api.emit({ type: "snapshot_required", reason: "gap" });
    await flush();

    expect(api.snapshotCalls.length).toBeGreaterThanOrEqual(2);
    expect(api.subscriptions.length).toBeGreaterThanOrEqual(2);
    const trace = selectActiveTrace(store.getState());
    expect(trace?.throughSequence).toBe(2);
  });

  it("shows hidden runs as unobservable without leaking a reason", async () => {
    const api = new ControlledApi();
    api.snapshotError = new InspectorNotFoundError();
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    const trace = selectActiveTrace(store.getState());
    expect(trace?.phase).toBe("unobservable");
    expect(store.getState().runsError).toBe("run is not observable");
    expect(api.subscriptions).toHaveLength(0);
  });

  it("routes a location to the active run and keeps the view selection", async () => {
    const api = new ControlledApi();
    const { store } = createStore(api);
    await store.getState().route({
      sessionId: SESSION_ID,
      runId: RUN_ID,
      view: "sequence",
      selection: { kind: "operation", id: "op_model_1" },
    });
    expect(store.getState().view).toBe("sequence");
    expect(store.getState().selection).toEqual({ kind: "operation", id: "op_model_1" });
    expect(store.getState().location.runId).toBe(RUN_ID);
    expect(selectActiveTrace(store.getState())?.runId).toBe(RUN_ID);
  });

  it("closes the active run without leaving a subscription behind", async () => {
    const api = new ControlledApi();
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    store.getState().closeRun();
    expect(store.getState().activeKey).toBeNull();
    expect(api.closedSubscriptions).toBeGreaterThanOrEqual(1);
  });

  it("fills a gap with a catch-up page before showing live", async () => {
    const api = new ControlledApi();
    api.eventsQueue.push({
      schema_version: "1",
      events: [
        makeEvent(3),
        makeEvent(4, {
          event_type: "run.completed",
        }),
      ],
      operation_upserts: [],
      relation_upserts: [],
      through_sequence: 4,
      next_cursor: makeCursor(4),
      next_page_token: null,
    });
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    api.emit({
      type: "watermark",
      run: makeRun({ last_durable_sequence: 4 }),
      through_sequence: 4,
      checked_at: iso(4000),
      terminal: false,
    });
    await flush();
    let trace = selectActiveTrace(store.getState());
    expect(trace?.throughSequence).toBe(4);
    expect(trace?.events.map((event) => event.sequence)).toEqual([1, 2, 3, 4]);
    expect(api.eventsCalls[0]?.after).toBe(`v1.${RUN_ID}.2`);
    expect(api.eventsCalls[0]?.through).toBe(4);
    // The watermark arrived before the prefix was complete, so the trace stays
    // catching_up until the next verified watermark.
    expect(trace?.phase).toBe("catching_up");

    api.emit({
      type: "watermark",
      run: makeRun({ last_durable_sequence: 4 }),
      through_sequence: 4,
      checked_at: iso(4000),
      terminal: false,
    });
    trace = selectActiveTrace(store.getState());
    expect(trace?.phase).toBe("live");
  });

  it("stays catching_up instead of live when a reconnected stream is ahead of a gap", async () => {
    const api = new ControlledApi();
    api.eventsQueue.push({
      schema_version: "1",
      events: [makeEvent(3), makeEvent(4)],
      operation_upserts: [],
      relation_upserts: [],
      through_sequence: 4,
      next_cursor: makeCursor(4),
      next_page_token: null,
    });
    const { store, scheduler } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);

    api.emit({ type: "stream_end" });
    scheduler.runNext();
    expect(api.subscriptions[1].options.after).toBe(`v1.${RUN_ID}.2`);

    // The reconnected stream delivers event 4 while 3 is missing: it is
    // buffered and the trace must not advertise live.
    api.emit({ type: "event", event: makeEvent(4), cursor: `v1.${RUN_ID}.4` });
    expect(selectActiveTrace(store.getState())?.phase).toBe("catching_up");
    expect(selectActiveTrace(store.getState())?.buffered.map((event) => event.sequence)).toEqual([4]);

    // The verified watermark confirms the range, so the buffered event is
    // retained and the catch-up page fills the gap before live is possible.
    api.emit({
      type: "watermark",
      run: makeRun({ last_durable_sequence: 4 }),
      through_sequence: 4,
      checked_at: iso(4000),
      terminal: false,
    });
    expect(selectActiveTrace(store.getState())?.buffered.map((event) => event.sequence)).toEqual([4]);
    await flush();
    const trace = selectActiveTrace(store.getState());
    expect(trace?.throughSequence).toBe(4);
    expect(trace?.events.map((event) => event.sequence)).toEqual([1, 2, 3, 4]);
    expect(trace?.phase).toBe("catching_up");
  });
});

describe("replay controls", () => {
  it("freezes the last observed position, steps and jumps durable events", async () => {
    const api = new ControlledApi();
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);

    store.getState().freezePlayback();
    expect(store.getState().followLive).toBe(false);
    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(2);

    store.getState().stepPlayback(1);
    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(2);

    api.emit({ type: "event", event: makeEvent(3), cursor: `v1.${RUN_ID}.3` });
    store.getState().stepPlayback(1);
    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(3);
    store.getState().stepPlayback(-1);
    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(2);

    store.getState().jumpPlayback("last");
    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(3);
    store.getState().jumpPlayback("first");
    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(1);
  });

  it("revalidates the watermark before resuming live following", async () => {
    const api = new ControlledApi();
    api.health = makeHealth({ through_sequence: 2, checked_at: iso(2000) });
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    store.getState().freezePlayback(1);

    await store.getState().exitPlayback();

    expect(api.healthCalls).toBe(1);
    const trace = selectActiveTrace(store.getState());
    expect(trace?.playbackThrough).toBeNull();
    expect(trace?.confirmedThrough).toBe(2);
    expect(store.getState().followLive).toBe(true);
    expect(trace?.phase).toBe("catching_up");
  });

  it("keeps the frozen prefix when watermark revalidation fails", async () => {
    const api = new ControlledApi();
    api.healthError = new Error("health unavailable");
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    store.getState().freezePlayback(1);

    await store.getState().exitPlayback();

    expect(selectActiveTrace(store.getState())?.playbackThrough).toBe(1);
    expect(store.getState().followLive).toBe(false);
    expect(store.getState().runsError).toBe("health unavailable");
  });

  it("stays in the terminal replay phase after a verified exit", async () => {
    const api = new ControlledApi(
      makeSnapshot({
        through_sequence: 2,
        run: makeRun({ execution_state: "completed", last_durable_sequence: 2 }),
        events: [makeEvent(1), makeEvent(2)],
        health: makeHealth({ through_sequence: 2, checked_at: iso(2000) }),
      }),
    );
    const { store } = createStore(api);
    await store.getState().openRun(SESSION_ID, RUN_ID);
    expect(selectActiveTrace(store.getState())?.phase).toBe("replay");
    store.getState().freezePlayback(1);
    api.health = makeHealth({ through_sequence: 2, checked_at: iso(2000) });

    await store.getState().exitPlayback();

    expect(api.healthCalls).toBe(1);
    const trace = selectActiveTrace(store.getState());
    expect(trace?.playbackThrough).toBeNull();
    expect(trace?.phase).toBe("replay");
    expect(store.getState().followLive).toBe(true);
  });
});
