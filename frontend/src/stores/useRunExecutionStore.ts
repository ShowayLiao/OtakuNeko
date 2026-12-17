import { create } from 'zustand';
import type { ChatActivity } from '@/lib/activityTimeline';
import type { Message } from '@/stores/useChatStore';

/**
 * Per-Run execution projection.
 *
 * The backend Journal is the durable source of truth. Everything here is a
 * disposable projection: streamed output, activity timelines, ephemeral
 * progress versions and subscription identity. A Run keeps executing when the
 * user switches Session; its projection is kept per Run instead of per page.
 *
 * This store is the single authoritative Run projection for the whole app:
 * the global event stream, the reconciler, per-Run SSE status updates and
 * snapshot reads all apply through `applyRunObservation`, which arbitrates by
 * `stateVersion` and never revives a confirmed terminal state.
 */
export type RunExecutionStatus =
  | 'pending'
  | 'running'
  | 'waiting_reconciliation'
  | 'waiting_approval'
  | 'waiting_input'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
  | 'timed_out';

export const TERMINAL_RUN_STATUSES: ReadonlySet<RunExecutionStatus> = new Set([
  'succeeded',
  'failed',
  'cancelled',
  'timed_out',
]);

export interface RunExecutionState {
  runId: string;
  sessionId: string;
  status: RunExecutionStatus;
  retryOfRunId: string | null;
  /** Accumulated assistant output, never a per-token durable record. */
  outputBuffer: string;
  activities: ChatActivity[];
  /** Highest durable event sequence already projected. */
  durableSequence: number;
  /** Highest authoritative Journal state version already applied. */
  stateVersion: number;
  /** Highest ephemeral progress version already applied. */
  progressVersion: number;
  /** Identity of the active stream subscription for this Run, if any. */
  subscriptionId: string | null;
  errorMessage: string | null;
  updatedAt: number;
}

export interface SessionViewState {
  sessionId: string;
  messages: Message[];
  activeRunId: string | null;
  draft: string;
  modelTarget: string | null;
  reasoning: string | null;
  scrollTop: number;
}

/**
 * Server-owned Session activity projection: the newest Run, the live pointer
 * and the durable unread watermark. It is replaced from the server snapshot and
 * patched by live events; it is never derived from local guesses.
 */
export interface SessionActivityMeta {
  sessionId: string;
  title?: string | null;
  fallbackTitle?: string | null;
  createdAt?: string | null;
  lastActivityAt?: string | null;
  lastRunId?: string | null;
  lastRunStatus?: RunExecutionStatus | null;
  lastRunStateVersion?: number | null;
  activeRunId?: string | null;
  unreadCount: number;
  unreadRunId?: string | null;
  readPosition: number;
  maxPosition: number;
}

export interface RunObservation {
  runId: string;
  sessionId: string;
  status: RunExecutionStatus;
  /** Journal state version. 0 means "unknown / not authoritative yet". */
  stateVersion?: number;
  durableSequence?: number;
  activities?: ChatActivity[];
  outputBuffer?: string;
  errorMessage?: string | null;
  retryOfRunId?: string | null;
  /**
   * Whether a non-terminal observation may take a free Session pointer.
   * Live events and the active-Run snapshot list are current facts; stale
   * arbitration paths (batch status reconciliation) must pass false so an old
   * Run cannot claim a pointer the server already left empty.
   */
  claimActive?: boolean;
}

interface ApplyDurableEventInput {
  runId: string;
  sequence: number;
  status?: RunExecutionStatus;
  stateVersion?: number;
  activities: ChatActivity[];
}

interface ApplyProgressInput {
  runId: string;
  progressVersion: number;
  accumulatedOutput: string;
  lastDurableSequence: number;
}

interface ApplyProgressDeltaInput {
  runId: string;
  progressVersion: number;
  delta: string;
}

interface BeginRunInput {
  runId: string;
  sessionId: string;
  retryOfRunId?: string | null;
  stateVersion?: number;
}

interface SaveRunSnapshotInput {
  runId: string;
  sessionId: string;
  status: RunExecutionStatus;
  stateVersion?: number;
  activities?: ChatActivity[];
  durableSequence?: number;
  outputBuffer?: string;
  errorMessage?: string | null;
}

