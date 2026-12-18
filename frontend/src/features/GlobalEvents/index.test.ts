import { describe, expect, it } from 'vitest';
import {
  CHAT_RESULT_READABLE_EVENT,
  sessionMetaFromActivity,
  toExecutionStatus,
} from './projection';
import type { AgentSessionActivity } from '@/services/agent/client';

describe('GlobalEvents projection helpers', () => {
  it('keeps timed_out distinct from failed', () => {
    expect(toExecutionStatus('timed_out')).toBe('timed_out');
    expect(toExecutionStatus('failed')).toBe('failed');
    expect(toExecutionStatus('cancelled')).toBe('cancelled');
  });

  it('maps every non-terminal Journal status onto an active projection', () => {
    for (const status of [
      'queued',
      'running',
      'waiting_child',
      'waiting_reconciliation',
      'interrupted',
      'recovering',
    ]) {
      expect(toExecutionStatus(status)).not.toBeNull();
      expect(['succeeded', 'failed', 'cancelled', 'timed_out']).not.toContain(
        toExecutionStatus(status),
      );
    }
  });

  it('keeps waiting_reconciliation distinct from running', () => {
    // A parked Run is alive but blocked on a manual reconcile; showing it as
    // "running" spun the UI forever.
    expect(toExecutionStatus('waiting_reconciliation')).toBe(
      'waiting_reconciliation',
    );
    expect(['succeeded', 'failed', 'cancelled', 'timed_out']).not.toContain(
      toExecutionStatus('waiting_reconciliation'),
    );
  });

  it('ignores statuses it does not understand instead of guessing', () => {
    expect(toExecutionStatus('unknown_future_status')).toBeNull();
  });

  it('carries the server unread watermark into the Session projection', () => {
    const activity: AgentSessionActivity = {
      session_id: 'session-a',
      created_at: '2026-11-25T00:00:00Z',
      title: null,
      fallback_title: '会话标题',
      active_run_id: null,
      read_position: 2,
      max_position: 5,
      unread_count: 2,
      unread_run_id: 'run-a',
      last_run: {
        run_id: 'run-a',
        status: 'succeeded',
        state_version: 6,
        last_durable_sequence: 12,
        updated_at: '2026-11-25T00:01:00Z',
      },
    };

    expect(sessionMetaFromActivity(activity)).toEqual({
      sessionId: 'session-a',
      title: null,
      fallbackTitle: '会话标题',
      createdAt: '2026-11-25T00:00:00Z',
      lastActivityAt: '2026-11-25T00:01:00Z',
      lastRunId: 'run-a',
      lastRunStatus: 'succeeded',
      lastRunStateVersion: 6,
      activeRunId: null,
      unreadCount: 2,
      unreadRunId: 'run-a',
      readPosition: 2,
      maxPosition: 5,
    });
  });

  it('falls back to the Session creation time before any Run exists', () => {
    const activity: AgentSessionActivity = {
      session_id: 'session-new',
      created_at: '2026-11-25T00:00:00Z',
      read_position: 0,
      max_position: 0,
      unread_count: 0,
    };

    const meta = sessionMetaFromActivity(activity);
    expect(meta.lastRunId).toBeNull();
    expect(meta.lastRunStatus).toBeNull();
    expect(meta.lastActivityAt).toBe('2026-11-25T00:00:00Z');
    expect(meta.unreadCount).toBe(0);
  });

  it('exposes a stable event name for the Chat page acknowledgement', () => {
    expect(CHAT_RESULT_READABLE_EVENT).toBe('otakuneko:chat:result-readable');
  });
});
