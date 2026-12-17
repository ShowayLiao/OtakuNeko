/**
 * Unified read model for one work, shared by every media surface (poster wall,
 * quick actions, action menu, global detail, search results, agent
 * recommendations).
 *
 * Boundaries:
 * - works metadata (title / cover / summary / year / external ids / community
 *   rating) is projected from the media catalog by the read API;
 * - personal data (status / rating / progress / review / timestamps) only ever
 *   comes from the personal library projection;
 * - nothing is fabricated: a missing cover, year or rating stays `null` and the
 *   surface decides not to render it.
 */

import type {
  EntityKind,
  LibraryCommunityRating,
  LibraryItem,
  LibraryProgressSummary,
  LibraryStatus,
  MediaDetails,
  MediaType,
  SourceValueView,
} from "@/services/v2/types";

/** Progress unit shown next to `current / total` (empty for completion records). */
export type MediaProgressUnit =
  | "episode"
  | "volume"
  | "chapter"
  | "page"
  | "percent"
  | "";

export interface MediaProgressInfo {
  current: number;
  total: number | null;
  unit: MediaProgressUnit;
}

export interface MediaCollectionInfo {
  libraryItemId: string;
  status: LibraryStatus;
  rating: number | null;
  review: string | null;
  tags: string[];
  progress: MediaProgressInfo | null;
  collectedAt: string;
  updatedAt: string;
  revision: number;
  customTitle: string | null;
}

export interface MediaCommunityRating {
  score: number;
  scaleMin: number;
  scaleMax: number;
  provider: string;
  voteCount: number | null;
}

export interface MediaMetadata {
  summary: string | null;
  genres: string[];
  platforms: string[];
  episodeCount: number | null;
  volumeCount: number | null;
  /** Exact release/air date as supplied by a provider (`YYYY-MM-DD`), if any. */
  releaseDate: string | null;
  /** Episode/movie runtime in minutes, if a provider supplied it. */
  runtimeMinutes: number | null;
  /** Provider popularity rank (Bangumi rank), if any. */
  rank: number | null;
}

export interface MediaTitleSet {
  display: string;
  original: string | null;
  localized: string | null;
  english: string | null;
}

export interface MediaDisplayModel {
  mediaId: string;
  mediaType: MediaType;
  entityKind: EntityKind;
  title: MediaTitleSet;
  coverUrl: string | null;
  releaseYear: number | null;
  externalIds: Record<string, string>;
  communityRating: MediaCommunityRating | null;
  collection: MediaCollectionInfo | null;
  metadata: MediaMetadata;
  /** `true` once catalog details were loaded for this work. */
  detailLoaded: boolean;
}

const MEDIA_TYPE_STATUS_LABELS: Partial<
  Record<MediaType, Partial<Record<LibraryStatus, string>>>
> = {
  book: { planned: "想读", in_progress: "在读", completed: "读过" },
  manga: { planned: "想读", in_progress: "在读", completed: "读过" },
  game: { planned: "想玩", in_progress: "在玩", completed: "玩过" },
};

const DEFAULT_STATUS_LABELS: Record<LibraryStatus, string> = {
  planned: "想看",
  in_progress: "在看",
  completed: "已看",
  on_hold: "搁置",
  dropped: "放弃",
};

/** Localized label for a status; reading/playing verbs depend on the media type. */
export function collectionStatusLabel(
  status: LibraryStatus,
  mediaType: MediaType,
): string {
  return MEDIA_TYPE_STATUS_LABELS[mediaType]?.[status] ?? DEFAULT_STATUS_LABELS[status];
}

const PROGRESS_UNIT_LABELS: Record<MediaProgressUnit, string> = {
  episode: "集",
  volume: "卷",
  chapter: "话",
  page: "页",
  percent: "%",
  "": "",
};

export function progressUnitLabel(unit: MediaProgressUnit): string {
  return PROGRESS_UNIT_LABELS[unit];
}

/**
 * Episodes belong to anime, chapters belong to books and manga. The backend progress
 * record only knows `episode | volume | chapter`, so the display unit follows the media
 * type instead of always printing 「集」.
 */
export function progressUnitLabelFor(unit: MediaProgressUnit, mediaType: MediaType): string {
  if (unit === "episode" && mediaType === "manga") return "话";
  if (unit === "episode" && mediaType === "book") return "章";
  return progressUnitLabel(unit);
}

