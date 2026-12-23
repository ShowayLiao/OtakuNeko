import { describe, expect, it } from 'vitest';

import type { MediaPlan } from '@/services/v2/types';

import {
  buildWeekPlanCards,
  defaultWatchPlanPayload,
  hasWatchPlanOnDate,
  planPeriod,
} from './model';

function makePlan(overrides: Partial<MediaPlan> = {}): MediaPlan {
  return {
    plan_id: 'plan-1',
    tenant_id: 'tenant-1',
    owner_id: 'owner-1',
    media_id: 'media-1',
    plan_kind: 'watch',
    payload: { scheduled_date: '2026-11-30', period: 'evening', episode: 3 },
    status: 'planned',
    revision: 4,
    created_at: '2026-11-20T00:00:00Z',
    updated_at: '2026-11-20T00:00:00Z',
    ...overrides,
  };
}

describe('defaultWatchPlanPayload', () => {
  it('有总集数时取下一集，且不超过总数', () => {
    expect(
      defaultWatchPlanPayload(
        { kind: 'episodic', unit_kind: 'episode', current: 11, total: 12 },
        '2026-12-01',
      ),
    ).toEqual({ scheduled_date: '2026-12-01', period: '待定', episode: 12, unit: 'episode' });

    expect(
      defaultWatchPlanPayload(
        { kind: 'episodic', unit_kind: 'episode', current: 12, total: 12 },
        '2026-12-01',
      ).episode,
    ).toBe(12);
  });

  it('没有总集数时取当前 + 1', () => {
    expect(
      defaultWatchPlanPayload(
        { kind: 'episodic', unit_kind: 'episode', current: 3, total: null },
        '2026-12-02',
      ),
    ).toEqual({ scheduled_date: '2026-12-02', period: '待定', episode: 4, unit: 'episode' });
  });

  it('没有进度时从第 1 集开始，单位回落到 episode', () => {
    expect(defaultWatchPlanPayload(null, '2026-12-03')).toEqual({
      scheduled_date: '2026-12-03',
      period: '待定',
      episode: 1,
      unit: 'episode',
    });
    expect(
      defaultWatchPlanPayload(
        { kind: 'completion', unit_kind: '', current: 0, total: null },
        '2026-12-03',
      ).unit,
    ).toBe('episode');
  });

  it('保留进度单位与显式时段', () => {
    expect(
      defaultWatchPlanPayload(
        { kind: 'episodic', unit_kind: 'volume', current: 2, total: 8 },
        '2026-12-04',
        '深夜',
      ),
    ).toEqual({ scheduled_date: '2026-12-04', period: '深夜', episode: 3, unit: 'volume' });
  });
});

describe('planPeriod', () => {
  it('把语言无关时段映射成中文枚举，并原样接受中文枚举', () => {
    expect(planPeriod({ period: 'morning' })).toBe('早上');
    expect(planPeriod({ period: 'afternoon' })).toBe('白天');
    expect(planPeriod({ period: 'evening' })).toBe('晚上');
    expect(planPeriod({ period: 'late_night' })).toBe('深夜');
    expect(planPeriod({ period: '白天' })).toBe('白天');
    expect(planPeriod({ period: '待定' })).toBe('待定');
  });

  it('缺失、空白或未知时段回落到待定', () => {
    expect(planPeriod({})).toBe('待定');
    expect(planPeriod({ period: '   ' })).toBe('待定');
    expect(planPeriod({ period: 'dawn' })).toBe('待定');
    expect(planPeriod({ period: 42 })).toBe('待定');
  });
});

describe('buildWeekPlanCards', () => {
  const dateKeys = new Set(['2026-11-30', '2026-12-01']);

  it('只保留当前日期范围内、未取消的观看计划', () => {
    const cards = buildWeekPlanCards(
      [
        makePlan({ plan_id: 'in-range' }),
        makePlan({
          plan_id: 'out-of-range',
          payload: { scheduled_date: '2026-12-05', period: 'day', episode: 1 },
        }),
        makePlan({ plan_id: 'cancelled', status: 'cancelled' }),
        makePlan({ plan_id: 'other-kind', plan_kind: 'rewatch' }),
        makePlan({ plan_id: 'no-date', payload: { period: 'day', episode: 2 } }),
      ],
      dateKeys,
    );

    expect(cards.map((card) => card.planId)).toEqual(['in-range']);
  });

  it('透出 revision 并映射时段与集数', () => {
    const [card] = buildWeekPlanCards(
      [
        makePlan({
          plan_id: 'plan-9',
          media_id: 'media-9',
          revision: 7,
          payload: { scheduled_date: '2026-12-01', period: 'late_night', episode: 12 },
        }),
      ],
      dateKeys,
    );

    expect(card).toEqual({
      planId: 'plan-9',
      mediaId: 'media-9',
      date: '2026-12-01',
      period: '深夜',
      episodeLabel: '第 12 集',
      revision: 7,
    });
  });

  it('没有集数时显示进度待定', () => {
    const [card] = buildWeekPlanCards(
      [makePlan({ payload: { scheduled_date: '2026-11-30', period: '早上' } })],
      dateKeys,
    );

    expect(card.period).toBe('早上');
    expect(card.episodeLabel).toBe('进度待定');
  });
});

describe('hasWatchPlanOnDate', () => {
  it('同作品同日期存在未取消观看计划时返回 true', () => {
    const plans = [makePlan()];
    expect(hasWatchPlanOnDate(plans, 'media-1', '2026-11-30')).toBe(true);
    expect(hasWatchPlanOnDate(plans, 'media-2', '2026-11-30')).toBe(false);
    expect(hasWatchPlanOnDate(plans, 'media-1', '2026-12-01')).toBe(false);
    expect(hasWatchPlanOnDate([makePlan({ status: 'cancelled' })], 'media-1', '2026-11-30')).toBe(
      false,
    );
  });
});
