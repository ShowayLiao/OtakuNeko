'use client';

import { App, Button, Dropdown, Modal, Spin, type MenuProps } from 'antd';
import { EmptyState } from '@/components/ui/EmptyState';
import { Trash2 } from 'lucide-react';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { CollectionsEmptyState } from '@/components/collection/CollectionsEmptyState';
import { FindWorksPanel } from '@/components/collection/FindWorksPanel';
import CollectionHeader from '@/components/header/CollectionHeader';
import { MediaListView, MediaPosterGrid, type MediaDensity, type MediaViewMode } from '@/components/media/MediaPosterGrid';
import { OnboardingContextBanner } from '@/features/Onboarding/OnboardingContextBanner';
import { GUIDE_EVENTS } from '@/features/Onboarding/useOnboardingStore';
import { mediaFromLibraryItem } from '@/services/media/displayModel';
import { openMediaDetail, readDeepLinkedMediaId } from '@/services/media/detailController';
import {
  removeCollectionItem,
  updateCollectionStatus,
  useMediaLibraryStore,
} from '@/services/media/mediaLibrary';
import { libraryService } from '@/services/v2/library';
import type { LibraryItem, LibraryStatus } from '@/services/v2/types';

const DENSITY_KEY = 'otakuneko.media.density';
const VIEW_KEY = 'otakuneko.media.view';

const STATUS_LABELS: Array<{ value: LibraryStatus; label: string }> = [
  { value: 'planned', label: '计划中' },
  { value: 'in_progress', label: '进行中' },
  { value: 'completed', label: '已完成' },
  { value: 'on_hold', label: '搁置' },
  { value: 'dropped', label: '放弃' },
];

function statusForFilter(value: string): LibraryStatus | undefined {
  if (value === 'watching') return 'in_progress';
  if (value === 'planned' || value === 'on_hold' || value === 'completed' || value === 'dropped') {
    return value;
  }
  return undefined;
}

function serverMediaType(filterValue: string): LibraryItem['media_type'] | undefined {
  if (filterValue === 'anime') return 'anime';
  if (filterValue === 'tv') return 'tv';
  if (filterValue === 'movies') return 'movie';
  if (filterValue === 'games') return 'game';
  return undefined;
}

function matchesType(item: LibraryItem, filterValue: string): boolean {
  switch (filterValue) {
    case 'books':
      return item.media_type === 'book' || item.media_type === 'manga';
    default:
      return true;
  }
}

function sortItems(items: LibraryItem[], sortValue: string): LibraryItem[] {
  const copy = [...items];
  if (sortValue === 'rating') {
    copy.sort((left, right) => (right.rating ?? -1) - (left.rating ?? -1));
    return copy;
  }
  if (sortValue === 'created_at') {
    copy.sort((left, right) => right.created_at.localeCompare(left.created_at));
    return copy;
  }
  copy.sort((left, right) => right.updated_at.localeCompare(left.updated_at));
  return copy;
}

function readStoredValue<T extends string>(key: string, fallback: T, allowed: readonly T[]): T {
  if (typeof window === 'undefined') return fallback;
  try {
    const stored = window.localStorage.getItem(key);
    return stored && (allowed as readonly string[]).includes(stored) ? (stored as T) : fallback;
  } catch {
    return fallback;
  }
}

