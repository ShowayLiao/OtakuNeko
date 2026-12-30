'use client';

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import {
  DndContext,
  DragOverlay,
  MouseSensor,
  pointerWithin,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from '@dnd-kit/core';

import { App } from 'antd';

import { ApiError } from '@/services/v2/http';
import { libraryService } from '@/services/v2/library';
import { listPersonalSchedules, type PersonalSchedule } from '@/services/v2/personal';
import { calendarService, planService, WATCH_PLAN_KIND } from '@/services/v2/plans';
import type { CalendarEntry, LibraryItem, MediaPlan } from '@/services/v2/types';
import { OnboardingContextBanner } from '@/features/Onboarding/OnboardingContextBanner';
import { GUIDE_EVENTS } from '@/features/Onboarding/useOnboardingStore';

import type { DraggedItem } from './dnd';
import { LibraryPanel } from './LibraryPanel';
import { MediaCover } from './MediaCover';
import {
  buildWeekPlanCards,
  buildWeekScheduleItems,
  DEFAULT_WATCH_PLAN_PERIOD,
  defaultWatchPlanPayload,
  displayTitle,
  hasWatchPlanOnDate,
  type LibraryFilter,
  type WatchPlanPeriod,
  type WeekSourceFilter,
} from './model';
import { PinnedSection } from './PinnedSection';
import { PlanPickerDialog } from './PlanPickerDialog';
import { WeekBoard } from './WeekBoard';
import { WeekToolbar } from './WeekToolbar';
import { addDays, buildWeekDays, formatWeekRange, startOfMondayWeek } from './week';
import { WeeklyPlanHeader } from './WeeklyPlanHeader';

const DESKTOP_QUERY = '(min-width: 1024px)';
const LIBRARY_PAGE_LIMIT = 100;
/** 防止后端游标异常时无限翻页：最多 20 页 / 2000 条。 */
const LIBRARY_MAX_PAGES = 20;
const PLAN_PAGE_LIMIT = 100;

type LoadState = 'loading' | 'ready' | 'error';

function subscribeToDesktopQuery(onChange: () => void) {
  const mediaQuery = window.matchMedia(DESKTOP_QUERY);
  mediaQuery.addEventListener('change', onChange);
  return () => mediaQuery.removeEventListener('change', onChange);
}

function getDesktopSnapshot() {
  return window.matchMedia(DESKTOP_QUERY).matches;
}

function getDesktopServerSnapshot() {
  return true;
}

/** 用服务端返回的对象替换同 id 计划；不存在时追加。 */
function upsertPlan(current: MediaPlan[], plan: MediaPlan): MediaPlan[] {
  const index = current.findIndex((item) => item.plan_id === plan.plan_id);
  if (index === -1) {
    return [...current, plan];
  }
  const next = [...current];
  next[index] = plan;
  return next;
}

/**
 * 逐页拉全收藏：面板需要本地搜索/筛选，不能只靠 IntersectionObserver 懒加载。
 * `onPage` 在每页到达时回调当前累计结果，让首屏先用第一批渲染，剩余页在后台补齐。
 */
async function fetchAllLibraryItems(
  onPage: (items: LibraryItem[]) => void,
): Promise<LibraryItem[]> {
  const items: LibraryItem[] = [];
  const seenCursors = new Set<string>();
  let after: string | undefined;
  for (let page = 0; page < LIBRARY_MAX_PAGES; page += 1) {
    const result = await libraryService.listItems({ limit: LIBRARY_PAGE_LIMIT, after });
    items.push(...result.items);
    onPage(items);
    const next = result.next_cursor;
    if (!next || result.items.length === 0 || seenCursors.has(next)) {
      break;
    }
    seenCursors.add(next);
    after = next;
  }
  return items;
}

/**
 * 整库拉取在模块级复用同一个 in-flight Promise：开发模式 StrictMode 会把 effect
 * 执行两次，复用后 817 条收藏只会被翻页一遍，而不是重复翻两遍。
 */
let libraryLoadInFlight: Promise<LibraryItem[]> | null = null;
const libraryLoadListeners = new Set<(items: LibraryItem[]) => void>();

function ensureLibraryLoaded(): Promise<LibraryItem[]> {
  if (!libraryLoadInFlight) {
    libraryLoadInFlight = fetchAllLibraryItems((partial) => {
      libraryLoadListeners.forEach((listener) => listener(partial));
    }).finally(() => {
      libraryLoadInFlight = null;
    });
  }
  return libraryLoadInFlight;
}

export default function WeeklyPlanPage() {
  const { message } = App.useApp();
  const isDesktop = useSyncExternalStore(
    subscribeToDesktopQuery,
    getDesktopSnapshot,
    getDesktopServerSnapshot,
  );

  const [items, setItems] = useState<LibraryItem[]>([]);
  const [libraryState, setLibraryState] = useState<LoadState>('loading');
  const [plans, setPlans] = useState<MediaPlan[]>([]);
  const [plansState, setPlansState] = useState<LoadState>('loading');
  const [personalSchedules, setPersonalSchedules] = useState<PersonalSchedule[]>([]);
  const [calendarEntries, setCalendarEntries] = useState<CalendarEntry[]>([]);
  const [secondaryWarning, setSecondaryWarning] = useState<string | null>(null);
  const [sourceFilter, setSourceFilter] = useState<WeekSourceFilter>('all');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<LibraryFilter>('all');
  const [searchText, setSearchText] = useState('');
  const [pinsCollapsed, setPinsCollapsed] = useState(false);
  const [dayCount, setDayCount] = useState<7 | 3>(7);
  const [weekOffset, setWeekOffset] = useState(0);
  const [desktopLibraryOpen, setDesktopLibraryOpen] = useState(true);
  const [mobileLibraryOpen, setMobileLibraryOpen] = useState(false);
  const [activeDrag, setActiveDrag] = useState<DraggedItem | null>(null);
  const [pinningIds, setPinningIds] = useState<ReadonlySet<string>>(() => new Set());
  // Remount key for the 28-Pin mascot: each confirmed pin replays it once.
  const [pinPulse, setPinPulse] = useState(0);
  const [pickerDate, setPickerDate] = useState<string | null>(null);
  const [deletingPlanIds, setDeletingPlanIds] = useState<ReadonlySet<string>>(() => new Set());

  const libraryRequestId = useRef(0);
  const plansRequestId = useRef(0);
  const pinInFlight = useRef<Set<string>>(new Set());
  /** 计划写入去重：`create:mediaId:date` / `move:planId` / `delete:planId`。 */
  const planWriteInFlight = useRef<Set<string>>(new Set());

  const sensors = useSensors(useSensor(MouseSensor, { activationConstraint: { distance: 6 } }));

  const libraryOpen = isDesktop ? desktopLibraryOpen : mobileLibraryOpen;

  const notify = useCallback(
    (text: string) => {
      void message.info(text);
    },
    [message],
  );

  const weekStart = useMemo(
    () => addDays(startOfMondayWeek(new Date()), weekOffset * 7),
    [weekOffset],
  );
  const days = useMemo(() => buildWeekDays(weekStart, dayCount), [weekStart, dayCount]);
  const rangeLabel = formatWeekRange(weekStart, dayCount);

  const loadLibrary = useCallback(async () => {
    const requestId = ++libraryRequestId.current;
    // 后端 pinned 并行合入前可能缺字段，按契约当 boolean 兜底。
    const publish = (partial: LibraryItem[]) => {
      if (requestId !== libraryRequestId.current) {
        return;
      }
      setItems(partial.map((item) => ({ ...item, pinned: item.pinned ?? false })));
    };
    libraryLoadListeners.add(publish);
    setLibraryState('loading');
    try {
      const page = await ensureLibraryLoaded();
      if (requestId !== libraryRequestId.current) {
        return;
      }
      publish(page);
      setLibraryState('ready');
    } catch {
      if (requestId === libraryRequestId.current) {
        setLibraryState('error');
      }
    } finally {
      libraryLoadListeners.delete(publish);
    }
  }, []);

  /**
   * 拉取当前周的观看计划（主数据源），并尽力并行拉取个人日程与日历事件（次数据源）。
   * 次数据源失败时只降级为提示，不影响观看计划展示与编辑。
   */
  const loadPlans = useCallback(async () => {
    const requestId = ++plansRequestId.current;
    setPlansState('loading');
    const firstDay = days[0]?.dateKey;
    const lastDay = days[days.length - 1]?.dateKey;
    if (!firstDay || !lastDay) {
      setPlansState('ready');
      return;
    }
    const calendarStart = new Date(`${firstDay}T00:00:00Z`);
    calendarStart.setUTCDate(calendarStart.getUTCDate() - 1);
    const calendarEnd = new Date(`${lastDay}T23:59:59Z`);
    calendarEnd.setUTCDate(calendarEnd.getUTCDate() + 1);

    const watchPromise = planService.list({
      plan_kind: WATCH_PLAN_KIND,
      scheduled_from: firstDay,
      scheduled_to: lastDay,
      limit: PLAN_PAGE_LIMIT,
    });
    const personalPromise = listPersonalSchedules({
      limit: PLAN_PAGE_LIMIT,
      status: 'active',
    })
      .then((page) => ({ ok: true as const, items: page.items }))
      .catch(() => ({ ok: false as const, items: [] as PersonalSchedule[] }));
    const calendarPromise = calendarService
      .listEntries({
        starts_at: calendarStart.toISOString(),
        ends_at: calendarEnd.toISOString(),
        include_proposals: false,
      })
      .then((list) => ({ ok: true as const, items: list }))
      .catch(() => ({ ok: false as const, items: [] as CalendarEntry[] }));

    try {
      const [list, personalResult, calendarResult] = await Promise.all([
        watchPromise,
        personalPromise,
        calendarPromise,
      ]);
      if (requestId !== plansRequestId.current) {
        return;
      }
      setPlans(list);
      setPersonalSchedules(personalResult.items);
      setCalendarEntries(calendarResult.items);
      if (!personalResult.ok || !calendarResult.ok) {
        setSecondaryWarning('部分个人日程或日历事件暂不可用，当前仅展示已读取来源。');
      } else {
        setSecondaryWarning(null);
      }
      setPlansState('ready');
    } catch {
      if (requestId === plansRequestId.current) {
        setPlansState('error');
      }
    }
  }, [days]);

  useEffect(() => {
    void loadLibrary();
    return () => {
      libraryRequestId.current += 1;
    };
  }, [loadLibrary]);

  useEffect(() => {
    void loadPlans();
    return () => {
      plansRequestId.current += 1;
    };
  }, [loadPlans]);

  useEffect(() => {
    const openTodayPicker = () => {
      const today = new Date();
      const dateKey = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
      setPickerDate(dateKey);
    };
    window.addEventListener(GUIDE_EVENTS.OPEN_PLAN_PICKER, openTodayPicker);
    return () => window.removeEventListener(GUIDE_EVENTS.OPEN_PLAN_PICKER, openTodayPicker);
  }, []);

  const visibleItems = useMemo(() => {
    const keyword = searchText.trim().toLowerCase();
    return items.filter((item) => {
      const matchesFilter = filter === 'all' || item.status === filter;
      const matchesSearch =
        keyword.length === 0 || displayTitle(item).toLowerCase().includes(keyword);
      return matchesFilter && matchesSearch;
    });
  }, [items, filter, searchText]);

  const pinnedItems = useMemo(() => items.filter((item) => item.pinned), [items]);

  const mediaById = useMemo(
    () => new Map(items.map((item) => [item.media_id, item])),
    [items],
  );

  const visiblePlans = useMemo(() => {
    const dateKeys = new Set(days.map((day) => day.dateKey));
    return buildWeekPlanCards(plans, dateKeys);
  }, [days, plans]);

  const visibleSchedules = useMemo(() => {
    const dateKeys = new Set(days.map((day) => day.dateKey));
    const watchPlanIds = new Set(visiblePlans.map((plan) => plan.planId));
    return buildWeekScheduleItems(personalSchedules, calendarEntries, dateKeys, watchPlanIds);
  }, [calendarEntries, days, personalSchedules, visiblePlans]);

  const sourceCounts = useMemo(() => {
    const personal = visibleSchedules.filter((item) => item.source === 'personal_schedule').length;
    const calendar = visibleSchedules.filter((item) => item.source === 'calendar_entry').length;
    return {
      all: visiblePlans.length + visibleSchedules.length,
      watch: visiblePlans.length,
      personal_schedule: personal,
      calendar_entry: calendar,
    };
  }, [visiblePlans.length, visibleSchedules]);

  const filteredPlans = useMemo(
    () => (sourceFilter === 'all' || sourceFilter === 'watch' ? visiblePlans : []),
    [sourceFilter, visiblePlans],
  );

  const filteredSchedules = useMemo(
    () =>
      sourceFilter === 'all'
        ? visibleSchedules
        : sourceFilter === 'watch'
          ? []
          : visibleSchedules.filter((item) => item.source === sourceFilter),
    [sourceFilter, visibleSchedules],
  );

  const activeMedia = useMemo(() => {
    if (!activeDrag) {
      return undefined;
    }
    if (activeDrag.kind === 'plan') {
      const card = visiblePlans.find((plan) => plan.planId === activeDrag.planId);
      return card ? mediaById.get(card.mediaId) : undefined;
    }
    return mediaById.get(activeDrag.mediaId);
  }, [activeDrag, mediaById, visiblePlans]);

  /**
   * 置顶是真实写入：先乐观更新，失败回滚；409 说明本地 revision 过期，
   * 重新拉取列表而不是继续用旧数据重试。
   */
  const togglePin = useCallback(
    async (libraryItemId: string) => {
      if (pinInFlight.current.has(libraryItemId)) {
        return;
      }
      const target = items.find((item) => item.library_item_id === libraryItemId);
      if (!target) {
        return;
      }
      const nextPinned = !target.pinned;
      pinInFlight.current.add(libraryItemId);
      setPinningIds(new Set(pinInFlight.current));
      setItems((current) =>
        current.map((item) =>
          item.library_item_id === libraryItemId ? { ...item, pinned: nextPinned } : item,
        ),
      );
      try {
        // 首屏逐页加载尚未结束时，晚到的快照会整体覆盖本地列表；先等本轮加载
        // 收敛，避免刚写入的置顶状态（以及合并回来的封面）被旧快照覆盖回去。
        if (libraryLoadInFlight) {
          await libraryLoadInFlight.catch(() => undefined);
        }
        const updated = await libraryService.updateItem(libraryItemId, {
          pinned: nextPinned,
          expected_revision: target.revision,
        });
        setItems((current) =>
          current.map((item) =>
            item.library_item_id === libraryItemId
              ? { ...item, ...updated, pinned: updated.pinned ?? nextPinned }
              : item,
          ),
        );
        if (nextPinned) {
          setPinPulse((value) => value + 1);
        }
      } catch (error) {
        // 只回滚 pinned 标记：若期间列表被重新拉取，保留最新的其他字段。
        setItems((current) =>
          current.map((item) =>
            item.library_item_id === libraryItemId ? { ...item, pinned: target.pinned } : item,
          ),
        );
        if (error instanceof ApiError && error.status === 409) {
          notify('收藏信息已在其他位置更新，请刷新后重试。');
          void loadLibrary();
        } else if (error instanceof ApiError) {
          notify(`置顶失败（${error.code}），请稍后重试。`);
        } else {
          notify('网络异常，置顶结果未确认，请刷新核对。');
        }
      } finally {
        pinInFlight.current.delete(libraryItemId);
        setPinningIds(new Set(pinInFlight.current));
      }
    },
    [items, loadLibrary, notify],
  );

  /** 统一计划写入错误：409 说明本地 revision 过期，刷新列表而不是重放旧数据。 */
  const handlePlanWriteError = useCallback(
    (error: unknown, action: string) => {
      if (error instanceof ApiError) {
        if (error.status === 409) {
          void message.warning('计划已在其他位置更新，已刷新。');
          void loadPlans();
          return;
        }
        if (error.status === 401) {
          notify('登录已失效，请重新登录后再试。');
          return;
        }
        if (error.status === 404) {
          notify(`${action}失败：作品或计划不存在，请刷新后重试。`);
          return;
        }
        notify(`${action}失败（${error.code}），请稍后重试。`);
        return;
      }
      notify(`网络异常，${action}结果未确认，请刷新核对。`);
    },
    [loadPlans, message, notify],
  );

  const createPlan = useCallback(
    async (mediaId: string, dateKey: string, period: WatchPlanPeriod): Promise<boolean> => {
      if (hasWatchPlanOnDate(plans, mediaId, dateKey)) {
        notify('当天已有排期。');
        return false;
      }
      const key = `create:${mediaId}:${dateKey}`;
      if (planWriteInFlight.current.has(key)) {
        return false;
      }
      planWriteInFlight.current.add(key);
      try {
        const created = await planService.create({
          media_id: mediaId,
          plan_kind: WATCH_PLAN_KIND,
          payload: defaultWatchPlanPayload(mediaById.get(mediaId)?.progress ?? null, dateKey, period),
        });
        setPlans((current) => upsertPlan(current, created));
        void message.success('已加入排期。');
        return true;
      } catch (error) {
        handlePlanWriteError(error, '添加排期');
        return false;
      } finally {
        planWriteInFlight.current.delete(key);
      }
    },
    [handlePlanWriteError, mediaById, message, notify, plans],
  );

  const movePlan = useCallback(
    async (planId: string, dateKey: string) => {
      const plan = plans.find((item) => item.plan_id === planId);
      if (!plan || plan.payload.scheduled_date === dateKey) {
        return;
      }
      const key = `move:${planId}`;
      if (planWriteInFlight.current.has(key)) {
        return;
      }
      planWriteInFlight.current.add(key);
      try {
        const updated = await planService.update(planId, {
          payload: { ...plan.payload, scheduled_date: dateKey },
          expected_revision: plan.revision,
        });
        setPlans((current) =>
          current.map((item) => (item.plan_id === planId ? updated : item)),
        );
        void message.success('已调整排期。');
      } catch (error) {
        handlePlanWriteError(error, '调整排期');
      } finally {
        planWriteInFlight.current.delete(key);
      }
    },
    [handlePlanWriteError, message, plans],
  );

  const deletePlan = useCallback(
    async (planId: string) => {
      const plan = plans.find((item) => item.plan_id === planId);
      if (!plan) {
        return;
      }
      const key = `delete:${planId}`;
      if (planWriteInFlight.current.has(key)) {
        return;
      }
      planWriteInFlight.current.add(key);
      setDeletingPlanIds((current) => new Set(current).add(planId));
      try {
        await planService.remove(planId, plan.revision);
        setPlans((current) => current.filter((item) => item.plan_id !== planId));
        void message.success('已删除排期。');
      } catch (error) {
        handlePlanWriteError(error, '删除排期');
      } finally {
        planWriteInFlight.current.delete(key);
        setDeletingPlanIds((current) => {
          const next = new Set(current);
          next.delete(planId);
          return next;
        });
      }
    },
    [handlePlanWriteError, message, plans],
  );

  const closeLibrary = useCallback(() => {
    if (isDesktop) {
      setDesktopLibraryOpen(false);
    } else {
      setMobileLibraryOpen(false);
    }
  }, [isDesktop]);

  const toggleLibrary = useCallback(() => {
    if (isDesktop) {
      setDesktopLibraryOpen((open) => !open);
    } else {
      setMobileLibraryOpen((open) => !open);
    }
  }, [isDesktop]);

  const handleDragStart = useCallback((event: DragStartEvent) => {
    setActiveDrag((event.active.data.current as DraggedItem | undefined) ?? null);
  }, []);

  const handleDragCancel = useCallback(() => {
    setActiveDrag(null);
  }, []);

  const handleDragEnd = useCallback(
    (event: DragEndEvent) => {
      setActiveDrag(null);
      const date = event.over?.data.current?.dateKey;
      if (typeof date !== 'string') {
        return;
      }
      const source = event.active.data.current as DraggedItem | undefined;
      if (!source) {
        return;
      }
      if (source.kind === 'media') {
        void createPlan(source.mediaId, date, DEFAULT_WATCH_PLAN_PERIOD);
      } else {
        void movePlan(source.planId, date);
      }
    },
    [createPlan, movePlan],
  );

  const handleAddPlan = useCallback((dateKey: string) => {
    setPickerDate(dateKey);
  }, []);

  const handleDeletePlan = useCallback(
    (planId: string) => {
      void deletePlan(planId);
    },
    [deletePlan],
  );

  useEffect(() => {
    if (isDesktop || !mobileLibraryOpen) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobileLibraryOpen(false);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isDesktop, mobileLibraryOpen]);

  const libraryPanel = (
    <LibraryPanel
      visibleItems={visibleItems}
      totalCount={items.length}
      searchText={searchText}
      onSearchChange={setSearchText}
      filter={filter}
      onFilterChange={setFilter}
      selectedId={selectedId}
      onSelect={setSelectedId}
      onTogglePin={togglePin}
      pinningIds={pinningIds}
      loading={libraryState === 'loading'}
      error={libraryState === 'error'}
      onRetry={() => void loadLibrary()}
      onClose={closeLibrary}
    />
  );

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={pointerWithin}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
      onDragCancel={handleDragCancel}
    >
      <div className="flex h-full min-h-0 flex-col bg-[var(--surface-main)]">
        <WeeklyPlanHeader
          libraryOpen={libraryOpen}
          onToggleLibrary={toggleLibrary}
          onPlaceholderAction={notify}
        />

        <div className="relative flex min-h-0 flex-1">
          {isDesktop && libraryOpen && (
            <aside
              className="w-[320px] flex-none border-r border-[var(--wp-border)] bg-[var(--surface-main)]"
              aria-label="我的收藏"
            >
              {libraryPanel}
            </aside>
          )}

          {!isDesktop && mobileLibraryOpen && (
            <>
              <div
                className="absolute inset-0 z-20 bg-[var(--wp-scrim)]"
                onClick={closeLibrary}
                aria-hidden="true"
              />
              <aside
                className="absolute inset-y-0 left-0 z-30 flex w-[84vw] max-w-[320px] flex-col bg-[var(--surface-main)] shadow-[var(--wp-shadow-drawer)]"
                role="dialog"
                aria-modal="true"
                aria-label="我的收藏"
              >
                {libraryPanel}
              </aside>
            </>
          )}

          <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-[var(--surface-main)]">
            <OnboardingContextBanner slot="weekly-plan" />
            <WeekToolbar
              rangeLabel={rangeLabel}
              dayCount={dayCount}
              onDayCountChange={setDayCount}
              onPrevWeek={() => setWeekOffset((offset) => offset - 1)}
              onNextWeek={() => setWeekOffset((offset) => offset + 1)}
              onThisWeek={() => setWeekOffset(0)}
            />

            {plansState === 'error' && (
              <div className="mx-4 flex flex-none items-center justify-between gap-3 rounded-lg border border-[var(--wp-border)] bg-[var(--wp-surface-sunken)] px-3 py-2 text-[12.5px] text-[var(--wp-text-muted)] sm:mx-5">
                <span>读取计划失败，收藏区仍可正常查看。</span>
                <button
                  type="button"
                  onClick={() => void loadPlans()}
                  className="flex-none rounded-md px-2 py-0.5 text-[12.5px] text-[var(--wp-text-body)] transition-colors hover:bg-[var(--wp-surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]"
                >
                  重试
                </button>
              </div>
            )}

            {plansState !== 'error' && secondaryWarning && (
              <div className="mx-4 flex flex-none items-center justify-between gap-3 rounded-lg border border-[var(--wp-border)] bg-[var(--wp-surface-sunken)] px-3 py-2 text-[12px] text-[var(--wp-text-muted)] sm:mx-5">
                <span>{secondaryWarning}</span>
              </div>
            )}

            <PinnedSection
              items={pinnedItems}
              pinningIds={pinningIds}
              pinPulse={pinPulse}
              collapsed={pinsCollapsed}
              onToggleCollapsed={() => setPinsCollapsed((collapsed) => !collapsed)}
              onUnpin={togglePin}
            />

            <WeekBoard
              days={days}
              plans={filteredPlans}
              schedules={filteredSchedules}
              sourceFilter={sourceFilter}
              sourceCounts={sourceCounts}
              onSourceFilterChange={setSourceFilter}
              mediaById={mediaById}
              dayCount={dayCount}
              deletingPlanIds={deletingPlanIds}
              onAddPlan={handleAddPlan}
              onDeletePlan={handleDeletePlan}
            />
          </main>
        </div>
      </div>

      <PlanPickerDialog
        open={pickerDate !== null}
        dateKey={pickerDate ?? ''}
        items={visibleItems}
        onClose={() => setPickerDate(null)}
        onConfirm={(item, period) =>
          pickerDate ? createPlan(item.media_id, pickerDate, period) : Promise.resolve(false)
        }
      />

      <DragOverlay dropAnimation={null}>
        {activeMedia ? (
          <div className="flex items-center gap-2 rounded-xl border border-[var(--wp-border-strong)] bg-[var(--surface-main)] py-1.5 pl-2 pr-3 shadow-[var(--wp-shadow-overlay)]">
            <MediaCover
              coverUrl={activeMedia.cover_url}
              title={displayTitle(activeMedia)}
              className="h-6 w-6 rounded-lg"
              textClassName="text-[10px]"
            />
            <span className="whitespace-nowrap text-[13px] font-semibold leading-5 text-[var(--wp-text-strong)]">
              {displayTitle(activeMedia)}
            </span>
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}
