'use client';

import { Input, Modal, Select } from 'antd';
import { Search } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { cn } from '@/lib/utils';
import { OnboardingContextBanner } from '@/features/Onboarding/OnboardingContextBanner';
import { GUIDE_EVENTS } from '@/features/Onboarding/useOnboardingStore';
import type { LibraryItem } from '@/services/v2/types';

import { MediaCover } from './MediaCover';
import {
  DEFAULT_WATCH_PLAN_PERIOD,
  displayTitle,
  librarySubtitle,
  WATCH_PLAN_PERIODS,
  type WatchPlanPeriod,
} from './model';

import styles from './WeeklyPlan.module.css';

interface PlanPickerDialogProps {
  open: boolean;
  /** YYYY-MM-DD：计划要排到的日期。 */
  dateKey: string;
  /** 当前已加载的收藏列表（左栏筛选结果）。 */
  items: LibraryItem[];
  onClose: () => void;
  /** 走与拖拽相同的创建路径；返回 true 表示写入成功。 */
  onConfirm: (item: LibraryItem, period: WatchPlanPeriod) => Promise<boolean>;
}

const PERIOD_OPTIONS = WATCH_PLAN_PERIODS.map((value) => ({ value, label: value }));

/** 每天列「添加计划」的选片弹窗：搜索、选作品、选时段后创建真实计划。 */
export function PlanPickerDialog({
  open,
  dateKey,
  items,
  onClose,
  onConfirm,
}: PlanPickerDialogProps) {
  const [searchText, setSearchText] = useState('');
  const [selectedMediaId, setSelectedMediaId] = useState<string | null>(null);
  const [period, setPeriod] = useState<WatchPlanPeriod>(DEFAULT_WATCH_PLAN_PERIOD);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) {
      return;
    }
    setSearchText('');
    setSelectedMediaId(null);
    setPeriod(DEFAULT_WATCH_PLAN_PERIOD);
    setSaving(false);
  }, [open, dateKey]);

  const filteredItems = useMemo(() => {
    const keyword = searchText.trim().toLowerCase();
    if (keyword.length === 0) {
      return items;
    }
    return items.filter((item) => displayTitle(item).toLowerCase().includes(keyword));
  }, [items, searchText]);

  const selectedItem = useMemo(
    () => items.find((item) => item.media_id === selectedMediaId) ?? null,
    [items, selectedMediaId],
  );

  const submit = async () => {
    if (!selectedItem || saving) {
      return;
    }
    setSaving(true);
    try {
      const created = await onConfirm(selectedItem, period);
      if (created) {
        window.dispatchEvent(new Event(GUIDE_EVENTS.PLANNED));
        onClose();
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={`添加计划 · ${dateKey}`}
      onCancel={onClose}
      destroyOnHidden
      width={460}
      okText="加入计划"
      cancelText="取消"
      okButtonProps={{ loading: saving, disabled: selectedItem === null }}
      onOk={() => void submit()}
    >
      <OnboardingContextBanner slot={selectedItem ? 'plan-picker-confirm' : 'plan-picker-pick'} />
      <div className="flex flex-col gap-3 pt-1">
        <div className="flex h-[38px] items-center gap-2 rounded-xl border border-transparent bg-[var(--wp-surface-field)] px-3 transition-colors focus-within:border-[var(--wp-accent-border)] focus-within:bg-[var(--surface-main)] focus-within:ring-2 focus-within:ring-[var(--wp-accent)]/10">
          <Search size={16} className="flex-none text-[var(--wp-text-faint)]" aria-hidden="true" />
          <Input
            type="search"
            variant="borderless"
            value={searchText}
            onChange={(event) => setSearchText(event.target.value)}
            placeholder="搜索我的收藏..."
            aria-label="搜索要排期的作品"
            className="min-w-0 flex-1 px-0 text-[13.5px]"
          />
        </div>

        <label className="flex items-center gap-3 text-[13px] text-[var(--wp-text-body)]">
          <span className="flex-none">时段</span>
          <Select
            value={period}
            onChange={(value: WatchPlanPeriod) => setPeriod(value)}
            options={PERIOD_OPTIONS}
            className="w-[132px]"
            aria-label="计划时段"
          />
        </label>

        <div className="flex min-h-[220px] flex-col rounded-xl border border-[var(--wp-border)]">
          {items.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-1 px-4 py-8 text-center">
              <p className="text-[13px] font-medium text-[var(--wp-text-secondary)]">
                收藏库还是空的
              </p>
              <p className="text-[12px] text-[var(--wp-text-faint)]">先在收藏页添加作品，再来排期</p>
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-1 px-4 py-8 text-center">
              <p className="text-[13px] font-medium text-[var(--wp-text-secondary)]">
                没有找到匹配的作品
              </p>
              <p className="text-[12px] text-[var(--wp-text-faint)]">试试其他关键词</p>
            </div>
          ) : (
            <ul className={cn('max-h-[280px] flex-1 overflow-y-auto p-1.5', styles.scrollArea)}>
              {filteredItems.map((item) => {
                const active = item.media_id === selectedMediaId;
                const title = displayTitle(item);
                return (
                  <li key={item.media_id}>
                    <button
                      type="button"
                      aria-pressed={active}
                      onClick={() => setSelectedMediaId(item.media_id)}
                      className={cn(
                        'flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--wp-accent)]',
                        active
                          ? 'bg-[var(--wp-surface-selected)]'
                          : 'hover:bg-[var(--wp-surface-hover)]',
                      )}
                    >
                      <MediaCover
                        coverUrl={item.cover_url}
                        title={title}
                        className="h-10 w-10 rounded-[9px]"
                        textClassName="text-[13px]"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13.5px] font-semibold leading-5 text-[var(--wp-text-strong)]">
                          {title}
                        </span>
                        <span className="mt-0.5 block truncate text-[12px] leading-4 text-[var(--wp-text-faint)]">
                          {librarySubtitle(item)}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <span className="text-[12px] text-[var(--wp-text-faint)]">
          只创建观看计划，不会修改作品进度或收藏状态。
        </span>
      </div>
    </Modal>
  );
}