interface ApplyResultReadableInput {
  sessionId: string;
  runId: string;
  position: number;
}

export interface ServerReadState {
  maxPosition?: number;
  unreadCount?: number;
  unreadRunId?: string | null;
}

interface RunExecutionStore {
  activeSessionId: string | null;
  sessions: Map<string, SessionViewState>;
  runs: Map<string, RunExecutionState>;
  sessionMeta: Map<string, SessionActivityMeta>;

  ensureSession: (sessionId: string) => void;
  setActiveSession: (sessionId: string | null) => void;
  setSessionDraft: (sessionId: string, draft: string) => void;
  setSessionScroll: (sessionId: string, scrollTop: number) => void;
  setSessionModelTarget: (sessionId: string, modelTarget: string | null) => void;
  setSessionReasoning: (sessionId: string, reasoning: string | null) => void;
  setSessionMessages: (sessionId: string, messages: Message[]) => void;
  appendSessionMessage: (sessionId: string, message: Message) => void;
  replaceRunMessage: (sessionId: string, message: Message) => void;

  beginRun: (input: BeginRunInput) => void;
  /** Single entry point for every authoritative Run observation. */
  applyRunObservation: (observation: RunObservation) => void;
  saveRunSnapshot: (input: SaveRunSnapshotInput) => void;
  applyDurableEvent: (input: ApplyDurableEventInput) => void;
  applyProgressSnapshot: (input: ApplyProgressInput) => boolean;
  applyProgressDelta: (input: ApplyProgressDeltaInput) => boolean;
  finishRun: (
    runId: string,
    status: RunExecutionStatus,
    errorMessage?: string | null,
  ) => void;
  clearRunBuffers: (runId: string) => void;

  registerSubscription: (runId: string, subscriptionId: string) => boolean;
  clearSubscription: (runId: string, subscriptionId: string) => void;
  runFor: (runId: string) => RunExecutionState | undefined;
  activeRunFor: (sessionId: string) => RunExecutionState | undefined;

  /** Replace the server-owned Session activity projection. */
  replaceSessionMeta: (meta: SessionActivityMeta[]) => void;
  /** A Run result became durably readable (Transcript committed). */
  applyResultReadable: (input: ApplyResultReadableInput) => void;
  /** The user actually loaded the Session up to `position`. */
  markSessionRead: (sessionId: string, position: number, server?: ServerReadState) => void;

  clearIdentityScope: () => void;
}

function emptySession(sessionId: string): SessionViewState {
  return {
    sessionId,
    messages: [],
    activeRunId: null,
    draft: '',
    modelTarget: null,
    reasoning: null,
    scrollTop: 0,
  };
}

function sortActivities(activities: ChatActivity[]): ChatActivity[] {
  return [...activities].sort((left, right) => {
    const leftSequence = Number((left as { sequence?: number }).sequence ?? 0);
    const rightSequence = Number((right as { sequence?: number }).sequence ?? 0);
    return leftSequence - rightSequence;
  });
}

