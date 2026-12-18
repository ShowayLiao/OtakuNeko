import { beforeEach, describe, expect, it } from 'vitest';
import useRunExecutionStore, {
  type RunExecutionState,
  type SessionActivityMeta,
} from '@/stores/useRunExecutionStore';

function resetStore(): void {
  useRunExecutionStore.setState({
    activeSessionId: null,
    sessions: new Map(),
    runs: new Map(),
    sessionMeta: new Map(),
  });
}

function runOf(runId: string): RunExecutionState {
  const run = useRunExecutionStore.getState().runFor(runId);
  if (run === undefined) throw new Error(`missing run ${runId}`);
  return run;
}

function meta(sessionId: string, patch: Partial<SessionActivityMeta> = {}): SessionActivityMeta {
  return {
    sessionId,
    unreadCount: 0,
    readPosition: 0,
    maxPosition: 0,
    ...patch,
  };
}

describe('useRunExecutionStore P0/P3 arbitration', () => {
  beforeEach(resetStore);

  it('ignores an older state_version and accepts a newer one', () => {
    const store = useRunExecutionStore.getState();
    store.applyRunObservation({ runId: 'run-a', sessionId: 'session-a', status: 'running', stateVersion: 3 });
    store.applyRunObservation({ runId: 'run-a', sessionId: 'session-a', status: 'running', stateVersion: 2 });

    expect(runOf('run-a').stateVersion).toBe(3);

    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'succeeded',
      stateVersion: 4,
    });
    expect(runOf('run-a').status).toBe('succeeded');
    expect(runOf('run-a').stateVersion).toBe(4);
  });

  it('never revives a confirmed terminal Run from a stale response', () => {
    const store = useRunExecutionStore.getState();
    store.applyRunObservation({ runId: 'run-a', sessionId: 'session-a', status: 'running', stateVersion: 1 });
    store.applyRunObservation({ runId: 'run-a', sessionId: 'session-a', status: 'succeeded', stateVersion: 2 });
    store.applyRunObservation({ runId: 'run-a', sessionId: 'session-a', status: 'running', stateVersion: 1 });

    expect(runOf('run-a').status).toBe('succeeded');
    expect(runOf('run-a').stateVersion).toBe(2);
  });

  it('keeps timed_out as a first-class terminal status', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([meta('session-a')]);
    store.beginRun({ runId: 'run-a', sessionId: 'session-a', stateVersion: 1 });
    store.applyRunObservation({
      runId: 'run-a',
      sessionId: 'session-a',
      status: 'timed_out',
      stateVersion: 2,
      errorMessage: 'run timed out',
    });

    expect(runOf('run-a').status).toBe('timed_out');
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBeNull();
    expect(useRunExecutionStore.getState().sessionMeta.get('session-a')?.lastRunStatus).toBe('timed_out');

    store.applyRunObservation({ runId: 'run-a', sessionId: 'session-a', status: 'running', stateVersion: 1 });
    expect(runOf('run-a').status).toBe('timed_out');
  });

  it('does not let an old Run terminal clear the pointer of a newer Run', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-old', sessionId: 'session-a', stateVersion: 1 });
    store.applyRunObservation({ runId: 'run-old', sessionId: 'session-a', status: 'running', stateVersion: 2 });
    store.beginRun({ runId: 'run-new', sessionId: 'session-a', stateVersion: 1 });
    store.applyRunObservation({ runId: 'run-new', sessionId: 'session-a', status: 'running', stateVersion: 2 });

    store.applyRunObservation({
      runId: 'run-old',
      sessionId: 'session-a',
      status: 'cancelled',
      stateVersion: 3,
    });

    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe('run-new');
    expect(runOf('run-old').status).toBe('cancelled');

    store.applyRunObservation({
      runId: 'run-new',
      sessionId: 'session-a',
      status: 'succeeded',
      stateVersion: 3,
    });
    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBeNull();
  });

  it('does not let a late observation of an older Run steal the pointer', () => {
    const store = useRunExecutionStore.getState();
    store.beginRun({ runId: 'run-new', sessionId: 'session-a', stateVersion: 1 });
    store.applyRunObservation({ runId: 'run-new', sessionId: 'session-a', status: 'running', stateVersion: 2 });

    store.applyRunObservation({ runId: 'run-old', sessionId: 'session-a', status: 'running', stateVersion: 9 });

    expect(useRunExecutionStore.getState().sessions.get('session-a')?.activeRunId).toBe('run-new');
  });
});

describe('useRunExecutionStore P1/P5 unread projection', () => {
  beforeEach(resetStore);

  it('applies result_readable monotonically and never counts already-read positions', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([meta('session-a', { readPosition: 4, maxPosition: 4 })]);

    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 5 });
    let projection = useRunExecutionStore.getState().sessionMeta.get('session-a');
    expect(projection?.unreadCount).toBe(1);
    expect(projection?.unreadRunId).toBe('run-a');
    expect(projection?.maxPosition).toBe(5);
    expect(projection?.readPosition).toBe(4);

    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 3 });
    projection = useRunExecutionStore.getState().sessionMeta.get('session-a');
    expect(projection?.unreadRunId).toBe('run-a');
    expect(projection?.maxPosition).toBe(5);
  });

  it('marks read monotonically, so a stale acknowledge cannot revive unread', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([
      meta('session-a', { readPosition: 2, maxPosition: 6, unreadCount: 1, unreadRunId: 'run-a' }),
    ]);

    store.markSessionRead('session-a', 6);
    let projection = useRunExecutionStore.getState().sessionMeta.get('session-a');
    expect(projection?.readPosition).toBe(6);
    expect(projection?.unreadCount).toBe(0);
    expect(projection?.unreadRunId).toBeNull();

    store.markSessionRead('session-a', 4);
    projection = useRunExecutionStore.getState().sessionMeta.get('session-a');
    expect(projection?.readPosition).toBe(6);
  });

  it('keeps a local unread signal before the server projection arrives', () => {
    const store = useRunExecutionStore.getState();
    store.applyResultReadable({ sessionId: 'session-a', runId: 'run-a', position: 1 });

    const projection = useRunExecutionStore.getState().sessionMeta.get('session-a');
    expect(projection?.unreadCount).toBe(1);
    expect(projection?.unreadRunId).toBe('run-a');
  });

  it('replaces the whole server projection and clears it on identity switch', () => {
    const store = useRunExecutionStore.getState();
    store.replaceSessionMeta([meta('session-a'), meta('session-b', { unreadCount: 2 })]);
    expect(useRunExecutionStore.getState().sessionMeta.size).toBe(2);

    store.replaceSessionMeta([meta('session-b')]);
    expect(useRunExecutionStore.getState().sessionMeta.has('session-a')).toBe(false);

    store.clearIdentityScope();
    expect(useRunExecutionStore.getState().sessionMeta.size).toBe(0);
  });
});
