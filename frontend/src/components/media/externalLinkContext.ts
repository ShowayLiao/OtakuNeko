import type { MediaDisplayModel } from '@/services/media/displayModel';
import type { ExternalLinkContext } from '@/services/media/externalLinkTypes';

/**
 * Builds the resolver context for a media display model.
 *
 * Kept separate from `displayModel.ts` so the external-link module stays the
 * only place that knows about URL templates.
 */
export function externalLinkContextOf(media: MediaDisplayModel): ExternalLinkContext {
  return {
    mediaId: media.mediaId,
    mediaType: media.mediaType,
    title: media.title.display,
    titleOriginal: media.title.original,
    titleLocalized: media.title.localized,
    titleEnglish: media.title.english,
    year: media.releaseYear,
    externalIds: media.externalIds,
  };
}
