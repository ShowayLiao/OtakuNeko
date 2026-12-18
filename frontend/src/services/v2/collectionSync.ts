import { request } from './http';
import type { IdempotencyOptions, QueryParams } from './http';
import type {
  CollectionSyncPlanSectionPage,
  CollectionSyncPlanSummary,
  CollectionSyncResult,
  CollectionSyncSection,
} from './types';

const DEFAULT_SECTION_LIMIT = 20;

/**
 * One-shot Bangumi collection import: create a plan (snapshot + merge preview +
 * digest), page through its three sections on demand, then apply it once.
 *
 * The apply key is chosen by the caller and must stay stable for the whole plan:
 * retries reuse it and the `/result` lookup takes it as `request_key`, so a
 * timed-out apply can be reconciled without producing a second write.
 */
export const collectionSyncService = {
  createPlan(
    bindingId: string,
    options: IdempotencyOptions = {},
  ): Promise<CollectionSyncPlanSummary> {
    return request<CollectionSyncPlanSummary>(
      `/account-bindings/${encodeURIComponent(bindingId)}/collection-sync/plans`,
      { method: 'POST', body: {}, ...options },
    );
  },

  getPlanSection(
    previewId: string,
    section: CollectionSyncSection,
    query: QueryParams = {},
  ): Promise<CollectionSyncPlanSectionPage> {
    return request<CollectionSyncPlanSectionPage>(
      `/collection-sync/plans/${encodeURIComponent(previewId)}`,
      { query: { section, limit: DEFAULT_SECTION_LIMIT, ...query } },
    );
  },

  applyPlan(
    previewId: string,
    planDigest: string,
    options: IdempotencyOptions = {},
  ): Promise<CollectionSyncResult> {
    return request<CollectionSyncResult>(
      `/collection-sync/plans/${encodeURIComponent(previewId)}/apply`,
      { method: 'POST', body: { plan_digest: planDigest }, ...options },
    );
  },

  getPlanResult(previewId: string, requestKey: string): Promise<CollectionSyncResult> {
    return request<CollectionSyncResult>(
      `/collection-sync/plans/${encodeURIComponent(previewId)}/result`,
      { query: { request_key: requestKey } },
    );
  },
};
