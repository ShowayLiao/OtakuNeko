import { beforeEach, describe, expect, it } from 'vitest';
import useRunExecutionStore, {
  type RunExecutionState,
} from '@/stores/useRunExecutionStore';
import type { Message } from '@/stores/useChatStore';

function resetStore(): void {
  useRunExecutionStore.setState({
    activeSessionId: null,
    sessions: new Map(),
    runs: new Map(),
    sessionMeta: new Map(),
  });
}

function message(id: string, runId: string, content: string): Message {
  return {
    id,
    role: 'assistant',
    content,
    createdAt: null,
    runId,
  };
}

function runOf(runId: string): RunExecutionState {
  const run = useRunExecutionStore.getState().runFor(runId);
  if (run === undefined) throw new Error(`missing run ${runId}`);
  return run;
}

describe('useRunExecutionStore', () => {
  beforeEach(resetStore);

  it('keeps each Session projection when switching away and back', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.appendSessionMessage('session-a', message('m-a', 'run-a', 'A answer'));
    store.setSessionDraft('session-a', 'draft A');
    store.setActiveSession('session-b');

    store.beginRun({ runId: 'run-b', sessionId: 'session-b' });
    store.appendSessionMessage('session-b', message('m-b', 'run-b', 'B answer'));

    expect(useRunExecutionStore.getState().activeSessionId).toBe('session-b');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.messages).toHaveLength(1);
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.draft).toBe('draft A');
    expect(useRunExecutionStore.getState().sessions.get('session-b')?.messages).toHaveLength(1);
    // Switching never terminates or forgets another Session's Run.
    expect(runOf('run-a').status).toBe('running');
    expect(runOf('run-b').status).toBe('running');

    useRunExecutionStore.getState().setActiveSession('session-a');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.messages[0]?.content).toBe(
      'A answer',
    );
  });

  it('attributes events to their own Run and Session only', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.beginRun({ runId: 'run-b', sessionId: 'session-b' });

    store.applyDurableEvent({
      runId: 'run-a',
      sequence: 3,
      status: 'waiting_approval',
      activities: [{ kind: 'tool', sequence: 3 } as never],
    });

    expect(runOf('run-a').status).toBe('waiting_approval');
    expect(runOf('run-a').activities).toHaveLength(1);
    expect(runOf('run-b').status).toBe('running');
    expect(runOf('run-b').activities).toHaveLength(0);
    expect(useRunExecutionStore.getState().sessions.get('session-b')?.messages).toHaveLength(0);
  });

  it('ignores stale or duplicated durable sequences', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.applyDurableEvent({
      runId: 'run-a',
      sequence: 5,
      status: 'running',
      activities: [{ kind: 'model', sequence: 5 } as never],
    });
    store.applyDurableEvent({
      runId: 'run-a',
      sequence: 4,
      status: 'running',
      activities: [{ kind: 'model', sequence: 4 } as never],
    });
    store.applyDurableEvent({
      runId: 'run-a',
      sequence: 5,
      status: 'running',
      activities: [{ kind: 'model', sequence: 5 } as never],
    });

    expect(runOf('run-a').durableSequence).toBe(5);
    expect(runOf('run-a').activities).toHaveLength(1);
  });

  it('recovers accumulated output from a progress snapshot and rejects stale ones', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.applyProgressDelta({ runId: 'run-a', progressVersion: 1, delta: 'hel' });
    expect(runOf('run-a').outputBuffer).toBe('hel');

    // Reconnect: a snapshot is authoritative for the accumulated text.
    expect(
      store.applyProgressSnapshot({
        runId: 'run-a',
        progressVersion: 3,
        accumulatedOutput: 'hello world',
        lastDurableSequence: 7,
      }),
    ).toBe(true);
    expect(runOf('run-a').outputBuffer).toBe('hello world');
    expect(runOf('run-a').durableSequence).toBe(7);

    // A response from the previous (slower) connection must not roll back.
    expect(
      store.applyProgressSnapshot({
        runId: 'run-a',
        progressVersion: 2,
        accumulatedOutput: 'hel',
        lastDurableSequence: 7,
      }),
    ).toBe(false);
    expect(runOf('run-a').outputBuffer).toBe('hello world');

    // Deltas continue exactly after the snapshot version.
    expect(store.applyProgressDelta({ runId: 'run-a', progressVersion: 4, delta: '!' })).toBe(true);
    expect(store.applyProgressDelta({ runId: 'run-a', progressVersion: 3, delta: 'X' })).toBe(false);
    expect(runOf('run-a').outputBuffer).toBe('hello world!');
  });

  it('never applies ephemeral progress after the Run is terminal', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.applyProgressDelta({ runId: 'run-a', progressVersion: 1, delta: 'partial' });
    store.finishRun('run-a', 'succeeded');

    expect(store.applyProgressDelta({ runId: 'run-a', progressVersion: 2, delta: ' late' })).toBe(
      false,
    );
    expect(
      store.applyProgressSnapshot({
        runId: 'run-a',
        progressVersion: 3,
        accumulatedOutput: 'late',
        lastDurableSequence: 1,
      }),
    ).toBe(false);
    expect(runOf('run-a').status).toBe('succeeded');
    expect(runOf('run-a').outputBuffer).toBe('partial');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBeNull();
  });

  it('keeps one live subscription per Run', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });

    expect(store.registerSubscription('run-a', 'sub-1')).toBe(true);
    expect(store.registerSubscription('run-a', 'sub-2')).toBe(false);
    expect(store.registerSubscription('run-a', 'sub-1')).toBe(true);
    expect(runOf('run-a').subscriptionId).toBe('sub-1');

    store.clearSubscription('run-a', 'sub-2');
    expect(runOf('run-a').subscriptionId).toBe('sub-1');
    store.clearSubscription('run-a', 'sub-1');
    expect(runOf('run-a').subscriptionId).toBeNull();
  });

  it('keeps two Runs of the same Session distinct by Run identity', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-1', sessionId: 'session-a' });
    store.finishRun('run-1', 'failed', 'boom');
    store.beginRun({ runId: 'run-2', sessionId: 'session-a', retryOfRunId: 'run-1' });

    store.replaceRunMessage('session-a', message('m-2', 'run-2', 'second attempt'));
    expect(runOf('run-1').status).toBe('failed');
    expect(runOf('run-1').errorMessage).toBe('boom');
    expect(runOf('run-2').retryOfRunId).toBe('run-1');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe('run-2');
  });

  it('saves an authoritative Run snapshot without losing cached activities', () => {
    const store = useRunExecutionStore.getState();
    store.saveRunSnapshot({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'running',
      activities: [{ kind: 'tool', sequence: 1 } as never],
      durableSequence: 2,
    });
    store.saveRunSnapshot({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'waiting_approval',
      activities: [{ kind: 'approval', sequence: 3 } as never],
      durableSequence: 3,
    });

    expect(runOf('run-a').status).toBe('waiting_approval');
    expect(runOf('run-a').durableSequence).toBe(3);
    expect(runOf('run-a').activities).toHaveLength(2);
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe('run-a');

    // Terminal snapshot clears the Session's active Run pointer.
    store.saveRunSnapshot({ runId: 'run-a', sessionId: 'session-a', status: 'succeeded' });
    expect(runOf('run-a').status).toBe('succeeded');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBeNull();
  });

  it('clears every projection on identity switch', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.appendSessionMessage('session-a', message('m-a', 'run-a', 'A'));

    store.clearIdentityScope();

    const state = useRunExecutionStore.getState();
    expect(state.sessions.size).toBe(0);
    expect(state.runs.size).toBe(0);
    expect(state.activeSessionId).toBeNull();
  });
});

