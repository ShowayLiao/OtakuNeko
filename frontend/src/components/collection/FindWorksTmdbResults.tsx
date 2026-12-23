'use client';

import { Button, Tag } from 'antd';
import { EmptyState } from '@/components/ui/EmptyState';

import { mediaTypeLabel } from '@/components/media/mediaLabels';
import { MediaResultRow } from '@/components/media/MediaResultRow';

import { mediaTypeOf, tmdbCandidateKey } from './findWorksText';
import type { FindWorksSearchState } from './useFindWorksSearch';

/**
 * TMDB stays read-only: the preview opens in the shared window and only the
 * explicit「加入本地收藏」action there writes anything. Pagination appends.
 */
export function FindWorksTmdbResults({ state }: { state: FindWorksSearchState }) {
  const { tmdbResult, openTmdbCandidate, detailLoadingKey, loadingMore, loadMoreTmdb } = state;
  if (!tmdbResult) return null;

  return (
    <div className="mt-3" data-testid="tmdb-search-results">
      <div className="flex flex-wrap gap-2 text-xs" style={{ color: 'var(--ds-text-secondary)' }}>
        <span>TMDB 在线 · 第 {tmdbResult.result.page} 页</span>
        <span>语言 {tmdbResult.result.language}</span>
        <span>只读预览</span>
      </div>
      {tmdbResult.result.items.length === 0 ? (
        <EmptyState variant="banner" mascot="noMatch" mascotPlay="still" className="mt-2">
          TMDB 没有匹配作品
        </EmptyState>
      ) : null}
      <div className="media-result-list mt-2">
        {tmdbResult.result.items.map((candidate) => {
          const key = tmdbCandidateKey(candidate);
          const candidateMediaType = mediaTypeOf(candidate.media_type);
          return (
            <MediaResultRow
              key={key}
              title={candidate.title}
              meta={
                <>
                  <span>{mediaTypeLabel(candidateMediaType)}</span>
                  {candidate.release_date ? <span>{candidate.release_date}</span> : null}
                  {candidate.rating !== null ? (
                    <span className="media-result-row__rating">
                      ★ {candidate.rating.toFixed(1)}
                    </span>
                  ) : null}
                  {candidate.vote_count !== null ? (
                    <span>{candidate.vote_count} 人评分</span>
                  ) : null}
                </>
              }
              badge={<Tag color="blue">TMDB 在线</Tag>}
              coverUrl={candidate.poster_url}
              mediaType={candidateMediaType}
              onSelect={() => void openTmdbCandidate(candidate)}
              selectLabel="查看详情"
              actions={
                <Button
                  size="small"
                  type="text"
                  loading={detailLoadingKey === key}
                  onClick={() => void openTmdbCandidate(candidate)}
                >
                  详情
                </Button>
              }
            />
          );
        })}
      </div>
      {tmdbResult.result.next_page !== null ? (
        <div className="mt-3">
          <Button
            size="small"
            loading={loadingMore}
            data-testid="tmdb-load-more"
            onClick={() => void loadMoreTmdb()}
          >
            加载更多（第 {tmdbResult.result.next_page} 页）
          </Button>
        </div>
      ) : null}
    </div>
  );
}