/** `12 / 22`, or `12` when the total is unknown (never a fake percentage). */
export function formatProgress(progress: MediaProgressInfo | null): string | null {
  if (!progress) return null;
  return progress.total === null
    ? String(progress.current)
    : `${progress.current} / ${progress.total}`;
}

export function progressPercent(progress: MediaProgressInfo | null): number | null {
  if (!progress || !progress.total || progress.total <= 0) return null;
  return Math.min(100, Math.round((progress.current / progress.total) * 100));
}

function toProgressInfo(summary: LibraryProgressSummary | null): MediaProgressInfo | null {
  if (!summary) return null;
  return {
    current: summary.current,
    total: summary.total,
    unit: (summary.unit_kind || "") as MediaProgressUnit,
  };
}

export function collectionFromLibraryItem(item: LibraryItem): MediaCollectionInfo {
  return {
    libraryItemId: item.library_item_id,
    status: item.status,
    rating: item.rating,
    review: item.notes,
    tags: item.tags,
    progress: toProgressInfo(item.progress),
    collectedAt: item.created_at,
    updatedAt: item.updated_at,
    revision: item.revision,
    customTitle: item.custom_title,
  };
}

function titleFromLibraryItem(item: LibraryItem): MediaTitleSet {
  const localized = item.display_title ?? null;
  const display = item.custom_title ?? localized ?? item.media_title;
  return { display, original: null, localized, english: null };
}

/** Card-level model straight from a library row (no catalog round-trip). */
export function mediaFromLibraryItem(item: LibraryItem): MediaDisplayModel {
  return {
    mediaId: item.media_id,
    mediaType: item.media_type,
    entityKind: item.entity_kind,
    title: titleFromLibraryItem(item),
    coverUrl: item.cover_url,
    releaseYear: null,
    externalIds: item.bangumi_id ? { bangumi: item.bangumi_id } : {},
    communityRating: communityRatingFromLibraryItem(item),
    collection: collectionFromLibraryItem(item),
    metadata: emptyMetadata(),
    detailLoaded: false,
  };
}

export function emptyMetadata(): MediaMetadata {
  return {
    summary: null,
    genres: [],
    platforms: [],
    episodeCount: null,
    volumeCount: null,
    releaseDate: null,
    runtimeMinutes: null,
    rank: null,
  };
}

function sourceValue(
  values: readonly SourceValueView[],
  field: string,
): unknown {
  const match = values.find((entry) => entry.field === field);
  return match ? match.value : undefined;
}

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) {
    const text = asText(value);
    return text ? [text] : [];
  }
  const entries: string[] = [];
  for (const entry of value) {
    if (typeof entry === "string" && entry.trim().length > 0) {
      entries.push(entry.trim());
      continue;
    }
    if (entry !== null && typeof entry === "object") {
      // Bangumi tags are `{ name, count }` records.
      const name = (entry as { name?: unknown }).name;
      if (typeof name === "string" && name.trim().length > 0) entries.push(name.trim());
    }
  }
  return entries;
}