function metaOf(sessionId: string) {
  const meta = useRunExecutionStore.getState().sessionMeta.get(sessionId);
  if (meta === undefined) throw new Error(`missing session meta ${sessionId}`);
  return meta;
}

describe('useRunExecutionStore authoritative arbitration', () => {
  beforeEach(resetStore);

  it('never revives a confirmed terminal Run from a stale running observation', () => {
    const store = useRunExecutionStore.getState();
    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'succeeded',
      stateVersion: 5,
    });
    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'running',
      stateVersion: 4,
    });

    expect(runOf('run-a').status).toBe('succeeded');
    expect(runOf('run-a').stateVersion).toBe(5);
  });

  it('ignores an out-of-order observation with an older state_version', () => {
    const store = useRunExecutionStore.getState();
    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'waiting_approval',
      stateVersion: 5,
    });
    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'running',
      stateVersion: 3,
    });

    expect(runOf('run-a').status).toBe('waiting_approval');
  });

  it('does not let an older Run terminal clear a newer Run pointer', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-1', sessionId: 'session-a' });
    store.beginRun({ runId: 'run-2', sessionId: 'session-a' });

    // The retried Run finishes while the new attempt is still running.
    store.applyRunObservation({
      runId: 'run-1',
      sessionId: 'session-a',
      status: 'failed',
      stateVersion: 7,
    });

    expect(runOf('run-1').status).toBe('failed');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe('run-2');
  });

  it('does not let stale batch arbitration claim a free Session pointer', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([
      {
        sessionId: 'session-a',
        unreadCount: 0,
        readPosition: 0,
        maxPosition: 0,
        lastRunId: 'run-new',
        lastRunStatus: 'succeeded',
      },
    ]);

    // Batch status reconciliation of an older Run refreshes the Run entry but
    // must not take a pointer the server already left empty, and must not
    // rewrite the newest-Run projection.
    store.applyRunObservation({
      runId: 'run-old',
      sessionId: 'session-a',
      status: 'running',
      stateVersion: 2,
      claimActive: false,
    });

    expect(
      useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId ?? null,
    ).toBeNull();
    expect(metaOf('session-a').lastRunId).toBe('run-new');
    expect(metaOf('session-a').lastRunStatus).toBe('succeeded');
  });

  it('lets a live observation claim a free pointer but never clears another Run', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([
      { sessionId: 'session-a', unreadCount: 0, readPosition: 0, maxPosition: 0 },
    ]);
    store.applyRunObservation({
      runId: 'run-live',
      sessionId: 'session-a',
      status: 'running',
      stateVersion: 1,
    });
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe(
      'run-live',
    );

    store.applyRunObservation({
      runId: 'run-other',
      sessionId: 'session-a',
      status: 'succeeded',
      stateVersion: 1,
      claimActive: false,
    });
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe(
      'run-live',
    );
    expect(metaOf('session-a').lastRunId).toBe('run-live');
  });

  it('treats timed_out as terminal and mirrors it into the Session projection', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([
      { sessionId: 'session-a', unreadCount: 0, readPosition: 0, maxPosition: 0 },
    ]);
    store.beginRun({ runId: 'run-a', sessionId: 'session-a' });
    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'timed_out',
      stateVersion: 4,
      errorMessage: null,
    });

    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBeNull();
    expect(metaOf('session-a').lastRunStatus).toBe('timed_out');
    expect(metaOf('session-a').activeRunId).toBeNull();
  });
});

