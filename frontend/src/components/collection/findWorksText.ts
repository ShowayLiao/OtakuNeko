import { communityProviderLabel } from '@/services/media/displayModel';
import type {
  BangumiCandidate,
  BangumiSearchResult,
  BangumiSourceState,
} from '@/services/v2/bangumi';
import type { LookupSource, LookupSourceSearchResult } from '@/services/v2/catalog';
import { ApiError } from '@/services/v2/http';
import type { TmdbCandidate, TmdbMediaTypeFilter, TmdbPage } from '@/services/v2/tmdb';
import type {
  CatalogSearchResult,
  EntityKind,
  LibraryCommunityRating,
  MediaSummary,
  MediaType,
} from '@/services/v2/types';

export type ExternalSource = `external:${string}`;
export type SearchSource = 'local' | 'bangumi.public' | 'bangumi.archive' | 'tmdb' | ExternalSource;
export type SearchResult =
  | { source: 'local'; result: CatalogSearchResult }
  | { source: 'bangumi.public' | 'bangumi.archive'; result: BangumiSearchResult }
  | { source: ExternalSource; result: LookupSourceSearchResult }
  | {
      source: 'tmdb';
      result: TmdbPage;
      /** The keyword and filter that produced this page, for "加载更多". */
      query: string;
      mediaType: TmdbMediaTypeFilter;
    };

/** Narrow the union without relying on template-literal `startsWith` inference. */
export function externalSearchResult(
  result: SearchResult | null,
): { source: ExternalSource; result: LookupSourceSearchResult } | null {
  if (result === null) return null;
  return result.source.startsWith('external:')
    ? (result as { source: ExternalSource; result: LookupSourceSearchResult })
    : null;
}

const KNOWN_MEDIA_TYPES = new Set<string>([
  'anime',
  'manga',
  'movie',
  'tv',
  'book',
  'game',
  'music',
  'other',
]);
const KNOWN_ENTITY_KINDS = new Set<string>([
  'work',
  'series',
  'season',
  'episode',
  'edition',
  'volume',
  'chapter',
  'track',
]);

/** Source picker options: registry-driven, no per-provider frontend change. */
export function buildSourceOptions(
  sourcesById: Map<string, BangumiSourceState>,
  lookupSources: LookupSource[] | null,
): Array<{ value: SearchSource; label: string }> {
  const options: Array<{ value: SearchSource; label: string }> = [
    { value: 'local', label: '本地目录' },
  ];
  for (const [sourceId, label] of [
    ['bangumi.public', 'Bangumi 在线'],
    ['bangumi.archive', 'Bangumi Archive'],
  ] as const) {
    const state = sourcesById.get(sourceId);
    if (!state?.registered || !state.capabilities.includes('lookup_search')) continue;
    const suffix = state.available
      ? ''
      : `（${sourceUnavailableText(state)}）`;
    options.push({ value: sourceId, label: `${label}${suffix}` });
  }
  // TMDB availability is enforced by the backend on every query; the option
  // stays visible so the user can see the explicit 503/429 guidance instead
  // of the source silently disappearing. Search stays read-only; the preview
  // offers an explicit one-off import action.
  options.push({ value: 'tmdb', label: 'TMDB（手动导入）' });
  // Registry-driven sources join the selector without a frontend change.
  // Providers with a richer local surface (Bangumi, TMDB) keep their
  // dedicated branch and are skipped here.
  for (const lookupSource of lookupSources ?? []) {
    if (
      lookupSource.provider_id === 'bangumi' ||
      lookupSource.provider_id === 'tmdb'
    )
      continue;
    options.push({
      value: `external:${lookupSource.source_id}`,
      label: lookupSource.label || lookupSource.provider_id,
    });
  }
  return options;
}

export function sourceUnavailableText(source: BangumiSourceState | undefined): string {
  if (!source) return '数据源状态未知';
  if (!source.registered) return '数据源未注册';
  if (!source.enabled || source.reason === 'source_disabled') return '数据源已停用';
  switch (source.reason) {
    case 'archive_not_imported':
      return 'Archive 数据集尚未导入';
    case 'provider_not_registered':
      return 'Bangumi Provider 未注册';
    case 'source_needs_configuration':
      return '数据源需要配置';
    default:
      return source.reason ?? source.status;
  }
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case 'source_disabled': return '该数据源已停用，未发起远程查询。';
      case 'archive_not_imported': return 'Bangumi Archive 尚未导入数据集。';
      case 'provider_not_registered': return 'Bangumi Provider 尚未注册。';
      case 'upstream_unavailable': return 'Bangumi 服务暂时不可用，请稍后重试。';
      case 'rate_limited': return 'Bangumi 请求过于频繁，请稍后重试。';
      case 'provider_disabled': return '该数据源已停用，未发起远程查询。';
      case 'unknown_source': return '该数据源未注册或不可查询。';
      case 'provider_capability_unavailable': return '该数据源暂不支持搜索。';
      case 'timeout': return '数据源响应超时，请稍后重试。';
      default: return `请求失败：${error.code}`;
    }
  }
  return '请求失败，请确认本机服务状态后重试。';
}

export function resultErrorText(code: string | null): string | null {
  if (!code) return null;
  switch (code) {
    case 'source_disabled': return '该数据源已停用，未发起远程查询。';
    case 'archive_not_imported': return 'Bangumi Archive 尚未导入数据集。';
    case 'provider_not_registered': return 'Bangumi Provider 尚未注册。';
    case 'upstream_unavailable': return 'Bangumi 服务暂时不可用。';
    case 'rate_limited': return 'Bangumi 请求过于频繁。';
    default: return `来源返回错误：${code}`;
  }
}

export function freshnessLabel(result: BangumiSearchResult): string {
  const source = result.source_id === 'bangumi.archive' ? '离线快照' : '在线数据';
  return `${source} · ${result.freshness}${result.dataset_version ? ` · 版本 ${result.dataset_version}` : ''}`;
}

export function candidateKey(candidate: BangumiCandidate): string {
  return `${candidate.provider_id}:${candidate.entity_type}:${candidate.external_id}`;
}

export function tmdbCandidateKey(candidate: TmdbCandidate): string {
  return `${candidate.provider_id}:${candidate.media_type}:${candidate.external_id}`;
}

export function mediaTypeOf(value: string | null): MediaType {
  return value !== null && KNOWN_MEDIA_TYPES.has(value) ? (value as MediaType) : 'other';
}

export function entityKindOf(value: string | null): EntityKind {
  return value !== null && KNOWN_ENTITY_KINDS.has(value) ? (value as EntityKind) : 'work';
}

/** `BGM 8.1` — a community score is never presented as the user's own rating. */
export function communityScoreText(rating: LibraryCommunityRating): string {
  const span = rating.scale_max - rating.scale_min;
  const normalized = span > 0 ? ((rating.score - rating.scale_min) / span) * 10 : rating.score;
  return `${communityProviderLabel(rating.provider)} ${normalized.toFixed(1)}`;
}

/** Search results show the Chinese title; the original title is not a display name here. */
export function chineseTitleOf(item: MediaSummary): string {
  return item.display_title ?? item.title;
}
