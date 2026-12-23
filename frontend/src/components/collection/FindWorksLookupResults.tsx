'use client';

import { Button, Tag } from 'antd';
import { EmptyState } from '@/components/ui/EmptyState';

import { entityKindLabel, mediaTypeLabel } from '@/components/media/mediaLabels';
import { MediaResultRow } from '@/components/media/MediaResultRow';

import { entityKindOf, mediaTypeOf } from './findWorksText';
import type { FindWorksSearchState } from './useFindWorksSearch';

/**
 * Hits from registry-driven online sources. Read-only sources show「只读」and
 * never expose a collect action; writable ones materialize on explicit click.
 */
export function FindWorksLookupResults({ state }: { state: FindWorksSearchState }) {
  const { lookupResult, lookupSourceView, collecting, collectGenericCandidate } = state;
  if (!lookupResult) return null;

  return (
    <div
      className="mt-3"
      data-testid={`lookup-search-results-${lookupResult.result.source_id}`}
    >
      <div className="flex flex-wrap gap-2 text-xs" style={{ color: 'var(--ds-text-secondary)' }}>
        <span>{lookupSourceView?.label ?? lookupResult.result.provider_id}</span>
        <span>共 {lookupResult.result.items.length} 个结果</span>
        {lookupResult.result.partial ? <span>部分结果</span> : null}
        {lookupResult.result.attribution_text ? (
          <span>{lookupResult.result.attribution_text}</span>
        ) : null}
        {lookupResult.result.catalog_persistence_allowed ? null : (
          <span>只读来源，不可收藏</span>
        )}
      </div>
      {lookupResult.result.items.length === 0 ? (
        <EmptyState variant="banner" mascot="noMatch" mascotPlay="still" className="mt-2">
          该来源没有匹配作品
        </EmptyState>
      ) : null}
      <div className="media-result-list mt-2">
        {lookupResult.result.items.map((candidate) => {
          const key = `${candidate.provider_id}:${candidate.entity_type}:${candidate.external_id}`;
          const candidateMediaType = mediaTypeOf(candidate.media_type);
          const operation = `library.collect:${candidate.provider_id}:${candidate.entity_type}:${candidate.external_id}`;
          const hasUpdate = collecting === operation;
          return (
            <MediaResultRow
              key={key}
              title={candidate.title}
              meta={
                <>
                  <span>{mediaTypeLabel(candidateMediaType)}</span>
                  <span>{entityKindLabel(entityKindOf(candidate.entity_kind))}</span>
                  {candidate.release_year ? <span>{candidate.release_year}</span> : null}
                  {candidate.score !== null ? (
                    <span className="media-result-row__rating">
                      ★ {candidate.score.toFixed(1)}
                    </span>
                  ) : null}
                </>
              }
              badge={
                <Tag
                  color={
                    lookupResult.result.catalog_persistence_allowed ? 'blue' : 'default'
                  }
                >
                  {lookupSourceView?.label ?? lookupResult.result.provider_id}
                </Tag>
              }
              coverUrl={candidate.cover_url}
              mediaType={candidateMediaType}
              onSelect={
                lookupResult.result.catalog_persistence_allowed
                  ? () => void collectGenericCandidate(candidate)
                  : undefined
              }
              selectLabel={
                lookupResult.result.catalog_persistence_allowed ? '加入收藏' : '只读预览'
              }
              actions={
                lookupResult.result.catalog_persistence_allowed ? (
                  <Button
                    size="small"
                    type="text"
                    loading={hasUpdate}
                    disabled={collecting !== null && collecting !== operation}
                    onClick={() => void collectGenericCandidate(candidate)}
                  >
                    加入收藏
                  </Button>
                ) : (
                  <span className="text-xs" style={{ color: 'var(--ds-text-secondary)' }}>只读</span>
                )
              }
            />
          );
        })}
      </div>
    </div>
  );
}
