import { request } from "./http";
import type { QueryParams } from "./http";
import type {
  BroadcastSlotView,
  CatalogSearchResult,
  IsoDateTime,
  MaterializationResult,
  MediaDetails,
} from "./types";

export const SEARCH_POLICIES = [
  "auto",
  "local_preferred",
  "online_preferred",
  "offline_only",
] as const;

export type SearchPolicy = (typeof SEARCH_POLICIES)[number];

export interface CatalogSearchParams {
  query: string;
  media_types?: readonly string[];
  entity_kinds?: readonly string[];
  languages?: readonly string[];
  include_private?: boolean;
  limit?: number;
  cursor?: string;
}

/** One enabled online lookup source, as published by the provider registry. */
export interface LookupSource {
  source_id: string;
  provider_id: string;
  label: string;
  priority: number;
  media_types: string[];
  entity_kinds: string[];
  catalog_persistence_allowed: boolean;
  attribution_text: string;
  attribution_url: string | null;
}

export interface LookupSourceDirectory {
  items: LookupSource[];
  fetched_at: IsoDateTime;
}

export interface LookupSourceSearchParams {
  source_id: string;
  query: string;
  limit?: number;
  language?: string;
}

/** One provider search hit normalized by the backend for every online source. */
export interface LookupSourceCandidate {
  source_id: string;
  provider_id: string;
  external_id: string;
  entity_type: string;
  media_type: string;
  entity_kind: string;
  title: string;
  original_title: string | null;
  language: string | null;
  release_year: number | null;
  score: number | null;
  cover_url: string | null;
}

export interface LookupSourceSearchResult {
  source_id: string;
  provider_id: string;
  query: string;
  items: LookupSourceCandidate[];
  next_cursor: string | null;
  partial: boolean;
  fetched_at: IsoDateTime;
  source_updated_at: IsoDateTime | null;
  catalog_persistence_allowed: boolean;
  attribution_text: string;
  attribution_url: string | null;
}

export const catalogService = {
  searchLocal(params: CatalogSearchParams): Promise<CatalogSearchResult> {
    const query: QueryParams = { query: params.query };
    if (params.media_types) query.media_types = params.media_types;
    if (params.entity_kinds) query.entity_kinds = params.entity_kinds;
    if (params.languages) query.languages = params.languages;
    if (params.include_private !== undefined)
      query.include_private = params.include_private;
    if (params.limit !== undefined) query.limit = params.limit;
    if (params.cursor) query.cursor = params.cursor;
    return request<CatalogSearchResult>("/catalog/local-search", { query });
  },

  /**
   * Enabled online lookup sources (provider registry driven).
   *
   * Search surfaces must read this directory instead of hard-coding source
   * ids: a newly registered provider that declares `lookup_search` appears
   * here and becomes selectable/default without a frontend change.
   */
  lookupSources(): Promise<LookupSourceDirectory> {
    return request<LookupSourceDirectory>("/catalog/lookup-sources");
  },

  /** Search one online lookup source; the path is the source id from `lookupSources`. */
  searchSource(params: LookupSourceSearchParams): Promise<LookupSourceSearchResult> {
    const query: QueryParams = { query: params.query };
    if (params.limit !== undefined) query.limit = params.limit;
    if (params.language) query.language = params.language;
    return request<LookupSourceSearchResult>(
      `/catalog/lookup-sources/${encodeURIComponent(params.source_id)}/search`,
      { query },
    );
  },

  getMedia(
    mediaId: string,
    options: { refresh?: boolean; policy?: SearchPolicy } = {},
  ): Promise<MediaDetails> {
    const query: QueryParams = {};
    if (options.refresh) query.refresh = true;
    if (options.policy) query.policy = options.policy;
    return request<MediaDetails>(
      `/catalog/media/${encodeURIComponent(mediaId)}`,
      {
        query: Object.keys(query).length ? query : undefined,
      },
    );
  },

  listBroadcasts(mediaId: string): Promise<BroadcastSlotView[]> {
    return request<BroadcastSlotView[]>(
      `/catalog/media/${encodeURIComponent(mediaId)}/broadcasts`,
    );
  },

  /**
   * Explicitly materialize a remote platform candidate into the local catalog
   * (C2-light: creates the local media only, no library item). Idempotent on
   * the external identity, so replaying the same triple reuses existing media.
   */
  materializeExternalRef(input: {
    provider: string;
    entity_type: string;
    external_id: string;
    language?: string;
  }): Promise<MaterializationResult> {
    return request<MaterializationResult>(
      "/catalog/external-refs/materialize",
      {
        method: "POST",
        body: input,
      },
    );
  },
};
