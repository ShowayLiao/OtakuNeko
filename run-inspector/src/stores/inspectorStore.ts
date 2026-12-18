/**
 * Inspector trace store.
 *
 * Snapshot establishes the initial fragment; SSE frames advance it. The store owns
 * subscription lifecycle, catch-up after gaps and recovery from `snapshot_required`.
 * All durable authority stays server-side: the client only ever narrows what it shows.
 */
import { createStore, type StoreApi } from "zustand/vanilla";
import {
  InspectorNotFoundError,
  isAbortError,
  type EventSubscription,
  type EventsPage,
  type FetchRunsParams,
  type InspectorApi,
  type RunSummary,
  type StreamFrame,
  type TraceEvent,
  type TraceOperation,
  type TraceRelation,
} from "../api/inspector";
import type { InspectorLocation } from "../urlState";
import { DEFAULT_INSPECTOR_VIEW, type InspectorView, type Selection } from "../types";
import { formatInspectorLocation, parseInspectorLocation } from "../urlState";
import {
  adjacentPlaybackSequence,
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
  setPlaybackThrough as withPlaybackThrough,
  withPhase,
  type TracePhase,
  type TraceState,
} from "./traceReducer";

export interface InspectorStoreOptions {
  api: InspectorApi;
  now?: () => number;
  /** Mark a live trace stale when no durable frame arrives for this long. */
  staleAfterMs?: number;
  reconnectBaseMs?: number;
  reconnectMaxMs?: number;
  /** Injectable scheduler so tests do not depend on wall-clock timers. */
  schedule?: (callback: () => void, delayMs: number) => unknown;
  cancel?: (handle: unknown) => void;
}

export interface RunListFilter {
  state?: string;
  query?: string;
  since?: string;
  until?: string;
}

export interface InspectorStoreState {
  runs: RunSummary[];
  runsLoading: boolean;
  runsError: string | null;
  runsNextCursor: string | null;
  /** Server-side list filter; bound into the cursor so pages stay consistent. */
  runsFilter: RunListFilter;
  traces: Record<string, TraceState>;
  activeKey: string | null;
  location: InspectorLocation;
  selection: Selection | null;
  view: InspectorView;
  /** Data tail follow: false while a frozen replay prefix is active. */
  followLive: boolean;
  /** Viewport follow: paused by drag/history/anomaly jumps, resumed explicitly. */
  viewportFollow: boolean;
  /** Per-view viewport memory so switching views keeps scroll/zoom. */
  viewports: Partial<Record<InspectorView, unknown>>;
  apiMode: "fixture" | "http";
  loadRuns(refresh?: boolean): Promise<void>;
  loadMoreRuns(): Promise<void>;
  setRunsFilter(filter: RunListFilter): void;
  route(location: InspectorLocation): Promise<void>;
  openRun(sessionId: string, runId: string): Promise<void>;
  reload(): Promise<void>;
  closeRun(): void;
  checkStale(): void;
  select(selection: Selection | null): void;
  setView(view: InspectorView): void;
  setFollowLive(followLive: boolean): void;
  setViewportFollow(viewportFollow: boolean): void;
  rememberViewport(view: InspectorView, viewport: unknown): void;
  loadNextSnapshotPage(): Promise<void>;
  /** Freeze the rendered prefix at the current (or given) durable sequence. */
  freezePlayback(through?: number | null): void;
  setPlaybackThrough(through: number | null): void;
  stepPlayback(direction: 1 | -1): void;
  jumpPlayback(edge: "first" | "last"): void;
  /** Revalidate the watermark, then resume following the live tail. */
  exitPlayback(): Promise<void>;
  /** Re-read the health projection without touching the live cursor. */
  refreshHealth(): Promise<void>;
}

export type InspectorStore = StoreApi<InspectorStoreState>;

interface LiveSubscription {
  subscription: EventSubscription;
  controller: AbortController;
}

const DEFAULT_STALE_AFTER_MS = 60_000;
const SNAPSHOT_PAGE_LIMIT = 25;
const CATCH_UP_PAGE_LIMIT = 20;
const EVENTS_PAGE_SIZE = 500;

export function traceKey(sessionId: string, runId: string): string {
  return `${sessionId}::${runId}`;
}

