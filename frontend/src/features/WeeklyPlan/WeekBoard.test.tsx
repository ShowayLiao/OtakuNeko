import { DndContext } from '@dnd-kit/core';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { LibraryItem } from '@/services/v2/types';

import { WeekBoard } from './WeekBoard';
import { buildWeekDays } from './week';
import type { WeekPlanCard, WeekScheduleItem } from './model';

function makeMedia(): LibraryItem {
  return {
    library_item_id: 'li-1',
    tenant_id: 'tenant-1',
    owner_id: 'owner-1',
    media_id: 'media-1',
    status: 'in_progress',
    rating: null,
    notes: null,
    source: 'local',
    revision: 1,
    tags: [],
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
    media_title: '测试作品',
    display_title: '测试作品',
    media_type: 'anime',
    entity_kind: 'work',
    custom_title: null,
    media_title_source: 'local',
    pinned: false,
    cover_url: null,
    progress: null,
    community_rating: null,
    bangumi_id: null,
  };
}

describe('WeekBoard', () => {
  it('按来源区分展示观看计划、顺延后的个人日程和日历事件并支持来源筛选', () => {
    const days = buildWeekDays(new Date(2026, 10, 30), 3); // 11/30 - 12/02
    const plans: WeekPlanCard[] = [
      {
        planId: 'plan-1',
        mediaId: 'media-1',
        date: '2026-11-30',
        period: '晚上',
        episodeLabel: '第 1 集',
        revision: 1,
      },
    ];
    const schedules: WeekScheduleItem[] = [
      {
        id: 'personal:sched-1',
        source: 'personal_schedule',
        sourceLabel: '个人日程',
        title: '整理书架',
        date: '2026-12-01',
        timeLabel: '20:00',
        durationLabel: '45 分钟',
        timeZone: 'Asia/Shanghai',
        status: 'active',
        sortKey: '2026-12-01T20:00:0:sched-1',
      },
      {
        id: 'calendar:cal-1:0',
        source: 'calendar_entry',
        sourceLabel: '日历事件',
        title: '线上座谈',
        date: '2026-11-30',
        timeLabel: '19:00',
        durationLabel: '60 分钟',
        timeZone: 'Asia/Shanghai',
        status: 'confirmed',
        sortKey: '2026-11-30T19:00:1:cal-1:0',
      },
    ];
    const onSourceFilterChange = vi.fn();

    render(
      <DndContext>
        <WeekBoard
          days={days}
          plans={plans}
          schedules={schedules}
          sourceFilter="all"
          sourceCounts={{ all: 3, watch: 1, personal_schedule: 1, calendar_entry: 1 }}
          onSourceFilterChange={onSourceFilterChange}
          mediaById={new Map([['media-1', makeMedia()]])}
          dayCount={3}
          deletingPlanIds={new Set()}
          onAddPlan={vi.fn()}
          onDeletePlan={vi.fn()}
        />
      </DndContext>,
    );

    const monday = screen.getByRole('region', { name: /周一 11\/30/ });
    expect(within(monday).getByText('2项')).toBeTruthy();
    expect(within(monday).getByText('测试作品')).toBeTruthy();
    expect(within(monday).getByText('观看计划')).toBeTruthy();
    expect(within(monday).getByText('线上座谈')).toBeTruthy();
    expect(within(monday).getByText('日历事件')).toBeTruthy();

    const tuesday = screen.getByRole('region', { name: /周二 12\/1/ });
    expect(within(tuesday).getByText('1项')).toBeTruthy();
    expect(within(tuesday).getByText('整理书架')).toBeTruthy();
    expect(within(tuesday).getByText('个人日程')).toBeTruthy();
    expect(within(tuesday).getByText('45 分钟 · Asia/Shanghai')).toBeTruthy();

    const tabs = screen.getByRole('tablist', { name: '来源筛选' });
    fireEvent.click(within(tabs).getByRole('tab', { name: /个人日程/ }));
    expect(onSourceFilterChange).toHaveBeenCalledWith('personal_schedule');
  });
});
