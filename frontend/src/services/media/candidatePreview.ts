/**
 * Projection of an online provider candidate (Bangumi) into the shared detail
 * read model.
 *
 * The preview deliberately reuses `MediaDisplayModel`, so the collection detail
 * window can render a remote candidate without inventing local personal data:
 * `collection` stays null and the catalog-only fields are left absent instead of
 * being fabricated.
 */

import type { MediaDetailPreview } from "@/services/media/detailController";
import type {
  MediaCommunityRating,
  MediaDetailExtras,
  MediaDisplayModel,
} from "@/services/media/displayModel";
import type {
  BangumiCandidate,
  BangumiDetailResult,
} from "@/services/v2/bangumi";
import type { EntityKind, MediaType } from "@/services/v2/types";

const KNOWN_MEDIA_TYPES = new Set<string>([
  "anime",
  "manga",
  "movie",
  "tv",
  "book",
  "game",
  "music",
  "other",
]);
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

function textValue(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function intValue(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return Math.trunc(value);
  if (typeof value === "string" && /^\d+$/.test(value.trim())) return Number(value);
  return null;
}

function numberValue(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) {
    return Number(value);
  }
  return null;
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((entry) => textValue(entry))
    .filter((entry): entry is string => entry !== null);
}

function recordValue(value: unknown): Record<string, unknown> | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

function mediaTypeOf(value: string | null): MediaType {
  return value !== null && KNOWN_MEDIA_TYPES.has(value)
    ? (value as MediaType)
    : "other";
}

function entityKindOf(value: string | null): EntityKind {
  return value !== null && KNOWN_ENTITY_KINDS.has(value)
    ? (value as EntityKind)
    : "work";
}

interface TitleRecord {
  title: string;
  language: string | null;
  titleType: string | null;
  isPrimary: boolean;
}

function titleRecordsOf(detail: BangumiDetailResult): TitleRecord[] {
  const records: TitleRecord[] = [];
  for (const entry of detail.titles) {
    const record = recordValue(entry);
    if (!record) continue;
    const title = textValue(record.title);
    if (!title) continue;
    records.push({
      title,
      language: textValue(record.language),
      titleType: textValue(record.title_type),
      isPrimary: record.is_primary === true,
    });
  }
  return records;
}

function zhTitleOf(records: TitleRecord[]): string | null {
  const translated = records.find((record) => {
    const language = (record.language ?? "").toLowerCase();
    return (
      record.titleType === "translated" &&
      (language === "zh" || language === "zh-hans" || language === "zh-hant")
    );
  });
  return translated?.title ?? null;
}

function communityRatingOf(detail: BangumiDetailResult): MediaCommunityRating | null {
  for (const entry of detail.ratings) {
    const rating = recordValue(entry);
    if (!rating) continue;
    const score = numberValue(rating.score);
    const scaleMin = numberValue(rating.scale_min) ?? 0;
    const scaleMax = numberValue(rating.scale_max) ?? 10;
    const span = scaleMax - scaleMin;
    if (score === null || !Number.isFinite(span) || span <= 0) continue;
    const normalized = ((score - scaleMin) / span) * 10;
    if (!Number.isFinite(normalized) || normalized <= 0) continue;
    return {
      score: Math.round(normalized * 10) / 10,
      scaleMin,
      scaleMax,
      provider: "bangumi",
      voteCount: intValue(rating.vote_count),
    };
  }
  return null;
}

/** Build the shared detail model for a candidate that is not collected yet. */
export function buildCandidatePreview(
  detail: BangumiDetailResult,
  candidate: BangumiCandidate,
): MediaDetailPreview {
  const fields = recordValue(detail.fields) ?? {};
  const titles = titleRecordsOf(detail);
  const zhTitle = zhTitleOf(titles);
  const primaryTitle =
    titles.find((record) => record.isPrimary)?.title ?? textValue(detail.title);
  const originalTitle =
    titles.find((record) => record.titleType === "original")?.title ?? null;
  const displayTitle = zhTitle ?? primaryTitle ?? candidate.title;
  const platform = textValue(fields.platform);
  const date = textValue(fields.date);
  const yearMatch = date ? /^(\d{4})/.exec(date) : null;
  const releaseYear =
    candidate.release_year ??
    (yearMatch ? Number(yearMatch[1]) : null);

  const model: MediaDisplayModel = {
    mediaId: `bangumi:${detail.entity_type}:${detail.external_id}`,
    mediaType: mediaTypeOf(detail.media_type ?? candidate.media_type),
    entityKind: entityKindOf(detail.entity_kind ?? candidate.entity_kind),
    title: {
      display: displayTitle,
      original:
        originalTitle !== null && originalTitle !== displayTitle
          ? originalTitle
          : null,
      localized: zhTitle,
      english: null,
    },
    // The search candidate carries the provider poster; the detail projection
    // does not repeat it.
    coverUrl: candidate.cover_url ?? null,
    releaseYear,
    externalIds: { bangumi: detail.external_id },
    communityRating: communityRatingOf(detail),
    collection: null,
    metadata: {
      summary: textValue(fields.summary),
      genres: stringList(fields.tags),
      platforms: platform ? [platform] : [],
      episodeCount: intValue(fields.eps),
      volumeCount: intValue(fields.volumes),
      releaseDate: date,
      runtimeMinutes: null,
      rank: intValue(fields.rank),
    },
    detailLoaded: true,
  };

  const extras: MediaDetailExtras = {
    relations: [],
    sources: [
      {
        provider: "bangumi",
        label:
          detail.source_id === "bangumi.archive"
            ? "Bangumi Archive"
            : "Bangumi",
        url: detail.url || candidate.url || null,
        updatedAt: detail.source_updated_at ?? detail.fetched_at ?? null,
      },
    ],
  };

  return { model, extras };
}