export function selectActiveTrace(state: InspectorStoreState): TraceState | null {
  if (!state.activeKey) return null;
  return state.traces[state.activeKey] ?? null;
}

export function selectTrace(
  state: InspectorStoreState,
  sessionId: string,
  runId: string,
): TraceState | null {
  return state.traces[traceKey(sessionId, runId)] ?? null;
}

export function createInspectorStore(options: InspectorStoreOptions): InspectorStore {
  const { api } = options;
  const now = options.now ?? (() => Date.now());
  const staleAfterMs = options.staleAfterMs ?? DEFAULT_STALE_AFTER_MS;
  const reconnectBaseMs = options.reconnectBaseMs ?? 500;
  const reconnectMaxMs = options.reconnectMaxMs ?? 5_000;
  const schedule = options.schedule ?? ((callback, delayMs) => setTimeout(callback, delayMs));
  const cancel = options.cancel ?? ((handle) => clearTimeout(handle as ReturnType<typeof setTimeout>));

  const generation = new Map<string, number>();
  const controllers = new Map<string, AbortController>();
  const subscriptions = new Map<string, LiveSubscription>();
  const reconnectTimers = new Map<string, unknown>();
  const reconnectAttempts = new Map<string, number>();
  // One catch-up request chain per trace: a burst of buffered events must not
  // spawn overlapping gap reads.
  const catchUps = new Set<string>();
  let runsRequest: Promise<void> | null = null;

  return createStore<InspectorStoreState>()((set, get) => {
    const patchTrace = (key: string, updater: (trace: TraceState) => TraceState): TraceState | null => {
      const current = get().traces[key];
      if (!current) return null;
      const next = updater(current);
      if (next === current) return current;
      set((state) => ({ traces: { ...state.traces, [key]: next } }));
      return next;
    };

    const readTrace = (key: string): TraceState | null => get().traces[key] ?? null;

    const isCurrent = (key: string, expectedGeneration: number): boolean =>
      generation.get(key) === expectedGeneration && get().activeKey === key;

    /** Abort in-flight reads for a run identity so stale responses are discarded. */
    const abortRequests = (key: string): void => {
      controllers.get(key)?.abort();
      controllers.delete(key);
    };

    const requestSignal = (key: string): AbortSignal => {
      const existing = controllers.get(key);
      if (existing) return existing.signal;
      const controller = new AbortController();
      controllers.set(key, controller);
      return controller.signal;
    };

    const runQueryOptions = (filter: RunListFilter): FetchRunsParams => {
      const options: FetchRunsParams = {};
      if (filter.state) options.state = filter.state;
      if (filter.query) options.query = filter.query;
      if (filter.since) options.since = filter.since;
      if (filter.until) options.until = filter.until;
      return options;
    };

    const closeSubscription = (key: string): void => {
      const live = subscriptions.get(key);
      if (!live) return;
      subscriptions.delete(key);
      live.controller.abort();
      live.subscription.close();
    };

    const clearReconnect = (key: string): void => {
      const timer = reconnectTimers.get(key);
      if (timer === undefined) return;
      reconnectTimers.delete(key);
      cancel(timer);
    };

    const recordError = (key: string, message: string): void => {
      patchTrace(key, (trace) => ({ ...markStale(trace), lastUpdatedAtMs: now() }));
      set({ runsError: message });
    };

    const fillGap = async (key: string, expectedGeneration: number): Promise<void> => {
      if (catchUps.has(key)) return;
      const trace = readTrace(key);
      if (!trace) return;
      if (trace.throughSequence >= trace.confirmedThrough) return;
      catchUps.add(key);
      try {
        patchTrace(key, (current) => withPhase(current, "catching_up", now()));
        for (let page = 0; page < CATCH_UP_PAGE_LIMIT; page += 1) {
          if (!isCurrent(key, expectedGeneration)) return;
          const current = readTrace(key);
          if (!current || current.throughSequence >= current.confirmedThrough) return;
          let eventsPage: EventsPage;
          try {
            eventsPage = await api.fetchEvents(current.sessionId, current.runId, {
              after: current.lastEventId ?? String(current.throughSequence),
              through: current.confirmedThrough,
              limit: EVENTS_PAGE_SIZE,
              signal: requestSignal(key),
            });
          } catch (error) {
            if (isAbortError(error)) return;
            recordError(key, error instanceof Error ? error.message : "catch-up failed");
            return;
          }
          if (!isCurrent(key, expectedGeneration)) return;
          patchTrace(key, (latest) => applyEventsPage(latest, eventsPage, now()));
          const latest = readTrace(key);
          if (!latest || latest.throughSequence >= latest.confirmedThrough) return;
          if (eventsPage.events.length === 0) return;
        }
      } finally {
        catchUps.delete(key);
      }
    };

    const scheduleReconnect = (key: string, expectedGeneration: number): void => {
      if (!isCurrent(key, expectedGeneration)) return;
      if (reconnectTimers.has(key)) return;
      clearReconnect(key);
      const attempt = (reconnectAttempts.get(key) ?? 0) + 1;
      reconnectAttempts.set(key, attempt);
      const delay = Math.min(reconnectBaseMs * 2 ** (attempt - 1), reconnectMaxMs);
      patchTrace(key, (trace) => markStale(trace));
      const timer = schedule(() => {
        reconnectTimers.delete(key);
        if (!isCurrent(key, expectedGeneration)) return;
        connect(key, expectedGeneration);
      }, delay);
      reconnectTimers.set(key, timer);
    };

    const handleFrame = (key: string, expectedGeneration: number, frame: StreamFrame): void => {
      if (!isCurrent(key, expectedGeneration)) return;
      const trace = readTrace(key);
      if (!trace) return;
      switch (frame.type) {
        case "event": {
          patchTrace(key, (current) => applyEventFrame(current, frame, now()));
          const next = readTrace(key);
          if (!next) return;
          const hasGap = next.buffered.length > 0 || next.throughSequence < next.confirmedThrough;
          if (hasGap) {
            // Stay in catching_up until the durable gap is filled and the
            // watermark confirms the contiguous prefix. A reconnected stream
            // must not advertise live while events are still missing.
            if (next.phase !== "catching_up") {
              patchTrace(key, (current) => withPhase(current, "catching_up", now()));
            }
            void fillGap(key, expectedGeneration);
          } else if (next.phase === "stale") {
            patchTrace(key, (current) => withPhase(current, "live", now()));
          }
          break;
        }
        case "watermark": {
          patchTrace(key, (current) => applyWatermark(current, frame, now()));
          const latest = readTrace(key);
          if (latest && isTerminalRun(latest.run) && latest.phase !== "replay") {
            const checkedAtMs = Date.parse(frame.checked_at);
            patchTrace(key, (current) =>
              markReplay(current, Number.isFinite(checkedAtMs) ? checkedAtMs : null, now()),
            );
          }
          reconnectAttempts.delete(key);
          if (latest && latest.throughSequence < latest.confirmedThrough) {
            void fillGap(key, expectedGeneration);
          }
          break;
        }
        case "snapshot_required": {
          clearReconnect(key);
          closeSubscription(key);
          void recover(key, expectedGeneration);
          break;
        }
        case "stream_end": {
          const latest = readTrace(key);
          if (!latest) return;
          if (latest.phase === "replay" || isTerminalRun(latest.run)) {
            closeSubscription(key);
            return;
          }
          scheduleReconnect(key, expectedGeneration);
          break;
        }
        case "error": {
          recordError(key, frame.message);
          if (frame.retryable) scheduleReconnect(key, expectedGeneration);
          else {
            closeSubscription(key);
            patchTrace(key, (current) => withPhase(current, "unobservable", now()));
          }
          break;
        }
      }
    };

    const connect = (key: string, expectedGeneration: number, initial = false): void => {
      if (!isCurrent(key, expectedGeneration)) return;
      const trace = readTrace(key);
      if (!trace) return;
      if (!initial && trace.phase === "replay") return;
      closeSubscription(key);
      const controller = new AbortController();
      const after = trace.lastEventId ?? trace.nextCursor ?? undefined;
      const subscription = api.subscribeEvents(
        trace.sessionId,
        trace.runId,
        { after, signal: controller.signal },
        { onFrame: (frame) => handleFrame(key, expectedGeneration, frame) },
      );
      subscriptions.set(key, { subscription, controller });
    };

    const loadSnapshot = async (key: string, expectedGeneration: number): Promise<void> => {
      const trace = readTrace(key);
      if (!trace) return;
      let snapshot;
      try {
        snapshot = await api.fetchSnapshot(trace.sessionId, trace.runId, null, {
          signal: requestSignal(key),
        });
      } catch (error) {
        if (isAbortError(error)) return;
        if (!isCurrent(key, expectedGeneration)) return;
        if (error instanceof InspectorNotFoundError) {
          patchTrace(key, (current) => withPhase({ ...current, run: current.run }, "unobservable", now()));
          set({ runsError: "run is not observable" });
          return;
        }
        recordError(key, error instanceof Error ? error.message : "snapshot failed");
        return;
      }
      if (!isCurrent(key, expectedGeneration)) return;
      patchTrace(key, (current) => applySnapshot(current, snapshot, now()));
      let pageToken = snapshot.next_page_token ?? null;
      for (let page = 0; pageToken && page < SNAPSHOT_PAGE_LIMIT; page += 1) {
        if (!isCurrent(key, expectedGeneration)) return;
        let nextPage;
        try {
          nextPage = await api.fetchSnapshot(trace.sessionId, trace.runId, pageToken, {
            signal: requestSignal(key),
          });
        } catch (error) {
          if (isAbortError(error)) return;
          recordError(key, error instanceof Error ? error.message : "snapshot page failed");
          return;
        }
        if (!isCurrent(key, expectedGeneration)) return;
        patchTrace(key, (current) => applySnapshotPage(current, nextPage, now()));
        pageToken = nextPage.next_page_token ?? null;
      }
      const latest = readTrace(key);
      if (!latest) return;
      if (isTerminalRun(latest.run)) {
        const checkedAtMs = Date.parse(latest.health?.checked_at ?? "");
        patchTrace(key, (current) =>
          markReplay(current, Number.isFinite(checkedAtMs) ? checkedAtMs : null, now()),
        );
        return;
      }
      patchTrace(key, (current) => withPhase(current, "catching_up", now()));
      connect(key, expectedGeneration, true);
    };

    const recover = async (key: string, expectedGeneration: number): Promise<void> => {
      patchTrace(key, (current) => withPhase(current, "catching_up", now()));
      await loadSnapshot(key, expectedGeneration);
    };

    /** Drop every client artifact for one run identity: subscription, timers, reads, data. */
    const disposeTrace = (key: string): void => {
      closeSubscription(key);
      clearReconnect(key);
      abortRequests(key);
      reconnectAttempts.delete(key);
      generation.set(key, (generation.get(key) ?? 0) + 1);
      set((state) => {
        if (!(key in state.traces)) return {};
        const traces = { ...state.traces };
        delete traces[key];
        return { traces };
      });
    };

    const startRun = async (sessionId: string, runId: string): Promise<void> => {      const key = traceKey(sessionId, runId);
      const nextGeneration = (generation.get(key) ?? 0) + 1;
      generation.set(key, nextGeneration);
      abortRequests(key);
      requestSignal(key);
      clearReconnect(key);
      closeSubscription(key);
      reconnectAttempts.delete(key);
      set((state) => {
        const existing = state.traces[key];
        return {
          activeKey: key,
          traces: {
            ...state.traces,
            [key]: existing
              ? { ...existing, phase: "loading" as TracePhase, buffered: [], lastUpdatedAtMs: now() }
              : createTrace(sessionId, runId, now()),
          },
        };
      });
      await loadSnapshot(key, nextGeneration);
    };

    return {
      runs: [],
      runsLoading: false,
      runsError: null,
      runsNextCursor: null,
      runsFilter: {},
      traces: {},
      activeKey: null,
      location: parseInspectorLocation(""),
      selection: null,
      view: DEFAULT_INSPECTOR_VIEW,
      followLive: true,
      viewportFollow: true,
      viewports: {},
      apiMode: api.mode,

      async loadRuns(refresh = false): Promise<void> {
        if (runsRequest && !refresh) return runsRequest;
        if (get().runsLoading) return;
        set({ runsLoading: true, runsError: null });
        runsRequest = (async () => {
          try {
            const page = await api.fetchRuns(runQueryOptions(get().runsFilter));
            set({
              runs: page.runs,
              runsNextCursor: page.next_cursor ?? null,
              runsLoading: false,
            });
          } catch (error) {
            if (isAbortError(error)) {
              set({ runsLoading: false });
              return;
            }
            set({
              runsLoading: false,
              runsError: error instanceof Error ? error.message : "failed to load runs",
            });
          }
        })();
        try {
          await runsRequest;
        } finally {
          runsRequest = null;
        }
      },

      async loadMoreRuns(): Promise<void> {
        const state = get();
        if (state.runsLoading || !state.runsNextCursor) return;
        set({ runsLoading: true, runsError: null });
        try {
          const page = await api.fetchRuns({
            ...runQueryOptions(state.runsFilter),
            cursor: state.runsNextCursor,
          });
          set((current) => {
            const seen = new Set(current.runs.map((run) => run.run_id));
            return {
              runs: [...current.runs, ...page.runs.filter((run) => !seen.has(run.run_id))],
              runsNextCursor: page.next_cursor ?? null,
              runsLoading: false,
            };
          });
        } catch (error) {
          if (isAbortError(error)) {
            set({ runsLoading: false });
            return;
          }
          set({
            runsLoading: false,
            runsError: error instanceof Error ? error.message : "failed to load more runs",
          });
        }
      },

      setRunsFilter(filter: RunListFilter): void {
        set({ runsFilter: filter });
        void get().loadRuns(true);
      },

      async route(location: InspectorLocation): Promise<void> {
        const { sessionId, runId } = location;
        if (!sessionId || !runId) {
          get().closeRun();
          set({ location: { ...location, selection: null }, view: location.view, selection: null });
          return;
        }
        // A deep-linked selection only survives when it belongs to this run identity.
        const selection =
          location.selection &&
          (location.selection.runId == null || location.selection.runId === runId)
            ? location.selection
            : null;
        const previous = get().activeKey;
        const key = traceKey(sessionId, runId);
        if (previous && previous !== key) disposeTrace(previous);
        set({ location: { ...location, selection }, view: location.view, selection });
        const existing = get().traces[key];
        const sameRun =
          existing !== undefined && existing.sessionId === sessionId && existing.runId === runId;
        if (!sameRun) {
          await startRun(sessionId, runId);
        }
      },

      async openRun(sessionId: string, runId: string): Promise<void> {
        const key = traceKey(sessionId, runId);
        const state = get();
        const existing = state.traces[key];
        if (state.activeKey === key && existing && existing.phase !== "unobservable") {
          return;
        }
        if (state.activeKey && state.activeKey !== key) disposeTrace(state.activeKey);
        set((current) => ({
          location: { ...current.location, sessionId, runId, selection: { kind: "run", id: runId } },
          selection: { kind: "run", id: runId },
        }));
        await startRun(sessionId, runId);
      },

      async reload(): Promise<void> {
        const trace = selectActiveTrace(get());
        if (!trace) return;
        await startRun(trace.sessionId, trace.runId);
      },

      closeRun(): void {
        const active = get().activeKey;
        if (active) disposeTrace(active);
        set({ activeKey: null, selection: null });
      },

      checkStale(): void {
        const at = now();
        set((state) => {
          let changed = false;
          const traces = { ...state.traces };
          for (const [key, trace] of Object.entries(traces)) {
            if (trace.phase !== "live" && trace.phase !== "catching_up") continue;
            if (at - trace.lastUpdatedAtMs <= staleAfterMs) continue;
            traces[key] = markStale(trace);
            changed = true;
          }
          return changed ? { traces } : {};
        });
      },

      select(selection: Selection | null): void {
        set((state) => ({
          selection,
          location: { ...state.location, selection },
        }));
      },

      setView(view: InspectorView): void {
        set((state) => ({ view, location: { ...state.location, view } }));
      },

      setFollowLive(followLive: boolean): void {
        set({ followLive });
      },

      setViewportFollow(viewportFollow: boolean): void {
        set({ viewportFollow });
      },

      rememberViewport(view: InspectorView, viewport: unknown): void {
        set((state) => ({ viewports: { ...state.viewports, [view]: viewport } }));
      },

      async loadNextSnapshotPage(): Promise<void> {
        const trace = selectActiveTrace(get());
        if (!trace || !trace.pageToken) return;
        const key = traceKey(trace.sessionId, trace.runId);
        const expectedGeneration = generation.get(key) ?? 0;
        let page;
        try {
          page = await api.fetchSnapshot(trace.sessionId, trace.runId, trace.pageToken, {
            signal: requestSignal(key),
          });
        } catch (error) {
          if (isAbortError(error)) return;
          recordError(key, "snapshot page failed");
          return;
        }
        if (!isCurrent(key, expectedGeneration)) return;
        patchTrace(key, (current) => applySnapshotPage(current, page, now()));
      },

      freezePlayback(through: number | null = null): void {
        const active = get().activeKey;
        const trace = active ? readTrace(active) : null;
        if (!active || !trace) return;
        // First freeze pins the last *contiguous applied* durable position.
        const position = through === null ? trace.throughSequence : through;
        if (position <= 0) return;
        set({ followLive: false });
        patchTrace(active, (current) => withPlaybackThrough(current, position));
      },

      setPlaybackThrough(through: number | null): void {
        const active = get().activeKey;
        if (!active) return;
        patchTrace(active, (current) => withPlaybackThrough(current, through));
      },

      stepPlayback(direction: 1 | -1): void {
        const active = get().activeKey;
        const trace = active ? readTrace(active) : null;
        if (!active || !trace) return;
        const next = adjacentPlaybackSequence(trace, direction);
        if (next === null) return;
        set({ followLive: false });
        patchTrace(active, (current) => withPlaybackThrough(current, next));
      },

      jumpPlayback(edge: "first" | "last"): void {
        const active = get().activeKey;
        const trace = active ? readTrace(active) : null;
        if (!active || !trace) return;
        const next = edgePlaybackSequence(trace, edge);
        if (next === null) return;
        set({ followLive: false });
        patchTrace(active, (current) => withPlaybackThrough(current, next));
      },

      async exitPlayback(): Promise<void> {
        const active = get().activeKey;
        const trace = active ? readTrace(active) : null;
        if (!active || !trace || trace.playbackThrough === null) return;
        let report;
        try {
          report = await api.fetchHealth(trace.sessionId, trace.runId);
        } catch (error) {
          if (isAbortError(error)) return;
          // Keep the frozen prefix: never resume following on an unverified watermark.
          recordError(active, error instanceof Error ? error.message : "watermark revalidation failed");
          return;
        }
        const expectedGeneration = generation.get(active) ?? 0;
        if (!isCurrent(active, expectedGeneration)) return;
        patchTrace(active, (current) => applyHealthUpdate(current, report.health, now()));
        set({ followLive: true });
        patchTrace(active, (current) => withPlaybackThrough(current, null));
        const latest = readTrace(active);
        if (!latest) return;
        if (isTerminalRun(latest.run)) {
          const checkedAtMs = Date.parse(report.health.checked_at);
          patchTrace(active, (current) =>
            markReplay(current, Number.isFinite(checkedAtMs) ? checkedAtMs : null, now()),
          );
          return;
        }
        patchTrace(active, (current) => withPhase(current, "catching_up", now()));
        await fillGap(active, expectedGeneration);
        const refreshed = readTrace(active);
        if (!refreshed || refreshed.phase === "replay") return;
        connect(active, expectedGeneration);
      },

      async refreshHealth(): Promise<void> {
        const active = get().activeKey;
        const trace = active ? readTrace(active) : null;
        if (!active || !trace) return;
        try {
          const report = await api.fetchHealth(trace.sessionId, trace.runId);
          if (!isCurrent(active, generation.get(active) ?? 0)) return;
          patchTrace(active, (current) => applyHealthUpdate(current, report.health, now()));
        } catch (error) {
          if (isAbortError(error)) return;
          recordError(active, error instanceof Error ? error.message : "health refresh failed");
        }
      },
    };
  });
}

/** Persist the current location to the URL without granting any authority. */
export function persistStoreLocation(store: InspectorStore): void {
  if (typeof window === "undefined") return;
  const location = store.getState().location;
  window.history.replaceState(null, "", formatInspectorLocation(location));
}

export type { TraceEvent, TraceOperation, TraceRelation };
