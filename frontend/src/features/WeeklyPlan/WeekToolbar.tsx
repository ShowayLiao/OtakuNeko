'use client';

import { ChevronLeft, ChevronRight } from 'lucide-react';

import { cn } from '@/lib/utils';

interface WeekToolbarProps {
  rangeLabel: string;
  dayCount: 7 | 3;
  onDayCountChange: (dayCount: 7 | 3) => void;
  onPrevWeek: () => void;
  onNextWeek: () => void;
  onThisWeek: () => void;
}

const navButtonClassName =
  'flex h-9 flex-none items-center justify-center rounded-lg border border-[var(--wp-border)] bg-[var(--surface-main)] text-[13px] text-[var(--wp-text-body)] transition-colors hover:border-[var(--wp-border-strong)] hover:bg-[var(--wp-surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]';

export function WeekToolbar({
  rangeLabel,
  dayCount,
  onDayCountChange,
  onPrevWeek,
  onNextWeek,
  onThisWeek,
}: WeekToolbarProps) {
  return (
    <div className="flex min-h-[84px] flex-none flex-wrap items-center gap-x-4 gap-y-2 border-b border-[var(--wp-border)] px-4 py-[18px] sm:px-5">
      <h2 className="min-w-0 whitespace-nowrap text-[18px] font-bold tracking-tight text-[var(--wp-text-strong)] sm:text-[20px]">
        {rangeLabel}
      </h2>

      <div className="ml-auto flex flex-none items-center gap-2">
        <button
          type="button"
          aria-label="上一周"
          onClick={onPrevWeek}
          className={cn(navButtonClassName, 'w-9')}
        >
          <ChevronLeft size={16} aria-hidden="true" />
        </button>

        <button type="button" onClick={onThisWeek} className={cn(navButtonClassName, 'px-3')}>
          本周
        </button>

        <button
          type="button"
          aria-label="下一周"
          onClick={onNextWeek}
          className={cn(navButtonClassName, 'w-9')}
        >
          <ChevronRight size={16} aria-hidden="true" />
        </button>

        <div className="flex flex-none overflow-hidden rounded-lg border border-[var(--wp-border)]">
          {[7, 3].map((count) => (
            <button
              key={count}
              type="button"
              aria-pressed={dayCount === count}
              onClick={() => onDayCountChange(count as 7 | 3)}
              className={cn(
                'h-9 px-3.5 text-[13px] transition-colors focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[var(--wp-accent)]',
                count === 3 && 'border-l border-[var(--wp-border)]',
                dayCount === count
                  ? 'bg-[var(--wp-accent-soft)] font-medium text-[var(--wp-accent-strong)]'
                  : 'bg-[var(--surface-main)] text-[var(--wp-text-secondary)] hover:bg-[var(--wp-surface-hover)]',
              )}
            >
              {count}日
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
