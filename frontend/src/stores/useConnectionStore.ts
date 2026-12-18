/**
 * Backend connection lifecycle.
 *
 * This store owns exactly one concern: is the target OtakuNeko backend reachable,
 * and which run instance answered?  It never knows about Bangumi, providers,
 * MCP, models or chat content.  Feature snapshots subscribe to its events
 * instead of implementing their own polling.
 */

import { create } from "zustand";

import { checkHealth } from "@/services/v2/health";
import { NETWORK_FAILURE_EVENT } from "@/services/v2/http";

export type BackendConnectionState =
  | "unknown"
  | "connecting"
  | "connected"
  | "disconnected";

export type ConnectionEvent =
  | "connected"
  | "disconnected"
  | "reconnected"
  | "backend_changed"
  | "backend_restarted";

export interface BackendConnectionSnapshot {
  /** Same-origin deployment address the app talks to. */
  origin: string;
  /** Opaque backend run-instance id; changes when the backend restarts. */
  instanceId: string | null;
  state: BackendConnectionState;
  /** Increments for every effective health check; stale results are dropped. */
  generation: number;
  lastSuccessfulCheckAt: number | null;
}

export interface BackendConnectionStore {
  snapshot: BackendConnectionSnapshot;
  /** Last lifecycle transition; repeated healthy checks publish nothing. */
  event: ConnectionEvent | null;
  /** Monotonic id of `event`, so subscribers can react exactly once. */
  eventSeq: number;
  check: () => Promise<void>;
  start: () => void;
  stop: () => void;
}

/** Foreground healthy cadence while connected. */
export const HEALTHY_INTERVAL_MS = 45_000;
/** Disconnected retry cadence: 1, 2, 4, 8, 16, 30 seconds. */
export const DISCONNECTED_BACKOFF_MS = [1_000, 2_000, 4_000, 8_000, 16_000, 30_000];
export const HEALTH_CHECK_TIMEOUT_MS = 4_000;

const initialSnapshot = (): BackendConnectionSnapshot => ({
  origin: typeof window === "undefined" ? "" : window.location.origin,
  instanceId: null,
  state: "unknown",
  generation: 0,
  lastSuccessfulCheckAt: null,
});

let generation = 0;
let inFlight: Promise<void> | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
let backoffIndex = 0;
let listening = false;
let cleanup: (() => void) | null = null;

function currentOrigin(): string {
  return typeof window === "undefined" ? "" : window.location.origin;
}

function clearTimer(): void {
  if (timer !== null) {
    clearTimeout(timer);
    timer = null;
  }
}

function schedule(delayMs: number): void {
  clearTimer();
  if (typeof window === "undefined") return;
  if (document.visibilityState === "hidden") return;
  timer = setTimeout(() => {
    timer = null;
    void useConnectionStore.getState().check();
  }, delayMs);
}

function publish(state: BackendConnectionStore["snapshot"], event: ConnectionEvent | null): void {
  if (event === null) {
    useConnectionStore.setState({ snapshot: state });
    return;
  }
  useConnectionStore.setState((current) => ({
    snapshot: state,
    event,
    eventSeq: current.eventSeq + 1,
  }));
}

const runCheck = async (): Promise<void> => {
  const origin = currentOrigin();
  const requestGeneration = ++generation;
  const previous = useConnectionStore.getState().snapshot;
  const sameOrigin = previous.origin === origin;

  if (!(previous.state === "connected" && sameOrigin)) {
    publish({ ...previous, origin, state: "connecting", generation: requestGeneration }, null);
  }

  try {
    const health = await checkHealth({
      timeoutMs: HEALTH_CHECK_TIMEOUT_MS,
      // A new check supersedes an older one; the generation guard drops stale results.
    });
    if (requestGeneration !== generation) return;

    let event: ConnectionEvent | null = null;
    if (!sameOrigin) {
      event = previous.instanceId ? "backend_changed" : "connected";
    } else if (previous.instanceId === null) {
      event = "connected";
    } else if (previous.instanceId !== health.instanceId) {
      event = "backend_restarted";
    } else if (previous.state === "disconnected") {
      event = "reconnected";
    }

    backoffIndex = 0;
    publish(
      {
        origin,
        instanceId: health.instanceId,
        state: "connected",
        generation: requestGeneration,
        lastSuccessfulCheckAt: Date.now(),
      },
      event,
    );
    schedule(HEALTHY_INTERVAL_MS);
  } catch {
    if (requestGeneration !== generation) return;
    const current = useConnectionStore.getState().snapshot;
    const wasConnected = current.state === "connected";
    const delay =
      DISCONNECTED_BACKOFF_MS[Math.min(backoffIndex, DISCONNECTED_BACKOFF_MS.length - 1)];
    backoffIndex += 1;
    publish(
      {
        ...current,
        origin,
        state: "disconnected",
        generation: requestGeneration,
      },
      wasConnected || current.state === "unknown" || current.state === "connecting"
        ? "disconnected"
        : null,
    );
    schedule(delay);
  } finally {
    if (requestGeneration === generation) inFlight = null;
  }
};

export const useConnectionStore = create<BackendConnectionStore>((_set, get) => ({
  snapshot: initialSnapshot(),
  event: null,
  eventSeq: 0,

  check: () => {
    if (inFlight) return inFlight;
    const pending = runCheck();
    inFlight = pending;
    return pending;
  },

  start: () => {
    if (typeof window === "undefined" || listening) return;
    listening = true;
    const handleOnline = () => {
      void get().check();
    };
    const handleNetworkFailure = () => {
      void get().check();
    };
    const handleVisibility = () => {
      if (document.visibilityState !== "visible") {
        clearTimer();
        return;
      }
      const { lastSuccessfulCheckAt, state } = get().snapshot;
      const stale =
        state !== "connected" ||
        lastSuccessfulCheckAt === null ||
        Date.now() - lastSuccessfulCheckAt >= HEALTHY_INTERVAL_MS;
      if (stale) {
        void get().check();
        return;
      }
      // A hidden tab cancels the scheduled check without starting a new one; if
      // the user comes back before the interval elapsed, rebuild the timer so
      // health checks do not stop until the next unrelated event.
      if (timer === null && lastSuccessfulCheckAt !== null) {
        schedule(
          Math.max(0, HEALTHY_INTERVAL_MS - (Date.now() - lastSuccessfulCheckAt)),
        );
      }
    };
    window.addEventListener("online", handleOnline);
    window.addEventListener(NETWORK_FAILURE_EVENT, handleNetworkFailure);
    document.addEventListener("visibilitychange", handleVisibility);
    // Keep the cleanup reachable from stop() without growing the public API.
    cleanup = () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener(NETWORK_FAILURE_EVENT, handleNetworkFailure);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
    void get().check();
  },

  stop: () => {
    clearTimer();
    cleanup?.();
    cleanup = null;
    listening = false;
  },
}));