const useRunExecutionStore = create<RunExecutionStore>()((set, get) => ({
  activeSessionId: null,
  sessions: new Map(),
  runs: new Map(),
  sessionMeta: new Map(),

  ensureSession: (sessionId) => {
    set((state) => {
      if (state.sessions.has(sessionId)) return state;
      const sessions = new Map(state.sessions);
      sessions.set(sessionId, emptySession(sessionId));
      return { sessions };
    });
  },

  // Switching Session only changes which projection is rendered. It never
  // aborts a backend Run and never clears another Session's state.
  setActiveSession: (sessionId) => {
    set((state) => {
      if (sessionId === null) return { activeSessionId: null };
      if (state.sessions.has(sessionId)) return { activeSessionId: sessionId };
      const sessions = new Map(state.sessions);
      sessions.set(sessionId, emptySession(sessionId));
      return { activeSessionId: sessionId, sessions };
    });
  },

  setSessionDraft: (sessionId, draft) => {
    updateSession(set, sessionId, (session) => ({ ...session, draft }));
  },

  setSessionScroll: (sessionId, scrollTop) => {
    updateSession(set, sessionId, (session) => ({ ...session, scrollTop }));
  },

  setSessionModelTarget: (sessionId, modelTarget) => {
    updateSession(set, sessionId, (session) => ({ ...session, modelTarget }));
  },

  setSessionReasoning: (sessionId, reasoning) => {
    updateSession(set, sessionId, (session) => ({ ...session, reasoning }));
  },

  setSessionMessages: (sessionId, messages) => {
    updateSession(set, sessionId, (session) => ({ ...session, messages }));
  },

  appendSessionMessage: (sessionId, message) => {
    updateSession(set, sessionId, (session) => ({
      ...session,
      messages: [...session.messages, message],
    }));
  },

  replaceRunMessage: (sessionId, message) => {
    updateSession(set, sessionId, (session) => {
      const index = session.messages.findIndex(
        (item) => (message.runId !== undefined && item.runId === message.runId) || item.id === message.id,
      );
      if (index < 0) return { ...session, messages: [...session.messages, message] };
      const messages = [...session.messages];
      messages[index] = message;
      return { ...session, messages };
    });
  },

  beginRun: ({ runId, sessionId, retryOfRunId = null, stateVersion = 0 }) => {
    set((state) => {
      const sessions = new Map(state.sessions);
      const session = sessions.get(sessionId) ?? emptySession(sessionId);
      sessions.set(sessionId, { ...session, activeRunId: runId });
      const runs = new Map(state.runs);
      runs.set(runId, {
        runId,
        sessionId,
        status: 'running',
        retryOfRunId,
        outputBuffer: '',
        activities: [],
        durableSequence: 0,
        stateVersion,
        progressVersion: 0,
        subscriptionId: null,
        errorMessage: null,
        updatedAt: Date.now(),
      });
      return { sessions, runs };
    });
  },

  applyRunObservation: (observation) => {
    const {
      runId,
      sessionId,
      status,
      stateVersion = 0,
      durableSequence,
      activities,
      outputBuffer,
      errorMessage,
      retryOfRunId,
      claimActive = true,
    } = observation;
    set((state) => {
      const existing = state.runs.get(runId);
      // A confirmed terminal state is final: a stale or replayed observation
      // must never revive it into running.
      if (existing !== undefined && TERMINAL_RUN_STATUSES.has(existing.status)) {
        if (!TERMINAL_RUN_STATUSES.has(status)) return state;
        if (stateVersion > 0 && existing.stateVersion > 0 && stateVersion < existing.stateVersion) {
          return state;
        }
      } else if (
        existing !== undefined &&
        stateVersion > 0 &&
        existing.stateVersion > 0 &&
        stateVersion < existing.stateVersion
      ) {
        return state;
      }

      const runs = new Map(state.runs);
      const next: RunExecutionState = {
        runId,
        sessionId,
        status,
        retryOfRunId: retryOfRunId ?? existing?.retryOfRunId ?? null,
        outputBuffer: outputBuffer ?? existing?.outputBuffer ?? '',
        activities:
          activities === undefined
            ? (existing?.activities ?? [])
            : mergeActivities(existing?.activities ?? [], activities),
        durableSequence: Math.max(existing?.durableSequence ?? 0, durableSequence ?? 0),
        stateVersion: Math.max(existing?.stateVersion ?? 0, stateVersion),
        progressVersion: existing?.progressVersion ?? 0,
        subscriptionId: TERMINAL_RUN_STATUSES.has(status) ? null : (existing?.subscriptionId ?? null),
        errorMessage: errorMessage ?? existing?.errorMessage ?? null,
        updatedAt: Date.now(),
      };
      runs.set(runId, next);

      const sessions = new Map(state.sessions);
      const session = sessions.get(sessionId) ?? emptySession(sessionId);
      // Only the Run that owns the Session pointer may clear it, and a newer
      // Run that already owns the pointer is never replaced by an older one. A
      // free pointer is only claimed by a current observation, never by stale
      // batch reconciliation.
      let activeRunId = session.activeRunId;
      if (TERMINAL_RUN_STATUSES.has(status)) {
        if (activeRunId === runId) activeRunId = null;
      } else if (activeRunId === runId) {
        // Still owning the pointer: refresh it below.
      } else if (activeRunId === null && claimActive) {
        activeRunId = runId;
      }
      if (activeRunId !== session.activeRunId || !state.sessions.has(sessionId)) {
        sessions.set(sessionId, { ...session, activeRunId });
      }

      // Mirror the live Run into the Session activity projection so the
      // sidebar reflects status without waiting for the next snapshot. The
      // projection describes the newest Run only: a stale observation about an
      // older Run must not rewrite those fields or clear a newer pointer.
      const meta = state.sessionMeta.get(sessionId);
      let sessionMeta = state.sessionMeta;
      const mirrorsLastRun =
        meta !== undefined &&
        (meta.lastRunId === runId || meta.lastRunId == null || claimActive);
      if (meta !== undefined && mirrorsLastRun) {
        const nextMetaActiveRunId = TERMINAL_RUN_STATUSES.has(status)
          ? meta.activeRunId === runId || meta.activeRunId == null
            ? null
            : meta.activeRunId
          : activeRunId === runId
            ? runId
            : (meta.activeRunId ?? null);
        sessionMeta = new Map(state.sessionMeta);
        sessionMeta.set(sessionId, {
          ...meta,
          lastRunId: runId,
          lastRunStatus: status,
          lastRunStateVersion: Math.max(meta.lastRunStateVersion ?? 0, stateVersion),
          activeRunId: nextMetaActiveRunId,
        });
      }

      return { runs, sessions, sessionMeta };
    });
  },

  // Compatibility wrapper used by the Chat page when it hands its current view
  // of a Run back to the shared projection.
  saveRunSnapshot: (input) => {
    get().applyRunObservation(input);
  },

  applyDurableEvent: ({ runId, sequence, status, stateVersion, activities }) => {
    const run = get().runs.get(runId);
    if (run === undefined) return;
    if (TERMINAL_RUN_STATUSES.has(run.status)) return;
    if (sequence <= run.durableSequence) return;
    const runs = new Map(get().runs);
    runs.set(runId, {
      ...run,
      status: status ?? run.status,
      activities: mergeActivities(run.activities, activities),
      durableSequence: sequence,
      stateVersion: Math.max(run.stateVersion, stateVersion ?? 0),
      updatedAt: Date.now(),
    });
    set({ runs });
  },

  // A Progress Snapshot restores accumulated output after a reconnect. Older
  // snapshots than what we already applied are ignored so a late response from
  // a previous connection cannot roll the output back.
  applyProgressSnapshot: ({ runId, progressVersion, accumulatedOutput, lastDurableSequence }) => {
    const run = get().runs.get(runId);
    if (run === undefined) return false;
    if (TERMINAL_RUN_STATUSES.has(run.status)) return false;
    if (progressVersion <= run.progressVersion) return false;
    const runs = new Map(get().runs);
    runs.set(runId, {
      ...run,
      outputBuffer: accumulatedOutput,
      progressVersion,
      durableSequence: Math.max(run.durableSequence, lastDurableSequence),
      updatedAt: Date.now(),
    });
    set({ runs });
    return true;
  },

  applyProgressDelta: ({ runId, progressVersion, delta }) => {
    const run = get().runs.get(runId);
    if (run === undefined) return false;
    if (TERMINAL_RUN_STATUSES.has(run.status)) return false;
    if (progressVersion <= run.progressVersion) return false;
    const runs = new Map(get().runs);
    runs.set(runId, {
      ...run,
      outputBuffer: run.outputBuffer + delta,
      progressVersion,
      updatedAt: Date.now(),
    });
    set({ runs });
    return true;
  },

  finishRun: (runId, status, errorMessage = null) => {
    const run = get().runs.get(runId);
    if (run === undefined) return;
    get().applyRunObservation({
      runId,
      sessionId: run.sessionId,
      status,
      errorMessage,
    });
  },

  clearRunBuffers: (runId) => {
    const run = get().runs.get(runId);
    if (run === undefined) return;
    const runs = new Map(get().runs);
    runs.set(runId, { ...run, outputBuffer: '', activities: [] });
    set({ runs });
  },

  registerSubscription: (runId, subscriptionId) => {
    const run = get().runs.get(runId);
    if (run === undefined) return false;
    // One live stream per Run; a second attempt for the same Run is rejected so
    // duplicate SSE connections cannot double-apply ephemeral deltas.
    if (run.subscriptionId !== null && run.subscriptionId !== subscriptionId) return false;
    if (run.subscriptionId === subscriptionId) return true;
    const runs = new Map(get().runs);
    runs.set(runId, { ...run, subscriptionId });
    set({ runs });
    return true;
  },

  clearSubscription: (runId, subscriptionId) => {
    const run = get().runs.get(runId);
    if (run === undefined) return;
    if (run.subscriptionId !== subscriptionId) return;
    const runs = new Map(get().runs);
    runs.set(runId, { ...run, subscriptionId: null });
    set({ runs });
  },

  runFor: (runId) => get().runs.get(runId),

  activeRunFor: (sessionId) => {
    const session = get().sessions.get(sessionId);
    if (session?.activeRunId == null) return undefined;
    return get().runs.get(session.activeRunId);
  },

  replaceSessionMeta: (meta) => {
    const sessionMeta = new Map<string, SessionActivityMeta>();
    for (const item of meta) sessionMeta.set(item.sessionId, item);
    set({ sessionMeta });
  },

  applyResultReadable: ({ sessionId, runId, position }) => {
    const meta = get().sessionMeta.get(sessionId);
    if (meta === undefined) {
      // Without server metadata we cannot tell whether the user already read
      // this result; keep the signal locally so the sidebar still shows it.
      const sessionMeta = new Map(get().sessionMeta);
      sessionMeta.set(sessionId, {
        sessionId,
        unreadCount: 1,
        unreadRunId: runId,
        readPosition: 0,
        maxPosition: position,
      });
      set({ sessionMeta });
      return;
    }
    if (position <= meta.readPosition) return;
    const sessionMeta = new Map(get().sessionMeta);
    sessionMeta.set(sessionId, {
      ...meta,
      unreadCount: Math.max(meta.unreadCount, 1),
      unreadRunId: runId,
      maxPosition: Math.max(meta.maxPosition, position),
    });
    set({ sessionMeta });
  },

  markSessionRead: (sessionId, position, server) => {
    const meta = get().sessionMeta.get(sessionId);
    if (meta === undefined) return;
    if (position <= meta.readPosition) return;
    const maxPosition = Math.max(meta.maxPosition, server?.maxPosition ?? 0);
    // The server is authoritative for how much is still unread; without it we
    // can only clear the marker once the loaded position covers every entry.
    const unreadCount =
      server?.unreadCount ?? (maxPosition > position ? Math.max(meta.unreadCount, 1) : 0);
    const unreadRunId =
      unreadCount > 0 ? (server?.unreadRunId ?? meta.unreadRunId ?? null) : null;
    const sessionMeta = new Map(get().sessionMeta);
    sessionMeta.set(sessionId, {
      ...meta,
      readPosition: position,
      maxPosition,
      unreadCount,
      unreadRunId,
    });
    set({ sessionMeta });
  },

  // Identity switch: another user's projections must never leak into a fresh
  // identity scope.
  clearIdentityScope: () =>
    set({
      sessions: new Map(),
      runs: new Map(),
      sessionMeta: new Map(),
      activeSessionId: null,
    }),
}));

function updateSession(
  set: (
    partial:
      | Partial<RunExecutionStore>
      | ((state: RunExecutionStore) => Partial<RunExecutionStore>),
  ) => void,
  sessionId: string,
  update: (session: SessionViewState) => SessionViewState,
): void {
  set((state) => {
    const sessions = new Map(state.sessions);
    const session = sessions.get(sessionId) ?? emptySession(sessionId);
    sessions.set(sessionId, update(session));
    return { sessions };
  });
}

function mergeActivities(
  existing: ChatActivity[],
  incoming: ChatActivity[],
): ChatActivity[] {
  if (incoming.length === 0) return existing;
  const byKey = new Map<string, ChatActivity>();
  for (const activity of [...existing, ...incoming]) {
    byKey.set(activityKey(activity), activity);
  }
  return sortActivities([...byKey.values()]);
}

function activityKey(activity: ChatActivity): string {
  const record = activity as { id?: string; sequence?: number; kind?: string };
  if (typeof record.id === 'string') return `id:${record.id}`;
  return `${record.kind ?? 'activity'}:${String(record.sequence ?? '')}`;
}

export default useRunExecutionStore;
