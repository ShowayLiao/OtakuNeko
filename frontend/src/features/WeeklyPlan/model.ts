/**
 * 周计划页的数据模型：真实收藏行 / 真实计划到界面数据的映射。
 * 只做展示层整形，不在这里发起请求。
 */

import {
  collectionStatusLabel,
  progressUnitLabelFor,
  type MediaProgressUnit,
} from '@/services/media/displayModel';
import type { PersonalSchedule } from '@/services/v2/personal';
import type { CalendarEntry, LibraryItem, LibraryStatus, MediaPlan } from '@/services/v2/types';

export type LibraryFilter = 'all' | LibraryStatus;

/** 周视图里的一张计划卡片（已按当前周过滤）。 */
export interface WeekPlanCard {
  planId: string;
  mediaId: string;
  /** YYYY-MM-DD */
  date: string;
  /** 早上 / 白天 / 晚上 / 深夜 / 待定 */
  period: string;
  /** 第 N 集 / 进度待定 */
  episodeLabel: string;
  /** 写回（改期/删除）所需的乐观并发版本。 */
  revision: number;
}

/** 可写入观看计划的时段枚举，与 `planPeriod` 的展示值保持一致。 */
export const WATCH_PLAN_PERIODS = ['早上', '白天', '晚上', '深夜', '待定'] as const;
export type WatchPlanPeriod = (typeof WATCH_PLAN_PERIODS)[number];
export const DEFAULT_WATCH_PLAN_PERIOD: WatchPlanPeriod = '待定';

/** 新建观看计划时写入 `payload` 的字段子集。 */
export interface WatchPlanPayload {
  /** 便于直接作为 `planService.create` 的 payload 传入。 */
  [key: string]: unknown;
  scheduled_date: string;
  period: WatchPlanPeriod;
  episode: number;
  unit: string;
}

/**
 * 默认排期集数：有总集数时取 min(当前+1, 总数)，否则取 max(当前+1, 1)。
 * 单位沿用作品进度单位（缺失时按「集」）。
 */
export function defaultWatchPlanPayload(
  progress: LibraryItem['progress'],
  scheduledDate: string,
  period: WatchPlanPeriod = DEFAULT_WATCH_PLAN_PERIOD,
): WatchPlanPayload {
  const current = progress?.current ?? 0;
  const total = progress?.total ?? null;
  const next = Math.max(current + 1, 1);
  return {
    scheduled_date: scheduledDate,
    period,
    episode: total != null ? Math.min(next, total) : next,
    unit: progress?.unit_kind || 'episode',
  };
}

/** 本地是否已有同作品、同日期、未取消的观看计划（写入前查重）。 */
export function hasWatchPlanOnDate(
  plans: readonly MediaPlan[],
  mediaId: string,
  date: string,
): boolean {
  return plans.some(
    (plan) =>
      plan.plan_kind === 'watch' &&
      plan.status !== 'cancelled' &&
      plan.media_id === mediaId &&
      plan.payload.scheduled_date === date,
  );
}

/** 没有真实封面时用于占位的渐变，沿用第一阶段 Demo 的配色。 */
const COVER_PALETTES = [
  { from: '#a6d8c7', to: '#5fa98e' },
  { from: '#f4cbd5', to: '#dc93a7' },
  { from: '#f5d6a1', to: '#dda458' },
  { from: '#c0b2e6', to: '#8c78c4' },
  { from: '#b3c4d8', to: '#778fae' },
  { from: '#c4e1f2', to: '#7fb4db' },
  { from: '#a8dbcd', to: '#63aa98' },
  { from: '#d9c6ab', to: '#a3825c' },
] as const;

/** 按作品标识稳定取一组渐变，避免每次渲染颜色跳动。 */
export function coverGradient(key: string): { from: string; to: string } {
  let hash = 0;
  for (const char of key) {
    hash = (hash * 31 + char.codePointAt(0)!) % 997;
  }
  const index = hash % COVER_PALETTES.length;
  return COVER_PALETTES[index];
}

/** 展示标题优先级：display_title → custom_title → media_title。 */
export function displayTitle(item: LibraryItem): string {
  return item.display_title ?? item.custom_title ?? item.media_title;
}

