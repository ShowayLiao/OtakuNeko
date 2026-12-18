'use client';

import { App } from 'antd';
import { useEffect, useMemo, useRef, useState } from 'react';

import { buildCandidatePreview } from '@/services/media/candidatePreview';
import { openMediaPreview } from '@/services/media/detailController';
import { buildTmdbCandidatePreview } from '@/services/media/tmdbPreview';
import {
  bangumiService,
  type BangumiCandidate,
  type BangumiSourceState,
} from '@/services/v2/bangumi';
import { catalogService } from '@/services/v2/catalog';
import type { LookupSource, LookupSourceCandidate } from '@/services/v2/catalog';
import { idempotencyKeyFor } from '@/services/v2/http';
import { libraryService } from '@/services/v2/library';
import {
  tmdbErrorMessage,
  tmdbService,
  type TmdbCandidate,
  type TmdbMediaTypeFilter,
} from '@/services/v2/tmdb';
import type { LibraryItem, MediaSummary } from '@/services/v2/types';

import {
  buildSourceOptions,
  candidateKey,
  errorText,
  externalSearchResult,
  resultErrorText,
  tmdbCandidateKey,
  type ExternalSource,
  type SearchResult,
  type SearchSource,
} from './findWorksText';

export interface FindWorksSearchOptions {
  libraryItems: LibraryItem[];
  onOpenLibraryItem: (item: LibraryItem) => void;
  /** Notify the Library page that an item was created or refreshed server-side. */
  onCollected?: (item: LibraryItem) => void;
}

/**
 * Owns every piece of state and I/O for the「查找作品」panel: source directory,
 * per-source search, candidate preview/collect and TMDB pagination.
 *
 * Views below (`FindWorks*Results`) are pure projections of the returned state,
 * so request races (requestId/detailRequestId) stay in one owner and the panel
 * shell renders no I/O logic.
 */