function asCount(value: unknown): number | null {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

/** Years only; provider dates may be full `YYYY-MM-DD` strings. */
function asYear(value: unknown): number | null {
  const text = asText(value);
  if (!text) return null;
  const match = /^(\d{4})/.exec(text);
  if (!match) return null;
  const year = Number(match[1]);
  return Number.isSafeInteger(year) && year > 0 ? year : null;
}

/** Community score normalized to a 0–10 display scale, or `null` when absent. */
function readCommunityRating(
  details: MediaDetails,
): MediaCommunityRating | null {
  const rating = details.ratings[0];
  if (!rating) return null;
  const span = rating.scale_max - rating.scale_min;
  if (!Number.isFinite(span) || span <= 0) return null;
  const normalized = ((rating.score - rating.scale_min) / span) * 10;
  return {
    score: Math.round(normalized * 10) / 10,
    scaleMin: rating.scale_min,
    scaleMax: rating.scale_max,
    provider: rating.provider,
    voteCount: rating.vote_count,
  };
}

function readTitles(details: MediaDetails): MediaTitleSet {
  const primary = details.titles.find((entry) => entry.is_primary) ?? details.titles[0];
  const localized =
    details.titles.find((entry) => entry.title_type === "translated") ??
    details.titles.find((entry) => entry.title_type === "localized") ??
    details.titles.find((entry) => entry.title_type === "zh") ??
    null;
  const original =
    details.titles.find((entry) => entry.title_type === "original") ?? null;
  const english =
    details.titles.find((entry) => entry.language === "en") ?? null;
  return {
    display: localized?.title ?? primary?.title ?? details.media.title,
    original: original?.title ?? null,
    localized: localized?.title ?? null,
    english: english?.title ?? null,
  };
}

function readExternalIds(details: MediaDetails): Record<string, string> {
  const ids: Record<string, string> = {};
  for (const ref of details.external_refs) {
    if (ref.external_id) ids[ref.provider] = ref.external_id;
  }
  return ids;
}

/** Exact date text from any provider, kept verbatim (no guessed month/day). */
function readReleaseDate(details: MediaDetails): string | null {
  return (
    asText(sourceValue(details.source_values, "date")) ??
    asText(sourceValue(details.source_values, "release_date")) ??
    asText(sourceValue(details.source_values, "first_air_date"))
  );
}

function readMetadata(details: MediaDetails): MediaMetadata {
  return {
    summary: asText(sourceValue(details.source_values, "summary")),
    genres: asStringList(sourceValue(details.source_values, "tags")),
    platforms: asStringList(sourceValue(details.source_values, "platform")),
    episodeCount: asCount(sourceValue(details.source_values, "eps")),
    volumeCount: asCount(sourceValue(details.source_values, "volumes")),
    releaseDate: readReleaseDate(details),
    runtimeMinutes: asCount(sourceValue(details.source_values, "runtime")),
    rank: asCount(sourceValue(details.source_values, "rank")),
  };
}

/** Merge catalog details into a card-level model. */
export function applyMediaDetails(
  model: MediaDisplayModel,
  details: MediaDetails,
): MediaDisplayModel {
  const catalogYear =
    details.media.release_year ?? asYear(sourceValue(details.source_values, "date"));
  return {
    ...model,
    mediaType: details.media.media_type,
    entityKind: details.media.entity_kind,
    title: readTitles(details),
    coverUrl: details.cover_url ?? model.coverUrl,
    releaseYear: catalogYear,
    externalIds: readExternalIds(details),
    communityRating: readCommunityRating(details),
    collection: details.library_item
      ? collectionFromLibraryItem(details.library_item)
      : model.collection,
    metadata: readMetadata(details),
    detailLoaded: true,
  };
}

/** Model for a work opened outside the collection (search, calendar, agent). */
export function mediaFromDetails(details: MediaDetails): MediaDisplayModel {
  const base: MediaDisplayModel = {
    mediaId: details.media.media_id,
    mediaType: details.media.media_type,
    entityKind: details.media.entity_kind,
    title: {
      display: details.media.title,
      original: null,
      localized: null,
      english: null,
    },
    coverUrl: null,
    releaseYear: null,
    externalIds: {},
    communityRating: null,
    collection: null,
    metadata: emptyMetadata(),
    detailLoaded: false,
  };
  return applyMediaDetails(base, details);
}

/** Display title preferring the user's custom title. */
export function mediaDisplayTitle(model: MediaDisplayModel): string {
  return model.collection?.customTitle ?? model.title.display;
}

/* ------------------------------------------------------------------ */
/* Detail-tab extras (P8): relations + data sources                    */
/* ------------------------------------------------------------------ */

/**
 * Relation label for one edge, phrased from this work's point of view.
 * `outgoing` = this work relates to the target (e.g. it is a sequel of the
 * target, so the target is its prequel); `incoming` is the mirror edge.
 */
const RELATION_LABELS: Record<string, { outgoing: string; incoming: string }> = {
  sequel_of: { outgoing: "前作", incoming: "续作" },
  prequel_of: { outgoing: "续作", incoming: "前作" },
  side_story_of: { outgoing: "正传", incoming: "外传" },
  adaptation_of: { outgoing: "原作", incoming: "改编作品" },
  edition_of: { outgoing: "原版", incoming: "其他版本" },
  alternative_version_of: { outgoing: "其他版本", incoming: "其他版本" },
  contains: { outgoing: "包含", incoming: "属于" },
};

export function relationLabel(relationType: string, direction: string): string {
  const labels = RELATION_LABELS[relationType.toLowerCase()];
  if (!labels) return "关联作品";
  return direction.toLowerCase() === "incoming" ? labels.incoming : labels.outgoing;
}

export interface MediaRelationInfo {
  key: string;
  relationType: string;
  direction: string;
  label: string;
  mediaId: string;
  title: string;
  year: number | null;
  mediaType: MediaType;
}

export interface MediaSourceInfo {
  provider: string;
  label: string;
  url: string | null;
  updatedAt: string | null;
}

export interface MediaDetailExtras {
  relations: MediaRelationInfo[];
  sources: MediaSourceInfo[];
}

function laterDate(current: string | null, next: string | null | undefined): string | null {
  if (!next) return current;
  if (!current) return next;
  return next > current ? next : current;
}

/** Low-frequency metadata for the「详细资料」tab; nothing is fabricated. */
export function mediaDetailExtras(details: MediaDetails): MediaDetailExtras {
  const seen = new Set<string>();
  const relations: MediaRelationInfo[] = [];
  for (const relation of details.relations) {
    const media = relation.media;
    if (!media) continue;
    const key = `${relation.relation_type}:${relation.direction}:${media.media_id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    relations.push({
      key,
      relationType: relation.relation_type,
      direction: relation.direction,
      label: relationLabel(relation.relation_type, relation.direction),
      mediaId: media.media_id,
      title: media.title,
      year: media.release_year,
      mediaType: media.media_type,
    });
  }

  const sources = new Map<string, MediaSourceInfo>();
  const noteSource = (
    provider: string,
    updatedAt: string | null | undefined,
    url: string | null | undefined,
  ) => {
    if (!provider) return;
    const current = sources.get(provider);
    sources.set(provider, {
      provider,
      label: communityProviderName(provider),
      url: current?.url ?? url ?? null,
      updatedAt: laterDate(current?.updatedAt ?? null, updatedAt),
    });
  };
  for (const ref of details.source_values) {
    noteSource(ref.provider, ref.source_updated_at ?? ref.fetched_at, null);
  }
  for (const ref of details.ratings) {
    noteSource(ref.provider, ref.source_updated_at ?? ref.fetched_at, null);
  }
  for (const ref of details.external_refs) {
    noteSource(ref.provider, null, ref.url);
  }

  return {
    relations,
    sources: [...sources.values()].sort((left, right) =>
      left.label.localeCompare(right.label),
    ),
  };
}

/* ------------------------------------------------------------------ */
/* Status-driven card presentation (P5)                                */
/* ------------------------------------------------------------------ */

/**
 * The card shows exactly one piece of "most useful" information, chosen by the
 * collection status. Personal and community scores are never mixed: a community
 * score always carries its provider label, and an absent score stays absent.
 */
export type MediaCardPrimary =
  | { kind: 'progress'; text: string }
  | { kind: 'personal-rating'; text: string }
  | { kind: 'community-rating'; text: string; provider: string }
  | { kind: 'none' };

export interface MediaCardPresentation {
  statusLabel: string;
  primary: MediaCardPrimary;
  /** `12 / 22` or a unit-aware sentence when the total is unknown. */
  progressText: string | null;
  progressPercent: number | null;
  /** Accent bar for active progress, muted bar for paused works. */
  barTone: 'accent' | 'muted' | null;
  /** `+1` is only offered for actively watched episodic works. */
  canAdvance: boolean;
}

const COMMUNITY_PROVIDER_LABELS: Record<string, string> = {
  bangumi: 'BGM',
  tmdb: 'TMDB',
  openlibrary: 'OpenLibrary',
  anilist: 'AniList',
  myanimelist: 'MAL',
  mal: 'MAL',
};

export function communityProviderLabel(provider: string): string {
  return COMMUNITY_PROVIDER_LABELS[provider.toLowerCase()] ?? provider.toUpperCase();
}

/** Full provider name, used where the score or source is attributed in words. */
const COMMUNITY_PROVIDER_NAMES: Record<string, string> = {
  bangumi: "Bangumi",
  tmdb: "TMDB",
  openlibrary: "Open Library",
  anilist: "AniList",
  myanimelist: "MyAnimeList",
  mal: "MyAnimeList",
};

export function communityProviderName(provider: string): string {
  return COMMUNITY_PROVIDER_NAMES[provider.toLowerCase()] ?? provider;
}

function normalizeCommunityScore(rating: LibraryCommunityRating): number | null {
  const span = rating.scale_max - rating.scale_min;
  if (!Number.isFinite(span) || span <= 0) return null;
  const normalized = ((rating.score - rating.scale_min) / span) * 10;
  if (!Number.isFinite(normalized) || normalized <= 0) return null;
  return Math.round(normalized * 10) / 10;
}

/** Best community rating known for a library row, normalized to a 0–10 scale. */
export function communityRatingFromLibraryItem(
  item: LibraryItem,
): MediaCommunityRating | null {
  const rating = item.community_rating;
  if (!rating) return null;
  const score = normalizeCommunityScore(rating);
  if (score === null) return null;
  return {
    score,
    scaleMin: rating.scale_min,
    scaleMax: rating.scale_max,
    provider: rating.provider,
    voteCount: rating.vote_count,
  };
}

/**
 * A stored `0` is not a meaningful personal rating: the rating editor only
 * produces 1–10 or `null`, so legacy zero rows are displayed as unrated.
 */
export function personalRatingOf(collection: MediaCollectionInfo | null): number | null {
  const rating = collection?.rating ?? null;
  if (rating === null) return null;
  return rating > 0 ? rating : null;
}

const PROGRESS_VERBS: Record<string, string> = {
  planned: '已看',
  in_progress: '已看',
  on_hold: '已看',
  completed: '已看',
  dropped: '已看',
};

function progressVerb(status: LibraryStatus, mediaType: MediaType, unit: MediaProgressUnit): string {
  if (unit === 'page') return '已读';
  if (mediaType === 'book' || mediaType === 'manga') return '已读';
  if (mediaType === 'game') return '已游玩';
  return PROGRESS_VERBS[status] ?? '已看';
}

function progressSentence(
  progress: MediaProgressInfo,
  status: LibraryStatus,
  mediaType: MediaType,
): string {
  const unit = progressUnitLabelFor(progress.unit, mediaType);
  const verb = progressVerb(status, mediaType, progress.unit);
  return unit ? `${verb} ${progress.current} ${unit}` : `${verb} ${progress.current}`;
}

/** The single most useful line for a card, driven by the collection status. */
export function resolveMediaCardPresentation(
  media: MediaDisplayModel,
  collection: MediaCollectionInfo | null,
): MediaCardPresentation {
  const status = collection?.status ?? null;
  const statusLabel = status ? collectionStatusLabel(status, media.mediaType) : '';
  const progress = collection?.progress ?? null;
  const personalRating = personalRatingOf(collection);
  const community = media.communityRating;
  const communityText =
    community !== null
      ? `${communityProviderLabel(community.provider)} ${community.score.toFixed(1)}`
      : null;

  const progressText =
    progress === null
      ? null
      : progress.current <= 0 && progress.total === null
        ? '尚未开始'
        : progress.total === null
          ? progressSentence(progress, status ?? 'in_progress', media.mediaType)
          : formatProgress(progress);

  const episodicProgress =
    progress !== null && (progress.unit === 'episode' || progress.unit === 'volume' || progress.unit === 'chapter');
  const canAdvance =
    status === 'in_progress' &&
    progress !== null &&
    episodicProgress &&
    (progress.total === null || progress.current < progress.total);

  const base = { statusLabel, progressText, canAdvance } as const;

  switch (status) {
    case 'in_progress':
      return {
        ...base,
        primary: progressText ? { kind: 'progress', text: progressText } : { kind: 'none' },
        progressPercent: progressPercent(progress),
        barTone: progress !== null && progress.total !== null ? 'accent' : null,
      };
    case 'on_hold':
      return {
        ...base,
        primary: progressText ? { kind: 'progress', text: progressText } : { kind: 'none' },
        progressPercent: progressPercent(progress),
        barTone: progress !== null && progress.total !== null ? 'muted' : null,
      };
    case 'completed':
      return {
        ...base,
        primary:
          personalRating !== null
            ? { kind: 'personal-rating', text: `☆ ${personalRating.toFixed(1)}` }
            : { kind: 'none' },
        progressPercent: null,
        barTone: null,
      };
    case 'planned':
      return {
        ...base,
        primary:
          community !== null && communityText !== null
            ? { kind: 'community-rating', text: communityText, provider: community.provider }
            : { kind: 'none' },
        progressPercent: null,
        barTone: null,
      };
    case 'dropped':
      return {
        ...base,
        primary:
          personalRating !== null
            ? { kind: 'personal-rating', text: `☆ ${personalRating.toFixed(1)}` }
            : progressText
              ? { kind: 'progress', text: progressText }
              : { kind: 'none' },
        progressPercent: null,
        barTone: null,
      };
    default:
      return {
        ...base,
        primary:
          personalRating !== null
            ? { kind: 'personal-rating', text: `☆ ${personalRating.toFixed(1)}` }
            : { kind: 'none' },
        progressPercent: null,
        barTone: null,
      };
  }
}
