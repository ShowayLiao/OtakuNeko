import { request } from './http';
import type { IdempotencyOptions, QueryParams } from './http';
import { notifyLibraryContentChanged } from './library';
import type {
  CollectionSyncPlanSectionPage,
  CollectionSyncPlanSummary,
  CollectionSyncResult,
  CollectionSyncSection,
} from './types';

const DEFAULT_SECTION_LIMIT = 20;

function notifyConfirmedImport(result: CollectionSyncResult): void {
  // Only a receipt with actually completed imports proves the collection
  // count changed. Preview, cancellation, pending-with-zero and failed reads
  // stay silent so the cached aggregate is not invalidated spuriously.
  if (result.imported_items > 0) notifyLibraryContentChanged();
}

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

  async applyPlan(
    previewId: string,
    planDigest: string,
    options: IdempotencyOptions = {},
  ): Promise<CollectionSyncResult> {
    const result = await request<CollectionSyncResult>(
      `/collection-sync/plans/${encodeURIComponent(previewId)}/apply`,
      { method: 'POST', body: { plan_digest: planDigest }, ...options },
    );
    notifyConfirmedImport(result);
    return result;
  },

  async getPlanResult(previewId: string, requestKey: string): Promise<CollectionSyncResult> {
    // Reconciliation after an interrupted apply is also a confirmed business
    // success when the receipt reports imported items.
    const result = await request<CollectionSyncResult>(
      `/collection-sync/plans/${encodeURIComponent(previewId)}/result`,
      { query: { request_key: requestKey } },
    );
    notifyConfirmedImport(result);
    return result;
  },
};
