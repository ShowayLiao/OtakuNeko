/**
 * Read-only TMDB client (`/api/v2/tmdb/...`).
 *
 * The TMDB API Read Access Token never reaches the browser: the backend reads
 * it from the encrypted source credential store (or the deployment-level
 * environment fallback) and attaches it server-side. This module therefore
 * only speaks the same-origin DTO contract from
 * `docs/superpowers/plans/2026-12-01-tmdb-source-service.md` §2.
 */

import { ApiError, request, type QueryParams } from "./http";

/** Provider id of the online TMDB source (backend `TMDB_SOURCE_ID`). */
export const TMDB_SOURCE_ID = "tmdb.api";

export const TMDB_LANGUAGES = ["zh-CN", "en-US"] as const;
export type TmdbLanguage = (typeof TMDB_LANGUAGES)[number];

/** Search filter; `all` asks both movie and tv. */
export type TmdbMediaTypeFilter = "all" | "movie" | "tv";
/** Concrete work kind carried by TMDB candidates/details. */
export type TmdbMediaType = "movie" | "tv";
/** Discover classification. `variety` is only allowed for tv. */
export type TmdbDiscoverCategory = "variety";

export const TMDB_ATTRIBUTION =
  "This product uses the TMDB API but is not endorsed or certified by TMDB.";
export const TMDB_ATTRIBUTION_URL = "https://www.themoviedb.org/";

/** `https://www.themoviedb.org/{movie|tv}/{id}` — the public attribution link. */
export function tmdbWorkUrl(mediaType: TmdbMediaType, externalId: string): string {
  return `${TMDB_ATTRIBUTION_URL}${mediaType}/${encodeURIComponent(externalId)}`;
}

export interface TmdbCandidate {
  provider_id: string;
  entity_type: string;
  /** TMDB ids are integers; the contract serializes them as strings. */
  external_id: string;
  media_type: TmdbMediaType;
  title: string;
  original_title: string | null;
  overview: string | null;
  release_date: string | null;
  poster_url: string | null;
  genre_ids: number[];
  rating: number | null;
  vote_count: number | null;
}

export interface TmdbPage {
  source_id: string;
  language: string;
  page: number;
  /** `null` means the current page is the last one. */
  next_page: number | null;
  items: TmdbCandidate[];
}

export interface TmdbSeasonSummary {
  external_id: string | null;
  season_number: number;
  name: string | null;
  overview: string | null;
  air_date: string | null;
  episode_count: number | null;
  poster_url: string | null;
}

export interface TmdbWorkDetail {
  provider_id: string;
  entity_type: string;
  external_id: string;
  media_type: TmdbMediaType;
  title: string;
  original_title: string | null;
  overview: string | null;
  release_date: string | null;
  poster_url: string | null;
  genre_ids: number[];
  genre_names: string[];
  origin_countries: string[];
  show_type: string | null;
  runtime_minutes: number | null;
  seasons: TmdbSeasonSummary[];
}

export interface TmdbEpisode {
  provider_id: string;
  entity_type: string;
  external_id: string;
  parent_external_id: string;
  season_number: number;
  episode_number: number;
  name: string | null;
  overview: string | null;
  air_date: string | null;
  runtime_minutes: number | null;
  still_url: string | null;
  /** TMDB episode score on a 0–10 scale; `null` when not rated yet. */
  rating: number | null;
  vote_count: number | null;
}

export interface TmdbSeason {
  provider_id: string;
  entity_type: string;
  external_id: string;
  parent_external_id: string;
  season_number: number;
  name: string | null;
  overview: string | null;
  air_date: string | null;
  poster_url: string | null;
  episodes: TmdbEpisode[];
}

export interface TmdbSearchInput {
  query: string;
  media_type?: TmdbMediaTypeFilter;
  /** 1-based; the backend rejects pages above 500. */
  page?: number;
  language?: TmdbLanguage;
}

export interface TmdbDiscoverInput {
  media_type: TmdbMediaType;
  country?: string;
  /** Only valid together with `media_type: "tv"`. */
  category?: TmdbDiscoverCategory;
  page?: number;
  language?: TmdbLanguage;
}

