'use client';

import { Button, Tag } from 'antd';
import { EmptyState } from '@/components/ui/EmptyState';

import { mediaTypeLabel } from '@/components/media/mediaLabels';
import { MediaResultRow } from '@/components/media/MediaResultRow';
import {
  collectionFromLibraryItem,
  mediaFromLibraryItem,
  resolveMediaCardPresentation,
} from '@/services/media/displayModel';

import { chineseTitleOf, communityScoreText } from './findWorksText';
import type { FindWorksSearchState } from './useFindWorksSearch';

/** Local-catalog search results; tapping a hit opens or adds the collection item. */
export function FindWorksLocalResults({ state }: { state: FindWorksSearchState }) {
  const { localResult, libraryItems, collecting, collectLocal } = state;
  if (!localResult) return null;

  return (
    <div className="mt-3" data-testid="local-search-results">
      <div className="text-xs" style={{ color: 'var(--ds-text-secondary)' }}>本地目录 · 共 {localResult.items.length} 个结果</div>
      {localResult.items.length === 0 ? (
        <EmptyState variant="banner" mascot="noMatch" mascotPlay="still" className="mt-2">
          本地目录没有匹配作品
        </EmptyState>
      ) : null}
      <div className="media-result-list mt-2">
        {localResult.items.map((item) => {
          const existing = libraryItems.find((entry) => entry.media_id === item.media_id);
          const operation = `library.add:${item.media_id}`;
          const presentation = existing
            ? resolveMediaCardPresentation(
                mediaFromLibraryItem(existing),
                collectionFromLibraryItem(existing),
              )
            : null;
          const collectedMeta = presentation ? (
            <>
              {presentation.statusLabel ? <span>{presentation.statusLabel}</span> : null}
              {presentation.primary.kind === 'personal-rating' ? (
                <span className="media-result-row__rating">{presentation.primary.text}</span>
              ) : presentation.primary.kind !== 'none' ? (
                <span>{presentation.primary.text}</span>
              ) : null}
            </>
          ) : item.community_rating ? (
            <span className="media-result-row__rating">
              {communityScoreText(item.community_rating)}
            </span>
          ) : null;
          return (
            <MediaResultRow
              key={item.media_id}
              title={chineseTitleOf(item)}
              meta={
                <>
                  <span>{mediaTypeLabel(item.media_type)}</span>
                  {item.release_year ? <span>{item.release_year}</span> : null}
                  {collectedMeta}
                </>
              }
              badge={existing ? <Tag color="success">已收藏</Tag> : null}
              coverUrl={item.cover_url ?? null}
              mediaType={item.media_type}
              onSelect={() => void collectLocal(item)}
              selectLabel={existing ? '查看作品' : '加入收藏'}
              actions={
                <Button
                  size="small"
                  type={existing ? 'text' : 'primary'}
                  loading={collecting === operation}
                  disabled={collecting !== null && collecting !== operation}
                  onClick={() => void collectLocal(item)}
                >
                  {existing ? '查看' : '加入收藏'}
                </Button>
              }
            />
          );
        })}
      </div>
    </div>
  );
}
