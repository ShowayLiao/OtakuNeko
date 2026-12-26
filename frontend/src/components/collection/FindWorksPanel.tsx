'use client';

import { useEffect, useRef } from 'react';
import { Alert, Button, Input, Select, type InputRef } from 'antd';
import { NekoMascot } from '@/components/brand';

import { OnboardingContextBanner } from '@/features/Onboarding/OnboardingContextBanner';
import { GUIDE_EVENTS } from '@/features/Onboarding/useOnboardingStore';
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
  autoFocusQuery = false,
}: {
  libraryItems: LibraryItem[];
  onOpenLibraryItem: (item: LibraryItem) => void;
  /** Notify the Library page that an item was created or refreshed server-side. */
  onCollected?: (item: LibraryItem) => void;
  /** Focus the search input immediately when opened from a search CTA. */
  autoFocusQuery?: boolean;
}) {
  const queryInputRef = useRef<InputRef | null>(null);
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

  useEffect(() => {
    if (!autoFocusQuery) return;
    queryInputRef.current?.focus();
  }, [autoFocusQuery]);

  useEffect(() => {
    const handleFill = (event: Event) => {
      const value = (event as CustomEvent<string>).detail;
      if (typeof value === 'string' && value.trim()) {
        setQuery(value);
      }
    };
    window.addEventListener(GUIDE_EVENTS.FILL_SEARCH_QUERY, handleFill);
    return () => window.removeEventListener(GUIDE_EVENTS.FILL_SEARCH_QUERY, handleFill);
  }, [setQuery]);

  const hasActualResults = Boolean(
    (state.localResult && state.localResult.items.length > 0) ||
      (state.bangumiResult && state.bangumiResult.items.length > 0) ||
      (state.lookupResult && state.lookupResult.result.items.length > 0) ||
      (state.tmdbResult && state.tmdbResult.result.items.length > 0),
  );
  const showResultsBanner =
    hasActualResults && !error && (!activeSourceState || activeSourceState.available);

  return (
    <section
      className="mb-5 rounded-2xl border p-4"
      style={{
        borderColor: 'var(--ds-border-subtle)',
        background: 'var(--ds-surface-raised)',
        boxShadow: 'var(--ds-shadow-card)',
      }}
      aria-label="查找作品"
    >
      <OnboardingContextBanner slot={showResultsBanner ? 'find-works-results' : 'find-works-query'} />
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
          ref={queryInputRef}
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
        <p className="m-0 mt-2 text-xs" style={{ color: 'var(--ds-text-secondary)' }}>正在读取来源状态…</p>
      ) : null}
      {activeSourceState && !activeSourceState.available ? (
        <div
          className="mt-2 flex flex-wrap items-center gap-2 text-xs"
          style={{ color: 'var(--text-secondary)' }}
          data-testid="selected-source-unavailable"
        >
          <span>
            {activeSourceState.label}：{sourceUnavailableText(activeSourceState)}
          </span>
          {activeSourceState.reason === 'source_disabled' ? (
            <a
              href={`/console/settings/data-sources/${activeSourceState.source_id}`}
              className="font-medium hover:underline"
              style={{ color: 'var(--ds-accent-text)' }}
            >
              前往数据源开启 →
            </a>
          ) : null}
        </div>
      ) : null}
      {error ? <Alert className="mt-3" type="error" showIcon message={error} data-testid="find-works-error" /> : null}
      {loading ? (
        <div
          className="mt-3 flex items-center justify-center gap-3 px-4 py-3 text-sm"
          role="status"
          aria-live="polite"
          style={{
            borderRadius: 'var(--ds-radius-lg)',
            background: 'var(--ds-surface-track)',
            color: 'var(--ds-text-secondary)',
          }}
        >
          <NekoMascot action="lookup" play="loop" size={36} decorative />
          <span>正在查找作品</span>
        </div>
      ) : null}

      <FindWorksLocalResults state={state} />
      <FindWorksBangumiResults state={state} />
      <FindWorksLookupResults state={state} />
      <FindWorksTmdbResults state={state} />
    </section>
  );
}