export function useFindWorksSearch({
  libraryItems,
  onOpenLibraryItem,
  onCollected,
}: FindWorksSearchOptions) {
  const { message } = App.useApp();
  const [query, setQuery] = useState('');
  const [source, setSource] = useState<SearchSource>('local');
  const [tmdbMediaType, setTmdbMediaType] = useState<TmdbMediaTypeFilter>('all');
  const [sourceStates, setSourceStates] = useState<BangumiSourceState[] | null>(null);
  const [sourceLoadError, setSourceLoadError] = useState<string | null>(null);
  const [lookupSources, setLookupSources] = useState<LookupSource[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SearchResult | null>(null);
  const [collecting, setCollecting] = useState<string | null>(null);
  const [detailLoadingKey, setDetailLoadingKey] = useState<string | null>(null);
  const requestId = useRef(0);
  const detailRequestId = useRef(0);
  const writeKeys = useRef(new Map<string, string>());

  useEffect(() => {
    let active = true;
    void bangumiService.listSources()
      .then((states) => {
        if (!active) return;
        setSourceStates(states);
        setSourceLoadError(null);
      })
      .catch(() => {
        if (active) setSourceLoadError('无法读取 Bangumi 数据源状态。');
      });
    return () => { active = false; };
  }, []);

  useEffect(() => () => {
    requestId.current += 1;
    detailRequestId.current += 1;
  }, []);

  useEffect(() => {
    let active = true;
    // Provider-registry driven: new online lookup sources appear here
    // automatically instead of being hard-coded per provider.
    void catalogService.lookupSources()
      .then((directory) => {
        if (active) setLookupSources(directory.items);
      })
      .catch(() => {
        if (active) setLookupSources([]);
      });
    return () => { active = false; };
  }, []);

  const sourcesById = useMemo(
    () => new Map((sourceStates ?? []).map((item) => [item.source_id, item])),
    [sourceStates],
  );
  const sourceOptions = useMemo(
    () => buildSourceOptions(sourcesById, lookupSources),
    [lookupSources, sourcesById],
  );

  const switchSource = (next: SearchSource) => {
    requestId.current += 1;
    detailRequestId.current += 1;
    setSource(next);
    setLoading(false);
    setLoadingMore(false);
    setError(null);
    setResult(null);
    setDetailLoadingKey(null);
  };

  const changeTmdbMediaType = (value: TmdbMediaTypeFilter) => {
    requestId.current += 1;
    setTmdbMediaType(value);
    setError(null);
    setResult(null);
  };

  const search = async () => {
    const normalized = query.trim();
    if (!normalized) return;
    const currentSource = source;
    const currentRequest = ++requestId.current;
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      if (currentSource === 'local') {
        const found = await catalogService.searchLocal({ query: normalized, limit: 20 });
        if (requestId.current === currentRequest) {
          setResult({ source: 'local', result: found });
        }
      } else if (currentSource === 'tmdb') {
        const found = await tmdbService.search({
          query: normalized,
          media_type: tmdbMediaType,
          page: 1,
        });
        if (requestId.current === currentRequest) {
          setResult({
            source: 'tmdb',
            result: found,
            query: normalized,
            mediaType: tmdbMediaType,
          });
        }
      } else if (currentSource.startsWith('external:')) {
        const found = await catalogService.searchSource({
          source_id: currentSource.slice('external:'.length),
          query: normalized,
          limit: 20,
        });
        if (requestId.current === currentRequest) {
          setResult({ source: currentSource as ExternalSource, result: found });
        }
      } else if (
        currentSource === 'bangumi.public' ||
        currentSource === 'bangumi.archive'
      ) {
        const found = await bangumiService.search({
          query: normalized,
          source_id: currentSource,
          limit: 20,
        });
        if (requestId.current === currentRequest) {
          setResult({ source: currentSource, result: found });
          setError(resultErrorText(found.error_code));
        }
      } else {
        setError('未知数据源。');
      }
    } catch (caught) {
      if (requestId.current === currentRequest) {
        setError(currentSource === 'tmdb' ? tmdbErrorMessage(caught) : errorText(caught));
      }
    } finally {
      if (requestId.current === currentRequest) setLoading(false);
    }
  };

  /** TMDB pages are appended in place; a "load more" never replaces page one. */
  const loadMoreTmdb = async () => {
    if (result === null || result.source !== 'tmdb' || result.result.next_page === null) return;
    const currentRequest = requestId.current;
    setLoadingMore(true);
    try {
      const found = await tmdbService.search({
        query: result.query,
        media_type: result.mediaType,
        page: result.result.next_page,
      });
      if (requestId.current !== currentRequest) return;
      setResult((current) => {
        if (current === null || current.source !== 'tmdb') return current;
        return {
          ...current,
          result: { ...found, items: [...current.result.items, ...found.items] },
        };
      });
    } catch (caught) {
      if (requestId.current === currentRequest) setError(tmdbErrorMessage(caught));
    } finally {
      if (requestId.current === currentRequest) setLoadingMore(false);
    }
  };

  const collectCandidate = async (candidate: BangumiCandidate): Promise<LibraryItem> => {
    const operation = `library.collect:${candidate.provider_id}:${candidate.entity_type}:${candidate.external_id}`;
    setCollecting(operation);
    try {
      const collected = await libraryService.collectCandidate(
        {
          provider: candidate.provider_id,
          entity_type: candidate.entity_type,
          external_id: candidate.external_id,
          status: 'planned',
        },
        { idempotencyKey: idempotencyKeyFor(writeKeys.current, operation) },
      );
      writeKeys.current.delete(operation);
      return collected.item;
    } catch (caught) {
      throw new Error(errorText(caught));
    } finally {
      setCollecting(null);
    }
  };

  /**
   * Online candidates open in the shared collection detail window instead of a
   * private raw-field dialog; collecting happens inside that window.
   */
  const openCandidate = async (candidate: BangumiCandidate) => {
    const currentRequest = ++detailRequestId.current;
    const key = candidateKey(candidate);
    setDetailLoadingKey(key);
    try {
      const details = await bangumiService.getDetail({
        external_id: candidate.external_id,
        source_id: candidate.source_id,
        entity_type: candidate.entity_type,
      });
      if (detailRequestId.current !== currentRequest) return;
      const unavailable = resultErrorText(details.error_code);
      if (unavailable) {
        message.error(unavailable);
        return;
      }
      openMediaPreview({
        ...buildCandidatePreview(details, candidate),
        collect: () => collectCandidate(candidate),
        onCollected: (item) => {
          onCollected?.(item);
          onOpenLibraryItem(item);
        },
      });
    } catch (caught) {
      if (detailRequestId.current === currentRequest) message.error(errorText(caught));
    } finally {
      if (detailRequestId.current === currentRequest) setDetailLoadingKey(null);
    }
  };

  /**
   * Explicitly import one TMDB candidate into the local catalog.
   *
   * TMDB search/preview stay read-only (automatic persistence is disabled by
   * the deployment storage policy), but a trusted user action may materialize
   * one candidate through the shared collection endpoint.
   */
  const collectTmdbCandidate = async (candidate: TmdbCandidate): Promise<LibraryItem> => {
    const operation = `library.collect:tmdb:${candidate.media_type}:${candidate.external_id}`;
    setCollecting(operation);
    try {
      const collected = await libraryService.collectCandidate(
        {
          provider: 'tmdb',
          entity_type: candidate.media_type,
          external_id: candidate.external_id,
          status: 'planned',
        },
        { idempotencyKey: idempotencyKeyFor(writeKeys.current, operation) },
      );
      writeKeys.current.delete(operation);
      return collected.item;
    } catch (caught) {
      throw new Error(errorText(caught));
    } finally {
      setCollecting(null);
    }
  };

  /**
   * TMDB works open in the shared detail window. The preview itself is
   * read-only, and an explicit "add to library" action is the only write path.
   */
  const openTmdbCandidate = async (candidate: TmdbCandidate) => {
    const currentRequest = ++detailRequestId.current;
    const key = tmdbCandidateKey(candidate);
    setDetailLoadingKey(key);
    try {
      const details = await tmdbService.getWork({
        media_type: candidate.media_type,
        external_id: candidate.external_id,
      });
      if (detailRequestId.current !== currentRequest) return;
      openMediaPreview({
        ...buildTmdbCandidatePreview(details, candidate),
        collect: () => collectTmdbCandidate(candidate),
        onCollected: (item) => {
          onCollected?.(item);
          onOpenLibraryItem(item);
        },
      });
    } catch (caught) {
      if (detailRequestId.current === currentRequest) message.error(tmdbErrorMessage(caught));
    } finally {
      if (detailRequestId.current === currentRequest) setDetailLoadingKey(null);
    }
  };

  /** Collect one hit of a registry-driven online source (materializes it). */
  const collectGenericCandidate = async (candidate: LookupSourceCandidate) => {
    const operation = `library.collect:${candidate.provider_id}:${candidate.entity_type}:${candidate.external_id}`;
    setCollecting(operation);
    try {
      const collected = await libraryService.collectCandidate(
        {
          provider: candidate.provider_id,
          entity_type: candidate.entity_type,
          external_id: candidate.external_id,
          status: 'planned',
        },
        { idempotencyKey: idempotencyKeyFor(writeKeys.current, operation) },
      );
      writeKeys.current.delete(operation);
      message.success('已加入本地收藏。');
      onCollected?.(collected.item);
      onOpenLibraryItem(collected.item);
    } catch (caught) {
      message.error(errorText(caught));
    } finally {
      setCollecting(null);
    }
  };

  const collectLocal = async (media: MediaSummary) => {
    if (collecting !== null) return;
    const existing = libraryItems.find((item) => item.media_id === media.media_id);
    if (existing) {
      onOpenLibraryItem(existing);
      return;
    }
    const operation = `library.add:${media.media_id}`;
    setCollecting(operation);
    try {
      const item = await libraryService.addItem(
        { media_id: media.media_id, status: 'planned' },
        { idempotencyKey: idempotencyKeyFor(writeKeys.current, operation) },
      );
      writeKeys.current.delete(operation);
      message.success('已加入本地收藏。');
      onCollected?.(item);
      onOpenLibraryItem(item);
    } catch (caught) {
      message.error(errorText(caught));
    } finally {
      setCollecting(null);
    }
  };

  const activeSourceState =
    source === 'bangumi.public' || source === 'bangumi.archive'
      ? sourcesById.get(source)
      : undefined;
  const localResult = result?.source === 'local' ? result.result : null;
  const bangumiResult =
    result !== null &&
    (result.source === 'bangumi.public' || result.source === 'bangumi.archive')
      ? result.result
      : null;
  const lookupResult = externalSearchResult(result);
  const lookupSourceView = lookupResult
    ? (lookupSources ?? []).find(
        (item) => item.source_id === lookupResult.result.source_id,
      ) ?? null
    : null;
  const tmdbResult = result?.source === 'tmdb' ? result : null;

  return {
    libraryItems,
    query,
    setQuery,
    source,
    tmdbMediaType,
    sourceOptions,
    sourceLoadError,
    sourceStates,
    activeSourceState,
    loading,
    loadingMore,
    error,
    localResult,
    bangumiResult,
    lookupResult,
    lookupSourceView,
    tmdbResult,
    collecting,
    detailLoadingKey,
    changeTmdbMediaType,
    switchSource,
    search,
    loadMoreTmdb,
    collectLocal,
    openCandidate,
    collectGenericCandidate,
    openTmdbCandidate,
  };
}

export type FindWorksSearchState = ReturnType<typeof useFindWorksSearch>;
