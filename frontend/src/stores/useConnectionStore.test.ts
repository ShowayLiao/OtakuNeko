import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ checkHealth: vi.fn() }));

vi.mock("@/services/v2/health", () => ({ checkHealth: mocks.checkHealth }));

import { HEALTHY_INTERVAL_MS, useConnectionStore } from "./useConnectionStore";

const resetStore = () => {
  useConnectionStore.getState().stop();
  useConnectionStore.setState({
    snapshot: {
      origin: window.location.origin,
      instanceId: null,
      state: "unknown",
      generation: 0,
      lastSuccessfulCheckAt: null,
    },
    event: null,
    eventSeq: 0,
  });
};

describe("useConnectionStore", () => {
  beforeEach(() => {
    mocks.checkHealth.mockReset();
    resetStore();
  });

  afterEach(() => {
    useConnectionStore.getState().stop();
    vi.useRealTimers();
  });

  it("publishes a connected event on the first successful check", async () => {
    mocks.checkHealth.mockResolvedValue({ instanceId: "run-1" });

    await useConnectionStore.getState().check();

    const state = useConnectionStore.getState();
    expect(state.snapshot.state).toBe("connected");
    expect(state.snapshot.instanceId).toBe("run-1");
    expect(state.snapshot.lastSuccessfulCheckAt).not.toBeNull();
    expect(state.event).toBe("connected");
    expect(state.eventSeq).toBe(1);
  });

  it("does not publish a repeated event for consecutive healthy checks", async () => {
    mocks.checkHealth.mockResolvedValue({ instanceId: "run-1" });
    await useConnectionStore.getState().check();
    const firstSeq = useConnectionStore.getState().eventSeq;

    await useConnectionStore.getState().check();

    const state = useConnectionStore.getState();
    expect(state.snapshot.state).toBe("connected");
    expect(state.eventSeq).toBe(firstSeq);
  });

  it("publishes disconnected when a connected backend becomes unreachable", async () => {
    mocks.checkHealth.mockResolvedValueOnce({ instanceId: "run-1" });
    await useConnectionStore.getState().check();

    mocks.checkHealth.mockRejectedValueOnce(new Error("connect ECONNREFUSED"));
    await useConnectionStore.getState().check();

    const state = useConnectionStore.getState();
    expect(state.snapshot.state).toBe("disconnected");
    expect(state.snapshot.instanceId).toBe("run-1");
    expect(state.event).toBe("disconnected");
  });

  it("publishes reconnected when the same instance answers again", async () => {
    mocks.checkHealth.mockResolvedValueOnce({ instanceId: "run-1" });
    await useConnectionStore.getState().check();
    mocks.checkHealth.mockRejectedValueOnce(new Error("network down"));
    await useConnectionStore.getState().check();

    mocks.checkHealth.mockResolvedValueOnce({ instanceId: "run-1" });
    await useConnectionStore.getState().check();

    expect(useConnectionStore.getState().event).toBe("reconnected");
  });

  it("publishes backend_restarted when the instance id changes", async () => {
    mocks.checkHealth.mockResolvedValueOnce({ instanceId: "run-1" });
    await useConnectionStore.getState().check();

    mocks.checkHealth.mockResolvedValueOnce({ instanceId: "run-2" });
    await useConnectionStore.getState().check();

    const state = useConnectionStore.getState();
    expect(state.snapshot.instanceId).toBe("run-2");
    expect(state.event).toBe("backend_restarted");
  });

  it("deduplicates concurrent checks into one in-flight request", async () => {
    let resolveHealth: ((value: { instanceId: string }) => void) | undefined;
    mocks.checkHealth.mockImplementation(
      () => new Promise((resolve) => (resolveHealth = resolve)),
    );

    const first = useConnectionStore.getState().check();
    const second = useConnectionStore.getState().check();
    expect(mocks.checkHealth).toHaveBeenCalledTimes(1);

    resolveHealth?.({ instanceId: "run-1" });
    await Promise.all([first, second]);
  });

  it("stops scheduling health checks after stop()", async () => {
    vi.useFakeTimers();
    mocks.checkHealth.mockResolvedValue({ instanceId: "run-1" });

    await useConnectionStore.getState().check();
    expect(mocks.checkHealth).toHaveBeenCalledTimes(1);

    useConnectionStore.getState().stop();
    await vi.advanceTimersByTimeAsync(HEALTHY_INTERVAL_MS * 2);

    expect(mocks.checkHealth).toHaveBeenCalledTimes(1);
  });

  it("rebuilds the health-check timer after a quick tab switch", async () => {
    vi.useFakeTimers();
    mocks.checkHealth.mockResolvedValue({ instanceId: "run-1" });

    await useConnectionStore.getState().check();
    useConnectionStore.getState().start();
    await vi.advanceTimersByTimeAsync(0);
    expect(mocks.checkHealth).toHaveBeenCalledTimes(2);

    // A hidden tab cancels the scheduled check without starting a new one.
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(1_000);
    expect(mocks.checkHealth).toHaveBeenCalledTimes(2);

    // Coming back before the interval elapsed must restore the timer instead of
    // leaving health checks stopped until the next unrelated event.
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(HEALTHY_INTERVAL_MS);
    expect(mocks.checkHealth).toHaveBeenCalledTimes(3);
  });
});