export default function CollectionPage() {
  const { message, modal } = App.useApp();
  const [searchKw, setSearchKw] = useState('');
  const [filterValue, setFilterValue] = useState('all');
  const [statusValue, setStatusValue] = useState('all');
  const [sortValue, setSortValue] = useState('updated_at');
  const [density, setDensity] = useState<MediaDensity>('standard');
  const [viewMode, setViewMode] = useState<MediaViewMode>('poster');
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const [addFocusSearch, setAddFocusSearch] = useState(false);
  const [searchResetKey, setSearchResetKey] = useState(0);
  const [selectionMode, setSelectionMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  const listRequestId = useRef(0);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setDensity(readStoredValue<MediaDensity>(DENSITY_KEY, 'standard', ['compact', 'standard', 'large']));
    setViewMode(readStoredValue<MediaViewMode>(VIEW_KEY, 'poster', ['poster', 'list']));
    const deepLinked = readDeepLinkedMediaId();
    if (deepLinked) openMediaDetail(deepLinked);
    const openAddWork = () => {
      setAddFocusSearch(false);
      setAddOpen(true);
    };
    window.addEventListener(GUIDE_EVENTS.OPEN_ADD_WORK, openAddWork);
    return () => window.removeEventListener(GUIDE_EVENTS.OPEN_ADD_WORK, openAddWork);
  }, []);

  const changeDensity = (value: MediaDensity) => {
    setDensity(value);
    try {
      window.localStorage.setItem(DENSITY_KEY, value);
    } catch {
      // storage unavailable: density stays session-local
    }
  };

  const changeViewMode = (value: MediaViewMode) => {
    setViewMode(value);
    try {
      window.localStorage.setItem(VIEW_KEY, value);
    } catch {
      // storage unavailable: view stays session-local
    }
  };

  const fetchItems = useCallback(
    async (after?: string, append = false) => {
      const requestId = ++listRequestId.current;
      setLoading(true);
      setError(null);
      try {
        const page = await libraryService.listItems({
          limit: 100,
          after,
          media_type: serverMediaType(filterValue),
          status: statusForFilter(statusValue),
          query: searchKw.trim() || undefined,
        });
        if (requestId !== listRequestId.current) return;
        const visible = page.items.filter((item) => matchesType(item, filterValue));
        useMediaLibraryStore.getState().track(visible);
        setItems((current) => (append ? [...current, ...visible] : visible));
        setNextCursor(page.next_cursor);
      } catch {
        if (requestId === listRequestId.current) {
          setError('读取收藏失败，请检查本机登录和服务状态。');
        }
      } finally {
        if (requestId === listRequestId.current) setLoading(false);
      }
    },
    [filterValue, searchKw, statusValue],
  );

  useEffect(() => {
    void fetchItems();
    setSelectedIds(new Set());
    return () => {
      listRequestId.current += 1;
    };
  }, [fetchItems]);

  // Infinite loading: fetch the next page when the sentinel becomes visible.
  useEffect(() => {
    const node = sentinelRef.current;
    if (!node || !nextCursor || loading) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          void fetchItems(nextCursor, true);
        }
      },
      { rootMargin: '400px 0px' },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [fetchItems, loading, nextCursor]);

  const sortedItems = useMemo(() => sortItems(items, sortValue), [items, sortValue]);
  const models = useMemo(() => sortedItems.map((item) => mediaFromLibraryItem(item)), [sortedItems]);

  const toggleSelection = (mediaId: string) => {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(mediaId)) next.delete(mediaId);
      else next.add(mediaId);
      return next;
    });
  };

  const selectedItems = useMemo(
    () => sortedItems.filter((item) => selectedIds.has(item.media_id)),
    [selectedIds, sortedItems],
  );

  const batchSetStatus = async (status: LibraryStatus) => {
    if (selectedItems.length === 0) return;
    let failed = 0;
    for (const item of selectedItems) {
      const result = await updateCollectionStatus(item, status);
      if (!result.ok) failed += 1;
    }
    const done = selectedItems.length - failed;
    if (failed === 0) {
      message.success(`已更新 ${done} 部作品的收藏状态。`);
    } else {
      message.error(`已更新 ${done} 部作品，${failed} 部失败（可能已被其他操作修改，请刷新核对）。`);
    }
    setSelectedIds(new Set());
    await fetchItems();
  };

  const batchRemove = () => {
    if (selectedItems.length === 0) return;
    modal.confirm({
      title: `移出收藏（${selectedItems.length} 部作品）`,
      content:
        '移出后，这些作品的个人评分、进度与评价记录会一并移除。确定继续？',
      okText: '移出收藏',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        let failed = 0;
        for (const item of selectedItems) {
          const result = await removeCollectionItem(item);
          if (!result.ok) failed += 1;
        }
        const done = selectedItems.length - failed;
        if (failed === 0) {
          message.success(`已移出 ${done} 部作品。`);
        } else {
          message.error(`已移出 ${done} 部作品，${failed} 部失败（结果未确认，请刷新核对）。`);
        }
        setSelectedIds(new Set());
        await fetchItems();
      },
    });
  };

  const statusMenu: MenuProps['items'] = STATUS_LABELS.map((option) => ({
    key: option.value,
    label: option.label,
    onClick: () => void batchSetStatus(option.value),
  }));

  const selectedCount = selectedIds.size;

  /**
   * Inline status changes (card menu) must respect the active status filter:
   * a work moved out of the current filter leaves the result set instead of
   * lingering in the wrong category.
   */
  const handleCollectionChanged = (mediaId: string, status: LibraryStatus) => {
    const filterStatus = statusForFilter(statusValue);
    if (filterStatus && filterStatus !== status) {
      setItems((current) => current.filter((item) => item.media_id !== mediaId));
      setSelectedIds((current) => {
        if (!current.has(mediaId)) return current;
        const next = new Set(current);
        next.delete(mediaId);
        return next;
      });
    }
  };

  const loadedLabel = statusValue === 'all' && filterValue === 'all' && !searchKw.trim();
  const hasActiveFilter = !loadedLabel;

  const openAddModal = () => {
    setAddFocusSearch(false);
    setAddOpen(true);
  };

  const openSearchModal = () => {
    setAddFocusSearch(true);
    setAddOpen(true);
  };

  const resetFilters = () => {
    setFilterValue('all');
    setStatusValue('all');
    setSearchKw('');
    setSearchResetKey((current) => current + 1);
  };

  const countLabel =
    loading && items.length === 0
      ? '正在读取收藏…'
      : nextCursor
        ? ''
        : loadedLabel
          ? `共 ${items.length} 部作品`
          : `匹配 ${items.length} 部作品`;

  return (
    <div className="collection-page">
      <div className="collection-header-wrap">
        <CollectionHeader
          onSearch={setSearchKw}
          filterValue={filterValue}
          onFilterChange={setFilterValue}
          statusValue={statusValue}
          onStatusChange={setStatusValue}
          sortValue={sortValue}
          onSortChange={setSortValue}
          density={density}
          onDensityChange={changeDensity}
          viewMode={viewMode}
          onViewModeChange={changeViewMode}
          totalCount={items.length}
          searchResetKey={searchResetKey}
          onAddWork={openAddModal}
          selectionMode={selectionMode}
          onToggleSelectionMode={() => {
            setSelectionMode((current) => {
              if (current) setSelectedIds(new Set());
              return !current;
            });
          }}
        />
      </div>

      <div className="collection-body">
        <div className="collection-inner">
          <OnboardingContextBanner slot="collections" />
          <div className="collection-toolbar">
            {countLabel ? <span className="collection-count">{countLabel}</span> : null}
            {selectionMode ? (
              <div className="collection-batch">
                <Button size="small" onClick={() => setSelectedIds(new Set())} disabled={selectedCount === 0}>
                  清空选择
                </Button>
                <Dropdown menu={{ items: statusMenu }} trigger={['click']} disabled={selectedCount === 0}>
                  <Button size="small" disabled={selectedCount === 0}>
                    修改收藏状态
                  </Button>
                </Dropdown>
                <Button size="small" danger icon={<Trash2 size={14} />} disabled={selectedCount === 0} onClick={batchRemove}>
                  移出收藏
                </Button>
                <Button
                  size="small"
                  type="text"
                  onClick={() => {
                    setSelectionMode(false);
                    setSelectedIds(new Set());
                  }}
                >
                  完成
                </Button>
              </div>
            ) : null}
          </div>

          {error ? (
            <div role="alert" style={{ padding: '48px 0', textAlign: 'center', color: 'var(--ds-error)' }}>
              {error}
            </div>
          ) : null}

          {loading && items.length === 0 ? (
            <div style={{ display: 'flex', justifyContent: 'center', padding: 64 }}>
              <Spin />
            </div>
          ) : null}

          {!loading && !error && items.length === 0 ? (
            hasActiveFilter ? (
              <div style={{ padding: '40px 0' }} data-testid="collections-empty-filter">
                <EmptyState
                  variant="banner"
                  mascot="noMatch"
                  mascotPlay="once"
                  className="mx-auto max-w-md py-6"
                  action={
                    <Button onClick={resetFilters}>
                      重置筛选
                    </Button>
                  }
                >
                  没有找到匹配的作品
                </EmptyState>
              </div>
            ) : (
              <CollectionsEmptyState
                onSearchWorks={openSearchModal}
                onAddWork={openAddModal}
              />
            )
          ) : null}

          {models.length > 0 ? (
            viewMode === 'list' && !selectionMode ? (
              <MediaListView
                items={models}
                onOpen={(media) => openMediaDetail(media.mediaId)}
                onCollectionChanged={handleCollectionChanged}
              />
            ) : (
              <MediaPosterGrid
                items={models}
                density={density}
                onOpen={(media) => openMediaDetail(media.mediaId)}
                onCollectionChanged={handleCollectionChanged}
                selection={
                  selectionMode
                    ? { selectedIds: selectedIds, onToggle: toggleSelection }
                    : undefined
                }
              />
            )
          ) : null}

          <div ref={sentinelRef} aria-hidden style={{ height: 1 }} />
          {nextCursor ? (
            <div style={{ display: 'flex', justifyContent: 'center', padding: '24px 0' }}>
              <Button loading={loading} disabled={loading} onClick={() => void fetchItems(nextCursor, true)}>
                加载更多
              </Button>
            </div>
          ) : null}
        </div>
      </div>

      <Modal
        open={addOpen}
        onCancel={() => {
          setAddOpen(false);
          setAddFocusSearch(false);
        }}
        footer={null}
        width={960}
        title={addFocusSearch ? '搜索作品' : '添加作品'}
        destroyOnHidden
        styles={{ body: { maxHeight: '78vh', overflowY: 'auto' } }}
      >
        <FindWorksPanel
          libraryItems={items}
          autoFocusQuery={addFocusSearch}
          onOpenLibraryItem={(item) => {
            setAddOpen(false);
            setAddFocusSearch(false);
            openMediaDetail(item.media_id);
          }}
          onCollected={(item) => {
            useMediaLibraryStore.getState().track([item]);
            window.dispatchEvent(
              new CustomEvent(GUIDE_EVENTS.COLLECTED, {
                detail: { title: item.custom_title ?? item.media_title ?? undefined },
              }),
            );
            setAddOpen(false);
            setAddFocusSearch(false);
            void fetchItems();
          }}
        />
      </Modal>
    </div>
  );
}
