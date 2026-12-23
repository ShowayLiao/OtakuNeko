'use client';

import { useDraggable } from '@dnd-kit/core';
import { ChevronDown, ChevronUp, X } from 'lucide-react';

import { NekoMascot } from '@/components/brand';
import { cn } from '@/lib/utils';
import type { LibraryItem } from '@/services/v2/types';

import { mediaDraggableId } from './dnd';
import { MediaCover } from './MediaCover';
import { displayTitle } from './model';

import styles from './WeeklyPlan.module.css';

interface PinnedSectionProps {
  items: LibraryItem[];
  pinningIds: ReadonlySet<string>;
  /** Increments after each confirmed pin so the 28-Pin mascot replays once. */
  pinPulse: number;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onUnpin: (libraryItemId: string) => void;
}

interface PinnedCardProps {
  item: LibraryItem;
  pending: boolean;
  onUnpin: (libraryItemId: string) => void;
}

function PinnedCard({ item, pending, onUnpin }: PinnedCardProps) {
  const { isDragging, listeners, setNodeRef } = useDraggable({
    id: mediaDraggableId('pin', item.media_id),
    data: { kind: 'media', mediaId: item.media_id },
  });
  const title = displayTitle(item);

  return (
    <div
      ref={setNodeRef}
      {...listeners}
      className={cn(
        'flex h-[54px] w-[190px] flex-none cursor-grab select-none items-center gap-2.5 rounded-xl border border-[var(--wp-border)] bg-[var(--surface-main)] px-2.5 transition-colors duration-[var(--ds-motion-base)] ease-[var(--ds-ease-standard)] hover:border-[var(--wp-border-strong)]',
        isDragging && 'cursor-grabbing opacity-40',
      )}
    >
      <MediaCover
        coverUrl={item.cover_url}
        title={title}
        className="h-8 w-8 rounded-[9px]"
        textClassName="text-[12.5px]"
      />
      <div className="flex min-w-0 flex-1 flex-col justify-center">
        <div className="flex min-w-0 items-center gap-1">
          <span className="truncate text-[13px] font-semibold leading-5 text-[var(--wp-text-strong)]">
            {title}
          </span>
          <button
            type="button"
            aria-label={`取消置顶 ${title}`}
            aria-busy={pending}
            disabled={pending}
            title="取消置顶"
            onClick={() => onUnpin(item.library_item_id)}
            className={cn(
              'ml-auto flex h-5 w-5 flex-none items-center justify-center rounded text-[var(--wp-text-icon)] transition-colors hover:bg-[var(--wp-surface-hover)] hover:text-[var(--wp-text-muted)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--wp-accent)]',
              pending && 'cursor-wait opacity-50',
            )}
          >
            <X size={13} aria-hidden="true" />
          </button>
        </div>
        <span className="truncate text-[11.5px] leading-4 text-[var(--wp-text-faint)]">
          拖入本周计划
        </span>
      </div>
    </div>
  );
}

export function PinnedSection({
  items,
  pinningIds,
  pinPulse,
  collapsed,
  onToggleCollapsed,
  onUnpin,
}: PinnedSectionProps) {
  return (
    <section
      className={cn(
        'flex-none border-b border-[var(--wp-border-subtle)] px-4 pt-4 sm:px-5',
        collapsed ? 'pb-4' : 'pb-0',
      )}
      aria-label="我的置顶"
    >
      <div className="flex min-w-0 items-center gap-2">
        <NekoMascot
          key={pinPulse}
          action="pin"
          play="once"
          size={26}
          decorative
        />
        <h3 className="flex-none whitespace-nowrap text-[16px] font-semibold text-[var(--wp-text-strong)]">
          我的置顶
        </h3>
        <span className="hidden min-w-0 truncate text-[13px] text-[var(--wp-text-faint)] sm:inline">
          常看作品 · 快速拖放
        </span>
        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-expanded={!collapsed}
          className="ml-auto flex flex-none items-center gap-1 rounded-lg px-2 py-1 text-[13px] text-[var(--wp-text-muted)] transition-colors hover:bg-[var(--wp-surface-hover)] hover:text-[var(--wp-text-body)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]"
        >
          {collapsed ? '展开' : '收起'}
          {collapsed ? (
            <ChevronDown size={14} aria-hidden="true" />
          ) : (
            <ChevronUp size={14} aria-hidden="true" />
          )}
        </button>
      </div>

      {!collapsed && (
        <div className="mt-3">
          {items.length === 0 ? (
            <div
              className="mb-4 px-3.5 py-2 text-[12.5px]"
              style={{
                borderRadius: 'var(--ds-radius-lg)',
                background: 'var(--ds-surface-track)',
                color: 'var(--wp-text-secondary)',
              }}
            >
              <span>还没有置顶作品，可在左侧资源库点击图钉置顶。</span>
            </div>
          ) : (
            <div className={cn('flex gap-2.5 overflow-x-auto pb-4', styles.scrollArea)}>
              {items.map((item) => (
                <PinnedCard
                  key={item.library_item_id}
                  item={item}
                  pending={pinningIds.has(item.library_item_id)}
                  onUnpin={onUnpin}
                />
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
