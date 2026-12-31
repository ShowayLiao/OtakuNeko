import { describe, expect, it } from 'vitest';

import type { PersonalSchedule } from '@/services/v2/personal';
import type { CalendarEntry, MediaPlan } from '@/services/v2/types';

import {
  buildWeekPlanCards,
  buildWeekScheduleItems,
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

function makeSchedule(overrides: Partial<PersonalSchedule> = {}): PersonalSchedule {
  return {
    schedule_id: 'sched-1',
    title: '整理书架',
    schedule_kind: 'once',
    starts_at: '2026-12-01T12:00:00Z',
    local_start: '2026-12-01T20:00:00+08:00',
    duration_minutes: 45,
    time_zone: 'Asia/Shanghai',
    repeat_rule: null,
    deadline_at: null,
    local_deadline: null,
    status: 'active',
    goal_id: null,
    version: 2,
    created_at: '2026-11-29T00:00:00Z',
    updated_at: '2026-11-30T00:00:00Z',
    ...overrides,
  };
}

function makeCalendarEntry(overrides: Partial<CalendarEntry> = {}): CalendarEntry {
  return {
    entry_id: 'cal-1',
    tenant_id: 'tenant-1',
    owner_id: 'owner-1',
    media_id: null,
    media_plan_id: null,
    event_kind: 'user_event',
    title: '线上座谈',
    starts_at: '2026-11-30T16:30:00Z',
    ends_at: '2026-11-30T17:30:00Z',
    timezone: 'Asia/Shanghai',
    recurrence_rule: null,
    status: 'confirmed',
    proposal_ref: null,
    revision: 1,
    confirmed_at: '2026-11-29T00:00:00Z',
    occurrences: [{ starts_at: '2026-11-30T16:30:00Z', ends_at: '2026-11-30T17:30:00Z' }],
    ...overrides,
  };
}

describe('buildWeekScheduleItems', () => {
  const dateKeys = new Set(['2026-11-30', '2026-12-01']);

  it('保留顺延后的个人日程（按自身时区与时长）并过滤已取消项', () => {
    const items = buildWeekScheduleItems(
      [
        makeSchedule({
          schedule_id: 'postponed',
          title: '整理书架',
          local_start: '2026-12-01T20:00:00+08:00',
          duration_minutes: 45,
          time_zone: 'Asia/Shanghai',
        }),
        makeSchedule({ schedule_id: 'cancelled', status: 'cancelled' }),
        makeSchedule({
          schedule_id: 'out-of-week',
          local_start: '2026-12-08T20:00:00+08:00',
        }),
      ],
      [],
      dateKeys,
      new Set(),
    );

    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      source: 'personal_schedule',
      sourceLabel: '个人日程',
      title: '整理书架',
      date: '2026-12-01',
      timeLabel: '20:00',
      durationLabel: '45 分钟',
      timeZone: 'Asia/Shanghai',
    });
  });

  it('日历事件按时区跨日换算，并跳过已关联可见观看计划的重复项', () => {
    const items = buildWeekScheduleItems(
      [],
      [
        // UTC 2026-11-30T16:30Z -> Asia/Shanghai 2026-12-01 00:30
        makeCalendarEntry({ entry_id: 'cal-cross-day', title: '跨日提醒' }),
        makeCalendarEntry({
          entry_id: 'cal-dup',
          title: '重复观看计划',
          media_plan_id: 'plan-1',
        }),
        makeCalendarEntry({ entry_id: 'cal-cancelled', status: 'cancelled' }),
      ],
      dateKeys,
      new Set(['plan-1']),
    );

    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      source: 'calendar_entry',
      sourceLabel: '日历事件',
      title: '跨日提醒',
      date: '2026-12-01',
      timeLabel: '00:30',
      durationLabel: '60 分钟',
      timeZone: 'Asia/Shanghai',
    });
  });
});
