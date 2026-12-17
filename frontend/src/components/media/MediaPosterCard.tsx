'use client';

import { App } from 'antd';
import { memo, useState } from 'react';

import { MediaPoster } from '@/components/media/MediaPoster';
import { MediaQuickActions } from '@/components/media/MediaQuickActions';
import { MediaStatusMenu } from '@/components/media/MediaStatusMenu';
import {
  collectionFromLibraryItem,
  mediaDisplayTitle,
  resolveMediaCardPresentation,
  type MediaDisplayModel,
} from '@/services/media/displayModel';
import { advanceProgress, useMediaLibraryStore } from '@/services/media/mediaLibrary';
import type { LibraryStatus } from '@/services/v2/types';

export interface MediaPosterCardProps {
  media: MediaDisplayModel;
  onOpen: (media: MediaDisplayModel) => void;
  /** Present only in the collection page's explicit selection mode. */
  selection?: {
    selected: boolean;
    onToggle: () => void;
  };
  /** Lets the page re-apply its status filter after an inline status change. */
  onCollectionChanged?: (mediaId: string, status: LibraryStatus) => void;
}

/**
 * Status-driven poster card (P5): the cover, the title, and exactly one piece of
 * information chosen by the collection status — progress while watching, the
 * personal rating once finished, the community score while planned.
 */
export const MediaPosterCard = memo(function MediaPosterCard({
  media,
  onOpen,
  selection,
  onCollectionChanged,
}: MediaPosterCardProps) {
  const { message } = App.useApp();
  const item = useMediaLibraryStore((state) => state.items[media.mediaId]);
  const collection = item ? collectionFromLibraryItem(item) : media.collection;
  const presentation = resolveMediaCardPresentation(media, collection);
  const title = mediaDisplayTitle(media);
  const [advancing, setAdvancing] = useState(false);

  const advance = async () => {
    setAdvancing(true);
    try {
      const result = await advanceProgress(media.mediaId);
      if (result.ok) {
        message.success('已记录下一集。');
      } else {
        message.error(result.error ?? '进度更新失败，请重试。');
      }
    } finally {
      setAdvancing(false);
    }
  };

  return (
    <article className="media-card">
      <MediaPoster src={media.coverUrl} alt={title} mediaType={media.mediaType}>
        <button
          type="button"
          className="media-card__open"
          onClick={() => onOpen(media)}
          aria-label={`查看《${title}》详情`}
        />
        <MediaQuickActions media={media} />
        {selection ? (
          <label className="media-card__select">
            <input
              type="checkbox"
              checked={selection.selected}
              onChange={selection.onToggle}
              aria-label={`选择《${title}》`}
            />
            <span>{selection.selected ? '已选' : '选择'}</span>
          </label>
        ) : null}
      </MediaPoster>

      <div className="media-card__title" title={title}>
        {title}
      </div>

      <div className="media-card__meta">
        <MediaStatusMenu media={media} item={item ?? null} onChanged={onCollectionChanged} />
        <span className="media-card__info">
          {presentation.primary.kind !== 'none' ? (
            <span
              className="media-card__primary"
              data-kind={presentation.primary.kind}
              title={
                presentation.primary.kind === 'community-rating'
                  ? `社区评分（来源：${presentation.primary.provider}），不是你的个人评分`
                  : presentation.primary.kind === 'personal-rating'
                    ? '你的个人评分'
                    : undefined
              }
            >
              {presentation.primary.text}
            </span>
          ) : null}
          {presentation.canAdvance ? (
            <button
              type="button"
              className="media-card__advance"
              onClick={(event) => {
                event.stopPropagation();
                void advance();
              }}
              disabled={advancing}
              aria-label={`记录看完下一集《${title}》`}
              title="记录看完下一集"
            >
              +1
            </button>
          ) : null}
        </span>
      </div>

      {presentation.barTone && presentation.progressPercent !== null ? (
        <div
          className="media-card__bar"
          data-tone={presentation.barTone}
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(presentation.progressPercent)}
          aria-label={`${title}观看进度`}
        >
          <span style={{ width: `${presentation.progressPercent}%` }} />
        </div>
      ) : null}
    </article>
  );
});
