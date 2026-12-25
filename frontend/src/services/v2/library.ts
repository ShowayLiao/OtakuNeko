import { request } from "./http";
import type { IdempotencyOptions } from "./http";
import type { QueryParams } from "./http";
import type {
  CollectedMedia,
  LibraryHistoryPage,
  LibraryItem,
  LibraryLookupResult,
  LibraryPage,
  LibraryStatus,
  LocalMedia,
  MediaType,
  EntityKind,
} from "./types";

export interface LibraryListParams {
  status?: LibraryStatus;
  tag?: string;
  media_type?: MediaType;
  query?: string;
  limit?: number;
  after?: string;
}

export interface AddLibraryItem {
  media_id: string;
  status?: LibraryStatus;
  rating?: number | null;
  notes?: string | null;
  tags?: string[];
  expected_revision?: number;
}

export type UpdateLibraryItem = Partial<
  Pick<
    LibraryItem,
    "status" | "rating" | "notes" | "tags" | "custom_title" | "pinned"
  >
> & { expected_revision: number };

export interface CollectCandidate {
  provider: string;
  entity_type: string;
  external_id: string;
  status?: LibraryStatus;
  rating?: number | null;
  notes?: string | null;
  tags?: string[];
  expected_revision?: number;
}

export interface LibraryMediaTypeStats {
  total: number;
  by_media_type: Record<string, number>;
}

export const LIBRARY_CONTENT_CHANGED_EVENT = "otakuneko:library-content-changed";

export function notifyLibraryContentChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(LIBRARY_CONTENT_CHANGED_EVENT));
  }
}

export interface LibraryHistoryParams {
  media_id?: string;
  after_sequence?: number;
  limit?: number;
  event_types?: readonly string[];
}

export const libraryService = {
  listItems(params: LibraryListParams = {}): Promise<LibraryPage> {
    const query: QueryParams = {
      status: params.status,
      tag: params.tag,
      media_type: params.media_type,
      query: params.query,
      limit: params.limit,
      after: params.after,
    };
    return request<LibraryPage>("/library/items", { query });
  },

  /** Lightweight owner-scoped counts; never downloads the collection DTOs. */
  stats(): Promise<LibraryMediaTypeStats> {
    return request<LibraryMediaTypeStats>("/library/stats");
  },

  createLocalMedia(
    input: {
      title: string;
      media_type: MediaType;
      entity_kind: EntityKind;
    },
    options: IdempotencyOptions = {},
  ): Promise<LocalMedia> {
    return request<LocalMedia>("/library/media", {
      method: "POST",
      body: input,
      ...options,
    });
  },

  async addItem(
    input: AddLibraryItem,
    options: IdempotencyOptions = {},
  ): Promise<LibraryItem> {
    const result = await request<LibraryItem>("/library/items", {
      method: "POST",
      body: input,
      ...options,
    });
    notifyLibraryContentChanged();
    return result;
  },

  updateItem(
    itemId: string,
    patch: UpdateLibraryItem,
    options: IdempotencyOptions = {},
  ): Promise<LibraryItem> {
    return request<LibraryItem>(
      `/library/items/${encodeURIComponent(itemId)}`,
      {
        method: "PATCH",
        body: patch,
        ...options,
      },
    );
  },

  async removeItem(
    itemId: string,
    expectedRevision: number,
    options: IdempotencyOptions = {},
  ): Promise<void> {
    await request<void>(`/library/items/${encodeURIComponent(itemId)}`, {
      method: "DELETE",
      body: { expected_revision: expectedRevision },
      ...options,
    });
    notifyLibraryContentChanged();
  },

  /** Materialize a provider candidate on demand and add it to the personal library. */
  async collectCandidate(
    input: CollectCandidate,
    options: IdempotencyOptions = {},
  ): Promise<CollectedMedia> {
    const result = await request<CollectedMedia>("/library/collect", {
      method: "POST",
      body: input,
      ...options,
    });
    notifyLibraryContentChanged();
    return result;
  },

  history(params: LibraryHistoryParams = {}): Promise<LibraryHistoryPage> {
    const query: QueryParams = {
      media_id: params.media_id,
      after_sequence: params.after_sequence,
      limit: params.limit,
      event_types: params.event_types,
    };
    return request<LibraryHistoryPage>("/library/history", { query });
  },

  /** Batch collection state for search cards (bounded to 50 media ids). */
  lookup(mediaIds: readonly string[]): Promise<LibraryLookupResult> {
    return request<LibraryLookupResult>("/library/lookup", {
      method: "POST",
      body: { media_ids: mediaIds },
    });
  },
};
