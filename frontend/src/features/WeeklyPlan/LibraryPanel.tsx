'use client';

import { useDraggable } from '@dnd-kit/core';
import { Pin, Search, X } from 'lucide-react';

import { cn } from '@/lib/utils';
import type { LibraryItem } from '@/services/v2/types';

import { mediaDraggableId } from './dnd';
import { MediaCover } from './MediaCover';
import { displayTitle, librarySubtitle, type LibraryFilter } from './model';

import styles from './WeeklyPlan.module.css';

interface LibraryPanelProps {
  visibleItems: LibraryItem[];
  totalCount: number;
  searchText: string;
  onSearchChange: (value: string) => void;
  filter: LibraryFilter;
  onFilterChange: (filter: LibraryFilter) => void;
  selectedId: string | null;
  onSelect: (libraryItemId: string) => void;
  onTogglePin: (libraryItemId: string) => void;
  pinningIds: ReadonlySet<string>;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
  onClose: () => void;
}

const FILTER_VALUES: LibraryFilter[] = ['all', 'planned', 'in_progress', 'completed', 'on_hold', 'dropped'];

const FILTER_LABELS: Record<LibraryFilter, string> = {
  all: '全部',
  planned: '计划中',
  in_progress: '进行中',
  completed: '已完成',
  on_hold: '搁置',
  dropped: '放弃',
};

const filterLabel = (value: LibraryFilter): string => FILTER_LABELS[value] ?? value;

interface LibraryRowProps {
  item: LibraryItem;
  selected: boolean;
  pending: boolean;
  onSelect: (libraryItemId: string) => void;
  onTogglePin: (libraryItemId: string) => void;
}

function LibraryRow({ item, selected, pending, onSelect, onTogglePin }: LibraryRowProps) {
  const { isDragging, listeners, setNodeRef } = useDraggable({
    id: mediaDraggableId('library', item.media_id),
    data: { kind: 'media', mediaId: item.media_id },
  });
  const title = displayTitle(item);

  return (
    <li>
      <div
        className={cn(
          'flex items-center gap-1 rounded-xl py-1 pl-2.5 pr-2 transition-colors',
          selected ? 'bg-[var(--wp-surface-selected)]' : 'hover:bg-[var(--wp-surface-hover)]',
        )}
      >
        <button
          ref={setNodeRef}
          type="button"
          {...listeners}
          aria-pressed={selected}
          onClick={() => onSelect(item.library_item_id)}
          className={cn(
            'flex min-w-0 flex-1 cursor-grab select-none items-center gap-3 rounded-lg py-2 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]',
            isDragging && 'cursor-grabbing opacity-40',
          )}
        >
          <MediaCover
            coverUrl={item.cover_url}
            title={title}
            className="h-11 w-11"
            textClassName="text-[15px]"
          />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[14px] font-semibold leading-5 text-[var(--wp-text-strong)]">
              {title}
            </span>
            <span className="mt-0.5 block truncate text-[12.5px] leading-4 text-[var(--wp-text-faint)]">
              {librarySubtitle(item)}
            </span>
          </span>
        </button>

        <button
          type="button"
          aria-label={item.pinned ? `取消置顶 ${title}` : `置顶 ${title}`}
          aria-pressed={item.pinned}
          aria-busy={pending}
          disabled={pending}
          title={item.pinned ? '取消置顶' : '置顶'}
          onClick={() => onTogglePin(item.library_item_id)}
          className={cn(
            'flex h-8 w-8 flex-none items-center justify-center rounded-lg transition-colors hover:bg-[var(--wp-surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]',
            pending && 'cursor-wait opacity-50',
          )}
        >
          <Pin
            size={15}
            className={cn(
              'rotate-45',
              item.pinned
                ? 'fill-current text-[var(--wp-accent-strong)]'
                : 'text-[var(--wp-text-icon)]',
            )}
            aria-hidden="true"
          />
        </button>
      </div>
    </li>
  );
}

