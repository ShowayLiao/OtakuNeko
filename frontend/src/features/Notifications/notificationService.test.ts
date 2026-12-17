import { beforeEach, describe, expect, it, vi } from 'vitest';
import { notificationService, type NotificationRecord } from './notificationService';

let shown: NotificationRecord[] = [];
let closed: string[] = [];
let epoch = 0;

function useEpoch(): number {
  epoch += 1;
  notificationService.setIdentityEpoch(epoch);
  return epoch;
}

function input(dedupeKey: string, source = 'chat') {
  return {
    type: 'success' as const,
    title: '回复已完成',
    description: '会话标题',
    source,
    dedupeKey,
    duration: 5000,
  };
}

beforeEach(() => {
  // Reset the previous test's visible notifications before observing this one.
  useEpoch();
  shown = [];
  closed = [];
  notificationService.setSink((record) => {
    shown.push(record);
    return { close: () => closed.push(record.id) };
  });
});

describe('notificationService', () => {
  it('shows the same business fact once per identity scope', () => {
    notificationService.notify(input('run-1:succeeded'));
    notificationService.notify(input('run-1:succeeded'));

    expect(shown).toHaveLength(1);
    expect(notificationService.visibleCount()).toBe(1);

    // A different identity is a different dedupe scope.
    useEpoch();
    notificationService.setSink((record) => {
      shown.push(record);
      return { close: () => closed.push(record.id) };
    });
    notificationService.notify(input('run-1:succeeded'));

    expect(shown).toHaveLength(2);
  });

  it('keeps at most three notifications visible and promotes from a bounded queue', () => {
    for (let index = 0; index < 8; index += 1) {
      notificationService.notify(input(`run-${index}:succeeded`));
    }

    expect(notificationService.visibleCount()).toBe(3);
    expect(shown).toHaveLength(3);

    // Releasing the visible entries promotes what the bounded queue kept.
    for (const record of [...shown.slice(0, 3)]) {
      notificationService.release(record.id);
    }

    expect(notificationService.visibleCount()).toBe(3);
    expect(shown).toHaveLength(6);
    // The bounded queue keeps the newest pending entries and evicts older ones
    // instead of accumulating an unbounded backlog.
    expect(shown.map((record) => record.dedupeKey)).toEqual([
      'run-0:succeeded',
      'run-1:succeeded',
      'run-2:succeeded',
      'run-5:succeeded',
      'run-6:succeeded',
      'run-7:succeeded',
    ]);
  });

  it('clears visible notifications and dedupe state on an identity switch', () => {
    notificationService.notify(input('run-1:succeeded'));
    expect(shown).toHaveLength(1);

    useEpoch();
    notificationService.setSink((record) => {
      shown.push(record);
      return { close: () => closed.push(record.id) };
    });

    expect(closed).toHaveLength(1);
    expect(notificationService.visibleCount()).toBe(0);

    // The old identity's dedupe key must not suppress the new identity's fact.
    notificationService.notify(input('run-1:succeeded'));
    expect(shown).toHaveLength(2);
  });

  it('suppresses a notification another tab already showed', () => {
    const activeEpoch = epoch;
    notificationService.suppressFromOtherTab(`${activeEpoch}:run-1:succeeded`);
    notificationService.notify(input('run-1:succeeded'));

    expect(shown).toHaveLength(0);
  });

  it('marks a hidden tab as seen without showing or broadcasting the fact', () => {
    const visibility = vi
      .spyOn(document, 'visibilityState', 'get')
      .mockReturnValue('hidden');

    notificationService.notify(input('run-hidden:succeeded'));

    // A hidden tab must not consume the visible notification or broadcast that
    // it was shown (the foreground tab would suppress its own Toast).
    expect(shown).toHaveLength(0);
    expect(notificationService.visibleCount()).toBe(0);

    visibility.mockRestore();

    // The business fact is already seen in this tab: replaying it does not
    // toast again, but a different fact still notifies normally.
    notificationService.notify(input('run-hidden:succeeded'));
    expect(shown).toHaveLength(0);

    notificationService.notify(input('run-visible:succeeded'));
    expect(shown).toHaveLength(1);
  });

  it('is generic over business sources and does not depend on Chat', () => {
    notificationService.notify({
      type: 'info',
      title: '数据源同步完成',
      description: 'Bangumi',
      source: 'data-source',
      dedupeKey: 'sync-42',
    });

    expect(shown).toHaveLength(1);
    expect(shown[0]?.source).toBe('data-source');
  });
});
