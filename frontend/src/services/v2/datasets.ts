import { request } from './http';
import type { IdempotencyOptions } from './http';
import type { CatalogDatasetView, CatalogJobView, CatalogSourceView } from './types';

export interface InstallDatasetInput {
  source_id?: string;
  version?: string;
  archive_url?: string;
}

export interface InstallDatasetAccepted {
  job_id: string;
  status: string;
  source_id: string;
  version: string | null;
}

export const datasetService = {
  listSources(): Promise<{ sources: CatalogSourceView[] }> {
    return request<{ sources: CatalogSourceView[] }>('/catalog/sources');
  },

  listDatasets(sourceId?: string): Promise<{ datasets: CatalogDatasetView[] }> {
    const query = sourceId ? { source_id: sourceId } : undefined;
    return request<{ datasets: CatalogDatasetView[] }>('/catalog/datasets', { query });
  },

  install(input: InstallDatasetInput = {}, options: IdempotencyOptions = {}): Promise<InstallDatasetAccepted> {
    return request<InstallDatasetAccepted>('/catalog/datasets/install', {
      method: 'POST',
      body: input,
      ...options,
    });
  },

  getJob(jobId: string): Promise<{ job: CatalogJobView }> {
    return request<{ job: CatalogJobView }>(`/catalog/jobs/${encodeURIComponent(jobId)}`);
  },

  cancelJob(jobId: string): Promise<{ job: CatalogJobView }> {
    return request<{ job: CatalogJobView }>(`/catalog/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
    });
  },
};