export function LibraryPanel({
  visibleItems,
  totalCount,
  searchText,
  onSearchChange,
  filter,
  onFilterChange,
  selectedId,
  onSelect,
  onTogglePin,
  pinningIds,
  loading,
  error,
  onRetry,
  onClose,
}: LibraryPanelProps) {
  const showEmptyLibrary = !loading && !error && totalCount === 0;

  return (
    <div className="flex h-full w-full flex-col bg-[var(--surface-main)]">
      <div className="flex flex-none items-center justify-between gap-3 px-5 pb-3 pt-[18px]">
        <div className="min-w-0">
          <span className="text-[15px] font-semibold text-[var(--wp-text-strong)]">我的收藏</span>
          <span className="ml-1.5 text-[13px] text-[var(--wp-text-faint)]">· {totalCount}</span>
        </div>
        <button
          type="button"
          aria-label="关闭资源库"
          onClick={onClose}
          className="flex h-8 w-8 flex-none items-center justify-center rounded-lg border border-[var(--wp-border)] text-[var(--wp-text-muted)] transition-colors hover:bg-[var(--wp-surface-hover)] hover:text-[var(--wp-text-secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]"
        >
          <X size={16} aria-hidden="true" />
        </button>
      </div>

      <div className="flex-none px-5">
        <div className="flex h-[38px] items-center gap-2 rounded-xl border border-transparent bg-[var(--wp-surface-field)] px-3 transition-colors focus-within:border-[var(--wp-accent-border)] focus-within:bg-[var(--surface-main)] focus-within:ring-2 focus-within:ring-[var(--wp-accent)]/10">
          <Search size={16} className="flex-none text-[var(--wp-text-faint)]" aria-hidden="true" />
          <input
            type="search"
            value={searchText}
            onChange={(event) => onSearchChange(event.target.value)}
            placeholder="搜索我的收藏..."
            aria-label="搜索我的收藏"
            className="min-w-0 flex-1 bg-transparent text-[13.5px] text-[var(--wp-text-strong)] outline-none placeholder:text-[var(--wp-text-faint)]"
          />
        </div>
      </div>

      <div
        className="flex flex-none flex-wrap items-center gap-1 px-5 pb-3 pt-3"
        role="group"
        aria-label="收藏筛选"
      >
        {FILTER_VALUES.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={filter === value}
            onClick={() => onFilterChange(value)}
            className={cn(
              'h-8 rounded-lg px-3 text-[13.5px] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]',
              filter === value
                ? 'bg-[var(--wp-surface-selected)] font-medium text-[var(--wp-text-strong)]'
                : 'text-[var(--wp-text-muted)] hover:bg-[var(--wp-surface-hover)] hover:text-[var(--wp-text-secondary)]',
            )}
          >
            {filterLabel(value)}
          </button>
        ))}
      </div>

      <div className="flex min-h-0 flex-1 flex-col border-t border-[var(--wp-border-subtle)]">
        {error ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
            <p className="text-[13.5px] font-medium text-[var(--wp-text-secondary)]">
              读取收藏失败，请检查本机登录和服务状态。
            </p>
            <button
              type="button"
              onClick={onRetry}
              className="mt-1 h-8 rounded-lg border border-[var(--wp-border)] px-3 text-[13px] text-[var(--wp-text-body)] transition-colors hover:bg-[var(--wp-surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]"
            >
              重试
            </button>
          </div>
        ) : loading && totalCount === 0 ? (
          <div className="flex flex-1 items-center justify-center px-6">
            <p className="text-[13.5px] text-[var(--wp-text-faint)]">正在读取收藏…</p>
          </div>
        ) : showEmptyLibrary ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-1 px-6 text-center">
            <p className="text-[13.5px] font-medium text-[var(--wp-text-secondary)]">收藏库还是空的</p>
            <p className="text-[12.5px] text-[var(--wp-text-faint)]">先在收藏页添加作品，再回来安排周计划</p>
          </div>
        ) : visibleItems.length === 0 ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-1 px-6 text-center">
            <p className="text-[13.5px] font-medium text-[var(--wp-text-secondary)]">
              没有找到匹配的作品
            </p>
            <p className="text-[12.5px] text-[var(--wp-text-faint)]">试试其他关键词或筛选条件</p>
          </div>
        ) : (
          <ul className={cn('min-h-0 flex-1 overflow-y-auto px-2 py-2', styles.scrollArea)}>
            {visibleItems.map((item) => (
              <LibraryRow
                key={item.library_item_id}
                item={item}
                selected={item.library_item_id === selectedId}
                pending={pinningIds.has(item.library_item_id)}
                onSelect={onSelect}
                onTogglePin={onTogglePin}
              />
            ))}
          </ul>
        )}
      </div>

      <div className="flex flex-none items-center justify-center gap-1.5 border-t border-[var(--wp-border-subtle)] px-4 py-3 text-[12px] text-[var(--wp-text-faint)]">
        <Pin size={12} className="rotate-45" aria-hidden="true" />
        <span className="truncate">点击图钉置顶 · 拖拽到右侧日历即可排期</span>
      </div>
    </div>
  );
}
