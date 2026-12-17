import { request } from './http';
import type { IdempotencyOptions } from './http';
import type { EpisodicUnitKind, ProgressRecord, ProgressView } from './types';

export interface SetProgressRecord {
  kind: 'episodic' | 'completion' | 'reading';
  unit_kind: EpisodicUnitKind | '';
  payload:
    | { watched_count: number; total_units: number | null }
    | { completed: boolean }
    | { unit: 'page' | 'chapter' | 'percent'; position: number; total: number | null };
  expected_revision: number;
}

export interface SetProgressUnits {
  units: Array<{
    unit_media_id: string;
    state: 'watched' | 'read' | 'played' | 'skipped';
    position?: Record<string, unknown> | null;
  }>;
  expected_revision: number;
}

export const progressService = {
  get(mediaId: string): Promise<ProgressView> {
    return request<ProgressView>(`/progress/${encodeURIComponent(mediaId)}`);
  },

  /** Writes answer with the written record, not the whole view. */
  setRecord(
    mediaId: string,
    input: SetProgressRecord,
    options: IdempotencyOptions = {},
  ): Promise<ProgressRecord> {
    return request<ProgressRecord>(`/progress/${encodeURIComponent(mediaId)}`, {
      method: 'PUT',
      body: input,
      ...options,
    });
  },

  setUnits(
    mediaId: string,
    unitKind: EpisodicUnitKind,
    input: SetProgressUnits,
    options: IdempotencyOptions = {},
  ): Promise<ProgressRecord> {
    return request<ProgressRecord>(
      `/progress/${encodeURIComponent(mediaId)}/units/${encodeURIComponent(unitKind)}`,
      { method: 'POST', body: input, ...options },
    );
  },

  deleteRecord(
    mediaId: string,
    progressId: string,
    expectedRevision: number,
    options: IdempotencyOptions = {},
  ): Promise<void> {
    return request<void>(
      `/progress/${encodeURIComponent(mediaId)}/records/${encodeURIComponent(progressId)}`,
      { method: 'DELETE', query: { expected_revision: expectedRevision }, ...options },
    );
  },
};