function pageQuery(page: number | undefined): QueryParams {
  return page === undefined ? {} : { page };
}

function languageQuery(language: TmdbLanguage | undefined): QueryParams {
  return language === undefined ? {} : { language };
}

export const tmdbService = {
  search(input: TmdbSearchInput): Promise<TmdbPage> {
    return request<TmdbPage>("/tmdb/search", {
      query: {
        query: input.query,
        ...(input.media_type === undefined ? {} : { media_type: input.media_type }),
        ...pageQuery(input.page),
        ...languageQuery(input.language),
      },
    });
  },

  discover(input: TmdbDiscoverInput): Promise<TmdbPage> {
    return request<TmdbPage>("/tmdb/discover", {
      query: {
        media_type: input.media_type,
        ...(input.country === undefined ? {} : { country: input.country }),
        ...(input.category === undefined ? {} : { category: input.category }),
        ...pageQuery(input.page),
        ...languageQuery(input.language),
      },
    });
  },

  getWork(input: {
    media_type: TmdbMediaType;
    external_id: string;
    language?: TmdbLanguage;
  }): Promise<TmdbWorkDetail> {
    return request<TmdbWorkDetail>(
      `/tmdb/works/${input.media_type}/${encodeURIComponent(input.external_id)}`,
      { query: languageQuery(input.language) },
    );
  },

  getSeason(input: {
    external_id: string;
    season_number: number;
    language?: TmdbLanguage;
  }): Promise<TmdbSeason> {
    return request<TmdbSeason>(
      `/tmdb/tv/${encodeURIComponent(input.external_id)}/seasons/${input.season_number}`,
      { query: languageQuery(input.language) },
    );
  },

  getEpisode(input: {
    external_id: string;
    season_number: number;
    episode_number: number;
    language?: TmdbLanguage;
  }): Promise<TmdbEpisode> {
    return request<TmdbEpisode>(
      `/tmdb/tv/${encodeURIComponent(input.external_id)}/seasons/${input.season_number}/episodes/${input.episode_number}`,
      { query: languageQuery(input.language) },
    );
  },
};

/** Error codes the backend documents for the TMDB routes. */
const TMDB_ERROR_MESSAGES: Record<string, string> = {
  source_deployment_locked: "此部署未开启 TMDB 数据读取许可。",
  source_disabled: "TMDB 数据源未启用，请先在数据源设置页启用。",
  source_needs_configuration:
    "TMDB 尚未配置 API Read Access Token，请先在数据源设置页填写。",
  rate_limited: "TMDB 请求过于频繁，请稍后重试。",
  upstream_auth_failed: "TMDB 凭据无效或已过期，请更新 API Read Access Token。",
  upstream_unavailable: "TMDB 服务暂时不可用，请稍后重试。",
  upstream_timeout: "TMDB 响应超时，请稍后重试。",
  not_found: "TMDB 未找到该作品。",
  invalid_query: "搜索关键词不合法。",
  invalid_media_type: "TMDB 媒体类型不合法。",
  invalid_page: "页码超出允许范围。",
  invalid_language: "TMDB 语言设置不合法。",
  invalid_country: "国家/地区代码不合法。",
  invalid_category: "TMDB 分类不合法。",
  invalid_external_id: "TMDB 作品 ID 不合法。",
  invalid_season_number: "季编号不合法。",
  invalid_episode_number: "集编号不合法。",
};

/** User-facing text for a TMDB failure; branches on `ApiError.code`, never on HTTP text. */
export function tmdbErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return TMDB_ERROR_MESSAGES[error.code] ?? `TMDB 请求失败（${error.code}）。`;
  }
  return "TMDB 请求失败，请确认本机服务状态后重试。";
}

/** Same mapping for error codes embedded in a DTO (e.g. `error_code` fields). */
export function tmdbErrorCodeMessage(code: string | null | undefined): string | null {
  if (!code) return null;
  return TMDB_ERROR_MESSAGES[code] ?? null;
}
