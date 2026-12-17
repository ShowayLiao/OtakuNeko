'use client';

import { Alert, Button, Input, Select, Spin } from 'antd';

import type { LibraryItem } from '@/services/v2/types';
import type { TmdbMediaTypeFilter } from '@/services/v2/tmdb';

import { FindWorksBangumiResults } from './FindWorksBangumiResults';
import { FindWorksLocalResults } from './FindWorksLocalResults';
import { FindWorksLookupResults } from './FindWorksLookupResults';
import { FindWorksTmdbResults } from './FindWorksTmdbResults';
import { sourceUnavailableText, type SearchSource } from './findWorksText';
import { useFindWorksSearch } from './useFindWorksSearch';

/**
 * Unified search entry for the Library page: source picker + keyword + result
 * lists. All state and I/O live in `useFindWorksSearch`; each result list is an
 * independent component, so this shell only owns the controls and banners.
 */
export function FindWorksPanel({
  libraryItems,
  onOpenLibraryItem,
  onCollected,
}: {
  libraryItems: LibraryItem[];
  onOpenLibraryItem: (item: LibraryItem) => void;
  /** Notify the Library page that an item was created or refreshed server-side. */
  onCollected?: (item: LibraryItem) => void;
}) {
  const state = useFindWorksSearch({ libraryItems, onOpenLibraryItem, onCollected });
  const {
    query,
    setQuery,
    source,
    tmdbMediaType,
    sourceOptions,
    sourceLoadError,
    sourceStates,
    activeSourceState,
    loading,
    error,
    changeTmdbMediaType,
    switchSource,
    search,
  } = state;

  return (
    <section className="mb-5 rounded-xl border border-gray-200 bg-white p-4 shadow-sm" aria-label="查找作品">
      <div className="flex flex-wrap items-center gap-2">
        <div className="mr-2 text-sm font-medium">查找作品</div>
        <Select
          aria-label="作品数据源"
          value={source}
          options={sourceOptions}
          className="w-52"
          onChange={(value: SearchSource) => switchSource(value)}
        />
        {source === 'tmdb' ? (
          <Select<TmdbMediaTypeFilter>
            aria-label="TMDB 媒体类型"
            value={tmdbMediaType}
            className="w-36"
            options={[
              { value: 'all', label: '全部类型' },
              { value: 'movie', label: '电影' },
              { value: 'tv', label: '剧集' },
            ]}
            onChange={changeTmdbMediaType}
          />
        ) : null}
        <Input
          aria-label="查找作品关键词"
          allowClear
          className="max-w-sm"
          placeholder="输入作品名称"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onPressEnter={() => void search()}
        />
        <Button type="primary" loading={loading} onClick={() => void search()}>
          搜索
        </Button>
      </div>

      {sourceLoadError ? (
        <Alert className="mt-3" type="warning" showIcon message={`${sourceLoadError} 外部来源选项暂不可用。`} />
      ) : null}
      {sourceStates === null && !sourceLoadError ? (
        <p className="m-0 mt-2 text-xs text-gray-500">正在读取来源状态…</p>
      ) : null}
      {activeSourceState && !activeSourceState.available ? (
        <p className="m-0 mt-2 text-xs" style={{ color: 'var(--text-secondary)' }} data-testid="selected-source-unavailable">
          {activeSourceState.label}：{sourceUnavailableText(activeSourceState)}
        </p>
      ) : null}
      {error ? <Alert className="mt-3" type="error" showIcon message={error} data-testid="find-works-error" /> : null}
      {loading ? <div className="py-4 text-center"><Spin /></div> : null}

      <FindWorksLocalResults state={state} />
      <FindWorksBangumiResults state={state} />
      <FindWorksLookupResults state={state} />
      <FindWorksTmdbResults state={state} />
    </section>
  );
}
