'use client';

import { MediaActionMenu } from '@/components/media/MediaActionMenu';
import { MediaPoster } from '@/components/media/MediaPoster';
import { MediaPosterCard } from '@/components/media/MediaPosterCard';
import { MediaStatusMenu } from '@/components/media/MediaStatusMenu';
import {
  collectionFromLibraryItem,
  mediaDisplayTitle,
  resolveMediaCardPresentation,
  type MediaDisplayModel,
} from '@/services/media/displayModel';
import { useMediaLibraryStore } from '@/services/media/mediaLibrary';
import type { LibraryStatus } from '@/services/v2/types';

export type MediaDensity = 'compact' | 'standard' | 'large';
export type MediaViewMode = 'poster' | 'list';

export interface MediaCollectionViewProps {
  items: MediaDisplayModel[];
  onOpen: (media: MediaDisplayModel) => void;
  /** Explicit selection mode only; the default poster wall never shows checkboxes. */
  selection?: {
    selectedIds: ReadonlySet<string>;
    onToggle: (mediaId: string) => void;
  };
  onCollectionChanged?: (mediaId: string, status: LibraryStatus) => void;
}

/** Responsive poster wall; column count follows the available width. */
export function MediaPosterGrid({
  items,
  density,
  onOpen,
  selection,
  onCollectionChanged,
}: MediaCollectionViewProps & { density: MediaDensity }) {
  return (
    <div className="media-grid" data-density={density}>
      {items.map((media) => (
        <MediaPosterCard
          key={media.mediaId}
          media={media}
          onOpen={onOpen}
          onCollectionChanged={onCollectionChanged}
          selection={
            selection
              ? {
                  selected: selection.selectedIds.has(media.mediaId),
                  onToggle: () => selection.onToggle(media.mediaId),
                }
              : undefined
          }
        />
      ))}
    </div>
  );
}

/** High-density list view; shares the same models, actions and detail entry. */
export function MediaListView({ items, onOpen, onCollectionChanged }: MediaCollectionViewProps) {
  return (
    <div className="media-list">
      {items.map((media) => (
        <MediaListRow
          key={media.mediaId}
          media={media}
          onOpen={onOpen}
          onCollectionChanged={onCollectionChanged}
        />
      ))}
    </div>
  );
}

function MediaListRow({
  media,
  onOpen,
  onCollectionChanged,
}: {
  media: MediaDisplayModel;
  onOpen: (media: MediaDisplayModel) => void;
  onCollectionChanged?: (mediaId: string, status: LibraryStatus) => void;
}) {
  const item = useMediaLibraryStore((state) => state.items[media.mediaId]);
  const collection = item ? collectionFromLibraryItem(item) : media.collection;
  const presentation = resolveMediaCardPresentation(media, collection);
  const title = mediaDisplayTitle(media);

  return (
    <div className="media-poster-list-item">
      <button
        type="button"
        className="media-poster-list-item__open"
        onClick={() => onOpen(media)}
        aria-label={`查看《${title}》详情`}
      >
        <MediaPoster
          src={media.coverUrl}
          alt={title}
          mediaType={media.mediaType}
          className="media-poster--thumb"
        />
        <span className="media-poster-list-item__body">
          <span className="media-poster-list-item__title" title={title}>
            {title}
          </span>
          <span className="media-poster-list-item__meta">
            <MediaStatusMenu media={media} item={item ?? null} onChanged={onCollectionChanged} />
            {presentation.primary.kind !== 'none' ? (
              <span data-kind={presentation.primary.kind}>{presentation.primary.text}</span>
            ) : null}
          </span>
        </span>
      </button>
      <MediaActionMenu media={media} variant="ghost" />
    </div>
  );
}
