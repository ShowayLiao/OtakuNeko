import { afterEach, describe, expect, it, vi } from 'vitest';
import { catalogService } from './catalog';
import { libraryService } from './library';
import { progressService } from './progress';
import { planService } from './plans';
import { settingsService } from './settings';
import { accountSyncService } from './accountSync';
import { mergeService } from './merge';
import { idempotencyKeyFor } from './http';

function mockResponse(value: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(value),
    json: async () => value,
  } as Response;
}

afterEach(() => vi.restoreAllMocks());

describe('v2 business clients', () => {
  it('reuses a key for an unresolved logical write', () => {
    const keys = new Map<string, string>();
    const first = idempotencyKeyFor(keys, 'calendar:create:event-1');
    expect(idempotencyKeyFor(keys, 'calendar:create:event-1')).toBe(first);
    expect(idempotencyKeyFor(keys, 'calendar:create:event-2')).not.toBe(first);
    keys.delete('calendar:create:event-1');
    expect(idempotencyKeyFor(keys, 'calendar:create:event-1')).not.toBe(first);
  });

  it('searches only the local media catalog', async () => {
    const media = {
      media_id: 'internal/42',
      media_type: 'anime',
      entity_kind: 'series',
      title: 'Example',
      original_language: 'ja',
      release_year: 2024,
      is_private: false,
      title_source: 'bangumi.public',
    };
    const result = {
      query: 'Example',
      items: [media],
      providers: [],
      partial: false,
      fetched_at: '2026-11-17T00:00:00+00:00',
      next_cursor: null,
    };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(result));
    vi.stubGlobal('fetch', fetchMock);

    await expect(catalogService.searchLocal({ query: 'Example', limit: 10 })).resolves.toEqual(result);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v2/catalog/local-search?query=Example&limit=10');
    expect(result.items[0]).toHaveProperty('media_id', 'internal/42');
  });

  it('uses the internal media_id when loading media details', async () => {
    const details = { media: { media_id: 'internal/1' }, external_refs: [] };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(details));
    vi.stubGlobal('fetch', fetchMock);

    await expect(catalogService.getMedia('internal/1')).resolves.toEqual(details);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v2/catalog/media/internal%2F1');
  });

  it('writes Library items by media_id and carries an idempotency key', async () => {
    const item = { library_item_id: 'library-1', media_id: 'media-1', status: 'planned' };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(item, 201));
    vi.stubGlobal('fetch', fetchMock);

    await libraryService.addItem({ media_id: 'media-1', status: 'planned', tags: [] });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/library/items');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ media_id: 'media-1', status: 'planned', tags: [] });
    expect(init.headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
  });

  it('preserves the selected progress kind and unit in the v2 request', async () => {
    const progress = { media_id: 'media-1', records: [], unit_states: [] };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(progress));
    vi.stubGlobal('fetch', fetchMock);
    const payload = {
      kind: 'reading' as const,
      unit_kind: '' as const,
      payload: { unit: 'page' as const, position: 42, total: 300 },
      expected_revision: 3,
    };

    await expect(progressService.setRecord('media-1', payload)).resolves.toEqual(progress);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/progress/media-1');
    expect(init.method).toBe('PUT');
    expect(JSON.parse(String(init.body))).toEqual(payload);
    expect(init.headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
  });

  it('writes settings through the nested settings DTO contract', async () => {
    const settings = { settings: { language: 'zh-CN' }, revisions: {} };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(settings));
    vi.stubGlobal('fetch', fetchMock);

    await settingsService.update({ language: 'zh-CN' });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/settings');
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(String(init.body))).toEqual({ settings: { language: 'zh-CN' } });
    expect(init.headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
  });

  it('sends expected plan revision in the query and reuses an explicit retry key', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse({}));
    vi.stubGlobal('fetch', fetchMock);
    const options = { idempotencyKey: 'delete-plan-invocation-1' };

    await planService.remove('plan-1', 7, options);
    await planService.remove('plan-1', 7, options);

    for (const [url, init] of fetchMock.mock.calls as Array<[string, RequestInit]>) {
      expect(url).toBe('/api/v2/plans/plan-1?expected_revision=7');
      expect(init.method).toBe('DELETE');
      expect(init.body).toBeUndefined();
      expect(init.headers).toMatchObject({ 'Idempotency-Key': 'delete-plan-invocation-1' });
    }
  });

  it('keeps Bangumi credentials transient and sends them only in the credential header', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse({ binding_id: 'binding-1' }, 201));
    vi.stubGlobal('fetch', fetchMock);

    await accountSyncService.createBinding('bangumi', 'temporary-token', {
      idempotencyKey: 'binding-invocation-1',
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/account-bindings');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ provider: 'bangumi' });
    expect(init.headers).toMatchObject({
      'x-provider-credential': 'temporary-token',
      'Idempotency-Key': 'binding-invocation-1',
    });
    expect(JSON.stringify(init.body)).not.toContain('temporary-token');
  });

  it('commits merge choices with the confirmation header and stable operation key', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse({ operation_id: 'op-1' }));
    vi.stubGlobal('fetch', fetchMock);

    await mergeService.commit('preview-1', ['selection-1'], 'confirmation-secret', {
      idempotencyKey: 'operation-key-1',
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/merge-previews/preview-1/commit');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ selection_ids: ['selection-1'] });
    expect(init.headers).toMatchObject({
      'x-merge-confirmation': 'confirmation-secret',
      'Idempotency-Key': 'operation-key-1',
    });
  });

  it('reuses the caller-provided key when retrying preview creation', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse({ preview_id: 'preview-1' }, 201));
    vi.stubGlobal('fetch', fetchMock);
    const options = { idempotencyKey: 'preview-invocation-1' };

    await mergeService.createPreview('snapshot-1', options);
    await mergeService.createPreview('snapshot-1', options);

    for (const [url, init] of fetchMock.mock.calls as Array<[string, RequestInit]>) {
      const parsedUrl = new URL(url, 'http://localhost');
      expect(parsedUrl.pathname).toBe('/api/v2/merge-previews');
      expect(parsedUrl.searchParams.get('limit')).toBe('100');
      expect(init.method).toBe('POST');
      expect(JSON.parse(String(init.body))).toEqual({ snapshot_id: 'snapshot-1' });
      expect(init.headers).toMatchObject({ 'Idempotency-Key': 'preview-invocation-1' });
    }
  });
});
