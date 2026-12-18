/**
 * Projection of a TMDB search candidate into the shared detail read model.
 *
 * TMDB search and preview are read-only: the deployment's storage policy
 * (`catalog_persistence_allowed = false`) forbids automatic writes, so this
 * projection carries no built-in write action. The caller may attach one
 * explicit, one-off `collect` action for the Batch16 manual import path.
 */

import type { MediaDetailPreview } from "@/services/media/detailController";
import type {
  MediaCommunityRating,
  MediaDetailExtras,
  MediaDisplayModel,
} from "@/services/media/displayModel";
import {
  tmdbWorkUrl,
  type TmdbCandidate,
  type TmdbWorkDetail,
} from "@/services/v2/tmdb";
import type { EntityKind } from "@/services/v2/types";

const KNOWN_ENTITY_KINDS = new Set<string>([
  "work",
  "series",
  "season",
  "episode",
  "edition",
  "volume",
  "chapter",
  "track",
]);

function entityKindOf(value: string, mediaType: string): EntityKind {
  if (KNOWN_ENTITY_KINDS.has(value)) return value as EntityKind;
  return mediaType === "tv" ? "series" : "work";
}

function releaseYearOf(value: string | null): number | null {
  const match = value ? /^(\d{4})/.exec(value) : null;
  return match ? Number(match[1]) : null;
}

/** TMDB scores below 1 mean "not enough votes"; don't present them as a rating. */
function communityRatingOf(
  detail: TmdbWorkDetail,
  candidate: TmdbCandidate,
): MediaCommunityRating | null {
  const score = candidate.rating;
  if (score === null || !Number.isFinite(score) || score <= 0) return null;
  return {
    score: Math.round(score * 10) / 10,
    scaleMin: 0,
    scaleMax: 10,
    provider: "tmdb",
    voteCount: candidate.vote_count,
  };
}

/** Build the shared detail model for a TMDB candidate that stays preview-only. */
export function buildTmdbCandidatePreview(
  detail: TmdbWorkDetail,
  candidate: TmdbCandidate,
): MediaDetailPreview {
  const releaseDate = detail.release_date ?? candidate.release_date;
  const displayTitle = detail.title || candidate.title;
  const originalTitle = detail.original_title ?? candidate.original_title;

  const model: MediaDisplayModel = {
    mediaId: `tmdb:${detail.media_type}:${detail.external_id}`,
    mediaType: detail.media_type,
    entityKind: entityKindOf(detail.entity_type, detail.media_type),
    title: {
      display: displayTitle,
      original:
        originalTitle !== null && originalTitle !== displayTitle
          ? originalTitle
          : null,
      localized: null,
      english: null,
    },
    coverUrl: detail.poster_url ?? candidate.poster_url,
    releaseYear: releaseYearOf(releaseDate),
    externalIds: { tmdb: detail.external_id },
    communityRating: communityRatingOf(detail, candidate),
    collection: null,
    metadata: {
      summary: detail.overview ?? candidate.overview,
      genres: detail.genre_names,
      // Origin countries are TMDB-specific; the preview section renders them
      // instead of misusing the catalog "platforms" field.
      platforms: [],
      episodeCount: null,
      volumeCount: null,
      releaseDate,
      runtimeMinutes: detail.runtime_minutes,
      rank: null,
    },
    detailLoaded: true,
  };

  const extras: MediaDetailExtras = {
    relations: [],
    sources: [
      {
        provider: "tmdb",
        label: "TMDB",
        url: tmdbWorkUrl(detail.media_type, detail.external_id),
        updatedAt: null,
      },
    ],
  };

  return { model, extras, tmdb: { detail } };
}