describe('useRunExecutionStore unread projection', () => {
  beforeEach(() => {
    resetStore();
    useRunExecutionStore.getState().replaceSessionMeta([
      { sessionId: 'session-a', unreadCount: 0, readPosition: 0, maxPosition: 0 },
    ]);
  });

  it('raises the unread marker when a result becomes readable', () => {
    const store = useRunExecutionStore.getState();
    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 2 });

    expect(metaOf('session-a').unreadCount).toBe(1);
    expect(metaOf('session-a').unreadRunId).toBe('run-a');
    expect(metaOf('session-a').maxPosition).toBe(2);
  });

  it('never regresses the watermark on replayed or stale events', () => {
    const store = useRunExecutionStore.getState();
    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 4 });
    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 2 });

    expect(metaOf('session-a').maxPosition).toBe(4);

    store.markSessionRead('session-a', 4, { maxPosition: 4, unreadCount: 0 });
    expect(metaOf('session-a').readPosition).toBe(4);
    expect(metaOf('session-a').unreadCount).toBe(0);

    // A late mark-read from another (slower) tab cannot move the cursor back.
    store.markSessionRead('session-a', 2);
    expect(metaOf('session-a').readPosition).toBe(4);

    // A replayed readable event must not resurrect the marker.
    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 3 });
    expect(metaOf('session-a').unreadCount).toBe(0);
  });

  it('keeps the marker while unread entries remain', () => {
    const store = useRunExecutionStore.getState();
    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 5 });

    // The user loaded only part of the Session: entries after position 3 stay unread.
    store.markSessionRead('session-a', 3, {
      maxPosition: 5,
      unreadCount: 2,
      unreadRunId: 'run-a',
    });

    expect(metaOf('session-a').readPosition).toBe(3);
    expect(metaOf('session-a').unreadCount).toBe(2);
    expect(metaOf('session-a').unreadRunId).toBe('run-a');
  });

  it('does not invent a read state without server metadata', () => {
    resetStore();
    useRunExecutionStore.getState().markSessionRead('session-missing', 9);

    expect(useRunExecutionStore.getState().sessionMeta.has('session-missing')).toBe(false);
  });
});
