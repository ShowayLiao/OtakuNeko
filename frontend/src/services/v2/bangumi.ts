import { request } from './http';
import type { QueryParams } from './http';

export interface BangumiSourceState {
  source_id: string;
  provider_id: string;
  label: string;
  registered: boolean;
  enabled: boolean;
  available: boolean;
  status: string;
  reason: string | null;
  capabilities: string[];
  dataset_version: string | null;
  updated_at: string | null;
  freshness_seconds: number | null;
}

export interface BangumiCandidate {
  provider_id: string;
  entity_type: string;
  external_id: string;
  url: string | null;
  media_type: string;
  entity_kind: string;
  title: string;
  language: string | null;
  release_year: number | null;
  score: number | null;
  cover_url: string | null;
  source_id: string;
}

export interface BangumiSearchResult {
  query: string;
  source_id: string;
  status: string;
  items: BangumiCandidate[];
  partial: boolean;
  error_code: string | null;
  fetched_at: string;
  freshness: string;
  dataset_version: string | null;
  source_updated_at: string | null;
  next_cursor: string | null;
}

export interface BangumiDetailResult {
  source_id: string;
  status: string;
  provider_id: string;
  entity_type: string;
  external_id: string;
  url: string | null;
  media_type: string | null;
  entity_kind: string | null;
  title: string | null;
  titles: Array<Record<string, unknown>>;
  fields: Record<string, unknown>;
  ratings: Array<Record<string, unknown>>;
  source_updated_at: string | null;
  fetched_at: string;
  freshness: string;
  dataset_version: string | null;
  error_code: string | null;
}

export const bangumiService = {
  listSources(): Promise<BangumiSourceState[]> {
    return request<BangumiSourceState[]>('/bangumi/sources');
  },

  search(input: {
    query: string;
    source_id: string;
    limit?: number;
    cursor?: string;
    media_types?: readonly string[];
  }): Promise<BangumiSearchResult> {
    const query: QueryParams = {
      query: input.query,
      source_id: input.source_id,
      limit: input.limit,
      cursor: input.cursor,
      media_types: input.media_types,
    };
    return request<BangumiSearchResult>('/bangumi/search', { query });
  },

  getDetail(input: {
    external_id: string;
    source_id: string;
    entity_type: string;
  }): Promise<BangumiDetailResult> {
    return request<BangumiDetailResult>(
      `/bangumi/subjects/${encodeURIComponent(input.external_id)}`,
      {
        query: { source_id: input.source_id, entity_type: input.entity_type },
      },
    );
  },
};
