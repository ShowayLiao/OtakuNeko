import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentApplicationEvent } from '@/services/agent/client';
import {
  handleChatApplicationEvent,
  openNotificationSession,
  type ChatNotificationContext,
} from './chatNotificationPolicy';
import { notificationService } from './notificationService';

function event(
  eventType: string,
  payload: Record<string, unknown>,
  sessionId: string | null = 'session-a',
): AgentApplicationEvent {
  return {
    schema_version: '1.0',
    sequence: 1,
    event_id: `event-${eventType}`,
    event_type: eventType,
    source: 'journal',
    subject_id: 'run-a',
    occurred_at: '2026-11-25T00:00:00Z',
    session_id: sessionId,
    payload,
  };
}

const stateEvent = (status: string) =>
  event('run.state', { run_id: 'run-a', session_id: 'session-a', status });

const readableEvent = () =>
  event('run.result_readable', {
    run_id: 'run-a',
    session_id: 'session-a',
    position: 2,
    state_version: 4,
  });

function context(overrides: Partial<ChatNotificationContext> = {}): ChatNotificationContext {
  return {
    identityEpoch: 1,
    activeSessionId: 'session-b',
    chatPageVisible: true,
    documentVisible: true,
    sessionTitle: (sessionId) => `title:${sessionId}`,
    openSession: vi.fn(),
    ...overrides,
  };
}

beforeEach(() => {
  notificationService.setSink(null);
  notificationService.setIdentityEpoch(Date.now() + Math.random());
  vi.spyOn(notificationService, 'notify').mockClear();
});

describe('chatNotificationPolicy', () => {
  it('notifies when a background Session result becomes readable', () => {
    handleChatApplicationEvent(readableEvent(), context());

    expect(notificationService.notify).toHaveBeenCalledTimes(1);
    expect(notificationService.notify).toHaveBeenCalledWith(
      expect.objectContaining({
        type: 'success',
        title: '回复已完成',
        description: 'title:session-a',
        dedupeKey: 'run-a:succeeded',
        action: { label: '查看对话', sessionId: 'session-a' },
      }),
    );
  });

  it('stays silent when the user is looking at that Session', () => {
    handleChatApplicationEvent(
      readableEvent(),
      context({ activeSessionId: 'session-a', documentVisible: true }),
    );
    handleChatApplicationEvent(
      stateEvent('failed'),
      context({ activeSessionId: 'session-a', documentVisible: true }),
    );

    expect(notificationService.notify).not.toHaveBeenCalled();
  });

  it('notifies while the tab is hidden, even for the active Session', () => {
    handleChatApplicationEvent(
      readableEvent(),
      context({ activeSessionId: 'session-a', documentVisible: false }),
    );

    expect(notificationService.notify).toHaveBeenCalledTimes(1);
  });

  it('notifies from another page because the result was not on screen', () => {
    handleChatApplicationEvent(
      stateEvent('failed'),
      context({ activeSessionId: 'session-a', chatPageVisible: false }),
    );

    expect(notificationService.notify).toHaveBeenCalledTimes(1);
    expect(notificationService.notify).toHaveBeenCalledWith(
      expect.objectContaining({ type: 'error', title: '回复失败' }),
    );
  });

  it('maps failed and timed_out to failure notifications and ignores cancel', () => {
    const failed = context();
    handleChatApplicationEvent(stateEvent('failed'), failed);
    handleChatApplicationEvent(stateEvent('timed_out'), failed);
    handleChatApplicationEvent(stateEvent('cancelled'), failed);
    handleChatApplicationEvent(stateEvent('succeeded'), failed);
    handleChatApplicationEvent(stateEvent('running'), failed);

    expect(notificationService.notify).toHaveBeenCalledTimes(2);
    expect(notificationService.notify).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({ type: 'error', title: '回复失败' }),
    );
    expect(notificationService.notify).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ type: 'warning', title: '回复超时' }),
    );
  });

  it('falls back to a generic title when the Session title is unknown', () => {
    handleChatApplicationEvent(
      readableEvent(),
      context({ sessionTitle: () => null }),
    );

    expect(notificationService.notify).toHaveBeenCalledWith(
      expect.objectContaining({ description: '对话' }),
    );
  });

  it('drops events that carry no Run identity', () => {
    handleChatApplicationEvent(event('run.state', { status: 'failed' }), context());

    expect(notificationService.notify).not.toHaveBeenCalled();
  });

  it('opens the target Session only for the identity that produced the action', () => {
    const openSession = vi.fn();
    openNotificationSession({ identityEpoch: 1, openSession }, 'session-a', 1);
    expect(openSession).toHaveBeenCalledWith('session-a');

    openNotificationSession({ identityEpoch: 2, openSession }, 'session-a', 1);
    expect(openSession).toHaveBeenCalledTimes(1);
  });
});
