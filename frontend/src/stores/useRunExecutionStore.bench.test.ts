import { beforeEach, describe, expect, it } from "vitest";
import useRunExecutionStore from "./useRunExecutionStore";

/**
 * Frontend concurrency benchmark (P5.8).
 *
 * These are deterministic projection-cost measurements, not end-to-end browser
 * timings: they quantify the per-event and per-switch cost of keeping many
 * Sessions/Runs alive at once. They run as part of the normal unit suite so a
 * regression in the projection path is visible without a browser.
 */

const SESSION_COUNT = 16;
const RUNS_PER_SESSION = 1;
const DURABLE_EVENTS_PER_RUN = 200;
const PROGRESS_DELTAS_PER_RUN = 2000;
const SWITCH_COUNT = 200;

function sessionId(index: number): string {
  return `bench-session-${index}`;
}

function runId(index: number): string {
  return `bench-run-${index}`;
}

function seedRuns(): void {
  const store = useRunExecutionStore.getState();
  for (let index = 0; index < SESSION_COUNT; index += 1) {
    store.ensureSession(sessionId(index));
    store.beginRun({ runId: runId(index), sessionId: sessionId(index) });
    store.setSessionMessages(
      sessionId(index),
      Array.from({ length: 50 }, (_, messageIndex) => ({
        id: `${sessionId(index)}-m${messageIndex}`,
        role: messageIndex % 2 === 0 ? "user" : "assistant",
        content: `message ${messageIndex}`,
        createdAt: null,
      })),
    );
  }
}

describe("useRunExecutionStore concurrency benchmark", () => {
  beforeEach(() => {
    useRunExecutionStore.getState().clearIdentityScope();
    seedRuns();
  });

  it("applies durable events for all concurrent runs under budget", () => {
    const store = useRunExecutionStore.getState();
    const started = performance.now();
    let applied = 0;
    for (let index = 0; index < SESSION_COUNT * RUNS_PER_SESSION; index += 1) {
      for (
        let sequence = 1;
        sequence <= DURABLE_EVENTS_PER_RUN;
        sequence += 1
      ) {
        const before = store.runFor(runId(index))?.durableSequence ?? 0;
        store.applyDurableEvent({
          runId: runId(index),
          sequence,
          status: "running",
          activities: [
            {
              id: `activity-${index}-${sequence}`,
              kind: "tool",
              summary: "bench tool",
              status: "succeeded",
              sequence,
            } as never,
          ],
        });
        if ((store.runFor(runId(index))?.durableSequence ?? 0) > before) {
          applied += 1;
        }
      }
    }
    const elapsedMs = performance.now() - started;
    const perEventMicros = (elapsedMs * 1000) / applied;

    console.log(
      `[frontend-bench] durable events: ${applied} in ${elapsedMs.toFixed(1)} ms ` +
        `(${perEventMicros.toFixed(1)} µs/event, ${SESSION_COUNT} concurrent runs)`,
    );

    expect(applied).toBe(SESSION_COUNT * DURABLE_EVENTS_PER_RUN);
    expect(perEventMicros).toBeLessThan(200);
  });

  it("applies ephemeral progress deltas for all concurrent runs", () => {
    const store = useRunExecutionStore.getState();
    const started = performance.now();
    let applied = 0;
    for (let index = 0; index < SESSION_COUNT; index += 1) {
      for (let version = 1; version <= PROGRESS_DELTAS_PER_RUN; version += 1) {
        const ok = store.applyProgressDelta({
          runId: runId(index),
          progressVersion: version,
          delta: "x",
        });
        if (ok) applied += 1;
      }
    }
    const elapsedMs = performance.now() - started;

    console.log(
      `[frontend-bench] progress deltas: ${applied} in ${elapsedMs.toFixed(1)} ms ` +
        `(${((elapsedMs * 1000) / applied).toFixed(1)} µs/delta)`,
    );

    expect(applied).toBe(SESSION_COUNT * PROGRESS_DELTAS_PER_RUN);
    expect(store.runFor(runId(0))?.outputBuffer.length).toBe(
      PROGRESS_DELTAS_PER_RUN,
    );
  });

  it("switches sessions without touching other runs' projections", () => {
    const store = useRunExecutionStore.getState();
    const before = SESSION_COUNT;

    const started = performance.now();
    for (let index = 0; index < SWITCH_COUNT; index += 1) {
      store.setActiveSession(sessionId(index % SESSION_COUNT));
    }
    // Leaving the last session still keeps every other projection.
    store.setActiveSession(sessionId(0));
    const elapsedMs = performance.now() - started;

    console.log(
      `[frontend-bench] session switches: ${SWITCH_COUNT} in ${elapsedMs.toFixed(1)} ms ` +
        `(${((elapsedMs * 1000) / SWITCH_COUNT).toFixed(1)} µs/switch, ` +
        `${useRunExecutionStore.getState().sessions.size} sessions retained)`,
    );

    expect(useRunExecutionStore.getState().sessions.size).toBe(before);
    expect(useRunExecutionStore.getState().runs.size).toBe(
      SESSION_COUNT * RUNS_PER_SESSION,
    );
    expect(
      useRunExecutionStore.getState().sessions.get(sessionId(0))?.messages,
    ).toHaveLength(50);
  });

  it("releases terminal run buffers so memory does not grow with history", () => {
    const store = useRunExecutionStore.getState();
    for (let index = 0; index < SESSION_COUNT; index += 1) {
      store.applyProgressDelta({
        runId: runId(index),
        progressVersion: 1,
        delta: "streamed output",
      });
      store.finishRun(runId(index), "succeeded");
      store.clearRunBuffers(runId(index));
    }

    const runs = [...useRunExecutionStore.getState().runs.values()];
    expect(runs.every((run) => run.outputBuffer === "")).toBe(true);
    expect(
      [...useRunExecutionStore.getState().sessions.values()].every(
        (session) => session.activeRunId === null,
      ),
    ).toBe(true);
  });
});