/** 无封面时的首字缩写：拉丁字符取两位，CJK 等取首字。 */
export function mediaAbbreviation(title: string): string {
  const chars = Array.from(title.trim());
  const first = chars[0];
  if (!first) {
    return '?';
  }
  const second = chars[1];
  if (second && /[0-9a-zA-Z]/.test(first)) {
    return `${first}${second}`;
  }
  return first;
}

/** 左栏副标题：状态 · 进度（按媒体类型匹配动词与单位）。 */
export function librarySubtitle(item: LibraryItem): string {
  const status = collectionStatusLabel(item.status, item.media_type);
  const progress = item.progress;
  if (!progress || progress.total === null) {
    return status;
  }
  const unitKind = (progress.unit_kind ?? '') as MediaProgressUnit;
  const unit = progressUnitLabelFor(unitKind, item.media_type);
  const verb =
    unitKind === 'page' || item.media_type === 'book' || item.media_type === 'manga'
      ? '已读'
      : item.media_type === 'game'
        ? '已游玩'
        : item.media_type === 'anime' || item.media_type === 'tv' || item.media_type === 'movie'
          ? '已看'
          : '已完成';
  return `${status} · ${verb} ${progress.current}/${progress.total}${unit ? ` ${unit}` : ''}`;
}

const WEEK_PERIOD_LABELS: Record<string, string> = {
  morning: '早上',
  day: '白天',
  afternoon: '白天',
  evening: '晚上',
  night: '晚上',
  late_night: '深夜',
};

const KNOWN_PERIODS = new Set(['早上', '白天', '晚上', '深夜', '待定']);

/** 后端可能存语言无关时段（morning/evening…），统一映射成界面中文枚举。 */
export function planPeriod(payload: Record<string, unknown>): string {
  const raw = payload.period;
  if (typeof raw !== 'string') {
    return '待定';
  }
  const value = raw.trim();
  if (value.length === 0) {
    return '待定';
  }
  return WEEK_PERIOD_LABELS[value.toLowerCase()] ?? (KNOWN_PERIODS.has(value) ? value : '待定');
}

function planEpisodeLabel(payload: Record<string, unknown>): string {
  const episode = payload.episode;
  if (typeof episode === 'number' && Number.isFinite(episode)) {
    return `第 ${episode} 集`;
  }
  return '进度待定';
}

/**
 * 计划 → 周视图卡片：只保留 plan_kind='watch'、未取消、
 * 且 payload.scheduled_date 落在当前日期集合内的计划。
 */
export function buildWeekPlanCards(
  plans: readonly MediaPlan[],
  dateKeys: ReadonlySet<string>,
): WeekPlanCard[] {
  const cards: WeekPlanCard[] = [];
  for (const plan of plans) {
    if (plan.plan_kind !== 'watch' || plan.status === 'cancelled') {
      continue;
    }
    const date = plan.payload.scheduled_date;
    if (typeof date !== 'string' || !dateKeys.has(date)) {
      continue;
    }
    cards.push({
      planId: plan.plan_id,
      mediaId: plan.media_id,
      date,
      period: planPeriod(plan.payload),
      episodeLabel: planEpisodeLabel(plan.payload),
      revision: plan.revision,
    });
  }
  return cards;
}

export type WeekScheduleSource = 'personal_schedule' | 'calendar_entry';
export type WeekSourceFilter = 'all' | 'watch' | WeekScheduleSource;

/** 周视图中的只读日程卡片（来自个人日程或日历事件）。 */
export interface WeekScheduleItem {
  id: string;
  source: WeekScheduleSource;
  sourceLabel: string;
  title: string;
  /** YYYY-MM-DD（已按条目时区换算） */
  date: string;
  /** HH:mm */
  timeLabel: string;
  /** 如「60 分钟」 */
  durationLabel: string | null;
  timeZone: string;
  status: string;
  sortKey: string;
}

const LOCAL_ISO_RE = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/;

