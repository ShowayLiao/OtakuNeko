import { request } from './http';
import type { IdempotencyOptions, QueryParams } from './http';
import type {
  MergeChoice,
  MergeConfirmation,
  MergePreviewPage,
  MergeReceipt,
  MergeSelection,
} from './types';

export const mergeService = {
  createPreview(snapshotId: string, options: IdempotencyOptions = {}): Promise<MergePreviewPage> {
    return request<MergePreviewPage>('/merge-previews', {
      method: 'POST',
      body: { snapshot_id: snapshotId },
      query: { limit: 100 },
      ...options,
    });
  },

  getPreview(previewId: string, query: QueryParams = {}): Promise<MergePreviewPage> {
    return request<MergePreviewPage>(
      `/merge-previews/${encodeURIComponent(previewId)}`,
      { query: { limit: 100, ...query } },
    );
  },

  saveSelections(
    previewId: string,
    choices: MergeChoice[],
    options: IdempotencyOptions = {},
  ): Promise<MergeSelection[]> {
    return request<MergeSelection[]>(
      `/merge-previews/${encodeURIComponent(previewId)}/selections`,
      { method: 'PUT', body: { choices }, ...options },
    );
  },

  issueConfirmation(
    previewId: string,
    selectionIds: string[],
    options: IdempotencyOptions = {},
  ): Promise<MergeConfirmation> {
    return request<MergeConfirmation>(
      `/merge-previews/${encodeURIComponent(previewId)}/confirmations`,
      { method: 'POST', body: { selection_ids: selectionIds }, ...options },
    );
  },

  commit(
    previewId: string,
    selectionIds: string[],
    confirmationRef: string,
    options: IdempotencyOptions = {},
  ): Promise<MergeReceipt> {
    return request<MergeReceipt>(
      `/merge-previews/${encodeURIComponent(previewId)}/commit`,
      {
        method: 'POST',
        body: { selection_ids: selectionIds },
        headers: { 'x-merge-confirmation': confirmationRef },
        ...options,
      },
    );
  },

  getOperation(operationId: string): Promise<MergeReceipt> {
    return request<MergeReceipt>(`/operations/${encodeURIComponent(operationId)}`);
  },

  getOperationByKey(requestKey: string): Promise<MergeReceipt> {
    return request<MergeReceipt>(`/operations/by-key/${encodeURIComponent(requestKey)}`);
  },
};
