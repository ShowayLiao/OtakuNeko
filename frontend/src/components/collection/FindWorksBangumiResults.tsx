'use client';

import { Button, Tag } from 'antd';
import { EmptyState } from '@/components/ui/EmptyState';

import { entityKindLabel, mediaTypeLabel } from '@/components/media/mediaLabels';
import { MediaResultRow } from '@/components/media/MediaResultRow';

import {
  candidateKey,
  entityKindOf,
  freshnessLabel,
  mediaTypeOf,
} from './findWorksText';
import type { FindWorksSearchState } from './useFindWorksSearch';

/** Bangumi online/archive candidates; details open in the shared media window. */
export function FindWorksBangumiResults({ state }: { state: FindWorksSearchState }) {
  const { bangumiResult, openCandidate, detailLoadingKey } = state;
  if (!bangumiResult) return null;

  return (
    <div className="mt-3" data-testid={`bangumi-search-results-${bangumiResult.source_id}`}>
      <div className="flex flex-wrap gap-2 text-xs" style={{ color: 'var(--ds-text-secondary)' }}>
        <span>{freshnessLabel(bangumiResult)}</span>
        {bangumiResult.partial ? <span>部分结果</span> : <span>结果完整</span>}
        {bangumiResult.source_updated_at ? (
          <span>数据更新于 {bangumiResult.source_updated_at}</span>
        ) : null}
      </div>
      {bangumiResult.items.length === 0 ? (
        <EmptyState variant="banner" mascot="noMatch" mascotPlay="still" className="mt-2">
          该来源没有匹配作品
        </EmptyState>
      ) : null}
      <div className="media-result-list mt-2">
        {bangumiResult.items.map((candidate) => {
          const key = candidateKey(candidate);
          const candidateMediaType = mediaTypeOf(candidate.media_type);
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
                <Tag color="blue">
                  {candidate.source_id === 'bangumi.archive' ? '离线快照' : '在线'}
                </Tag>
              }
              coverUrl={candidate.cover_url}
              mediaType={candidateMediaType}
              onSelect={() => void openCandidate(candidate)}
              selectLabel="查看详情"
              actions={
                <Button
                  size="small"
                  type="text"
                  loading={detailLoadingKey === key}
                  onClick={() => void openCandidate(candidate)}
                >
                  详情
                </Button>
              }
            />
          );
        })}
      </div>
    </div>
  );
}