function extractZonedDateAndTime(
  isoValue: string,
  timeZone: string,
): { date: string; time: string } | null {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) {
    const match = LOCAL_ISO_RE.exec(isoValue);
    return match ? { date: match[1], time: match[2] } : null;
  }
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(parsed);
    const get = (type: string) => parts.find((part) => part.type === type)?.value ?? '';
    const rawHour = get('hour');
    const hour = rawHour === '24' ? '00' : rawHour;
    const date = `${get('year')}-${get('month')}-${get('day')}`;
    const time = `${hour}:${get('minute')}`;
    if (/^\d{4}-\d{2}-\d{2}$/.test(date) && /^\d{2}:\d{2}$/.test(time)) {
      return { date, time };
    }
  } catch {
    // Fallback to raw ISO prefix when runtime lacks the timezone database entry.
  }
  const match = LOCAL_ISO_RE.exec(isoValue);
  return match ? { date: match[1], time: match[2] } : null;
}

function durationLabelFromMinutes(minutes: number | null): string | null {
  if (minutes === null || !Number.isFinite(minutes) || minutes <= 0) {
    return null;
  }
  return `${Math.round(minutes)} 分钟`;
}

function durationLabelFromRange(startsAt: string, endsAt: string | null): string | null {
  if (!endsAt) return null;
  const startMs = Date.parse(startsAt);
  const endMs = Date.parse(endsAt);
  if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) {
    return null;
  }
  return durationLabelFromMinutes((endMs - startMs) / 60_000);
}

/**
 * 把个人日程与日历事件投影到当前周视图中，按条目自身时区换算本地日期与时间。
 * 自动过滤已取消条目，并跳过与可见观看计划重复关联的日历事件。
 */
export function buildWeekScheduleItems(
  schedules: readonly PersonalSchedule[],
  calendarEntries: readonly CalendarEntry[],
  dateKeys: ReadonlySet<string>,
  watchPlanIds: ReadonlySet<string>,
): WeekScheduleItem[] {
  const result: WeekScheduleItem[] = [];

  for (const schedule of schedules) {
    if (schedule.status === 'cancelled') {
      continue;
    }
    const localMatch = LOCAL_ISO_RE.exec(schedule.local_start ?? '');
    const zoned = localMatch
      ? { date: localMatch[1], time: localMatch[2] }
      : extractZonedDateAndTime(schedule.starts_at, schedule.time_zone);
    if (!zoned || !dateKeys.has(zoned.date)) {
      continue;
    }
    result.push({
      id: `personal:${schedule.schedule_id}`,
      source: 'personal_schedule',
      sourceLabel: '个人日程',
      title: schedule.title,
      date: zoned.date,
      timeLabel: zoned.time,
      durationLabel: durationLabelFromMinutes(schedule.duration_minutes),
      timeZone: schedule.time_zone,
      status: schedule.status,
      sortKey: `${zoned.date}T${zoned.time}:0:${schedule.schedule_id}`,
    });
  }

  for (const entry of calendarEntries) {
    if (entry.status === 'cancelled') {
      continue;
    }
    if (entry.media_plan_id && watchPlanIds.has(entry.media_plan_id)) {
      continue;
    }
    const occurrences =
      entry.occurrences && entry.occurrences.length > 0
        ? entry.occurrences
        : [{ starts_at: entry.starts_at, ends_at: entry.ends_at }];
    occurrences.forEach((occ, index) => {
      const zoned = extractZonedDateAndTime(occ.starts_at, entry.timezone);
      if (!zoned || !dateKeys.has(zoned.date)) {
        return;
      }
      result.push({
        id: `calendar:${entry.entry_id}:${index}`,
        source: 'calendar_entry',
        sourceLabel: '日历事件',
        title: entry.title?.trim() || '未命名日历事件',
        date: zoned.date,
        timeLabel: zoned.time,
        durationLabel: durationLabelFromRange(occ.starts_at, occ.ends_at),
        timeZone: entry.timezone,
        status: entry.status,
        sortKey: `${zoned.date}T${zoned.time}:1:${entry.entry_id}:${index}`,
      });
    });
  }

  result.sort((a, b) => a.sortKey.localeCompare(b.sortKey));
  return result;
}
