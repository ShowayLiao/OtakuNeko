import { beforeEach, describe, expect, it, vi } from 'vitest';

const progressMocks = vi.hoisted(() => ({
  get: vi.fn(),
  setRecord: vi.fn(),
  setUnits: vi.fn(),
  deleteRecord: vi.fn(),
}));

vi.mock('@/services/v2/progress', () => ({ progressService: progressMocks }));

import type {
  EpisodicProgressRecord,
  ProgressRecord,
  ProgressView,
  ReadingProgressRecord,
} from '@/services/v2/types';

import {
  advanceProgress,
  primaryProgressRecord,
  setEpisodicProgress,
  setReadingProgress,
  useMediaLibraryStore,
} from './mediaLibrary';

const MEDIA_ID = 'media-1';
const UPDATED_AT = '2026-11-30T00:00:00Z';

function episodicRecord(watched: number, revision = 1): EpisodicProgressRecord {
  return {
    progress_id: 'progress-episode',
    tenant_id: 'tenant-1',
    owner_id: 'owner-1',
    media_id: MEDIA_ID,
    kind: 'episodic',
    unit_kind: 'episode',
    payload: { watched_count: watched, total_units: 24 },
    revision,
    last_source: 'local',
    updated_at: UPDATED_AT,
  };
}

function readingRecord(position: number, revision = 1): ReadingProgressRecord {
  return {
    progress_id: 'progress-reading',
    tenant_id: 'tenant-1',
    owner_id: 'owner-1',
    media_id: MEDIA_ID,
    kind: 'reading',
    unit_kind: '',
    payload: { unit: 'chapter', position, total: 12 },
    revision,
    last_source: 'local',
    updated_at: UPDATED_AT,
  };
}

function viewOf(...records: ProgressRecord[]): ProgressView {
  return {
    media_id: MEDIA_ID,
    records,
    unit_states: [],
    episodic_episode_watched: null,
    episodic_volume_watched: null,
  };
}

function cachedView(): ProgressView {
  return useMediaLibraryStore.getState().progress[MEDIA_ID];
}

beforeEach(() => {
  progressMocks.get.mockReset();
  progressMocks.setRecord.mockReset();
  progressMocks.setUnits.mockReset();
  progressMocks.deleteRecord.mockReset();
  useMediaLibraryStore.setState({ items: {}, progress: {} });
});

describe('progress writes answer with one record, not a view', () => {
  it('folds a +1 record into the cached view instead of replacing it', async () => {
    progressMocks.get.mockResolvedValue(viewOf(episodicRecord(12)));
    progressMocks.setRecord.mockResolvedValue(episodicRecord(13, 2));

    const result = await advanceProgress(MEDIA_ID);

    expect(result.ok).toBe(true);
    expect(cachedView().records).toHaveLength(1);
    expect(primaryProgressRecord(cachedView())).toMatchObject({
      kind: 'episodic',
      revision: 2,
    });
    expect(result.view?.records).toHaveLength(1);
  });

  it('keeps a reading write inside a view', async () => {
    useMediaLibraryStore.setState({ progress: { [MEDIA_ID]: viewOf(readingRecord(4)) } });
    progressMocks.setRecord.mockResolvedValue(readingRecord(5, 2));

    const result = await setReadingProgress(MEDIA_ID, {
      unit: 'chapter',
      position: 5,
      total: 12,
    });

    expect(result.ok).toBe(true);
    expect(cachedView().records).toHaveLength(1);
    const primary = primaryProgressRecord(cachedView());
    expect(primary?.kind).toBe('reading');
    if (primary?.kind === 'reading') expect(primary.payload.position).toBe(5);
  });

  it('applies an absolute episodic edit without breaking the view shape', async () => {
    progressMocks.get.mockResolvedValue(viewOf(episodicRecord(12)));
    progressMocks.setRecord.mockResolvedValue(episodicRecord(14, 2));

    const result = await setEpisodicProgress(MEDIA_ID, { current: 14, total: 24 });

    expect(result.ok).toBe(true);
    const primary = primaryProgressRecord(cachedView());
    if (primary?.kind === 'episodic') expect(primary.payload.watched_count).toBe(14);
  });
});
