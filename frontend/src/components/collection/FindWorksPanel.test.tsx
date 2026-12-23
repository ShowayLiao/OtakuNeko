import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FindWorksPanel } from './FindWorksPanel';
import { useMediaDetailStore } from '@/services/media/detailController';
import { ApiError } from '@/services/v2/http';
import type { LibraryItem } from '@/services/v2/types';

const services = vi.hoisted(() => ({
  listSources: vi.fn(),
  searchBangumi: vi.fn(),
  getDetail: vi.fn(),
  searchTmdb: vi.fn(),
  getWorkTmdb: vi.fn(),
  searchLocal: vi.fn(),
  lookupSources: vi.fn(),
  searchSource: vi.fn(),
  collectCandidate: vi.fn(),
  addItem: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
}));

vi.mock('antd', async () => {
  const React = await import('react');
  return {
    App: { useApp: () => ({ message: { success: services.success, error: services.error } }) },
    Alert: ({ message, ...props }: { message?: React.ReactNode; [key: string]: unknown }) =>
      React.createElement('div', { ...props, role: 'alert' }, message),
    Button: ({ children, onClick, loading, disabled, ...props }: {
      children?: React.ReactNode;
      onClick?: React.MouseEventHandler<HTMLButtonElement>;
      loading?: boolean;
      disabled?: boolean;
      [key: string]: unknown;
    }) => React.createElement('button', {
      ...props,
      onClick,
      disabled,
      type: 'button',
      'aria-busy': loading,
    }, children),
    Empty: ({ description }: { description?: React.ReactNode }) => React.createElement('div', null, description),
    Input: ({ onPressEnter, ...props }: React.InputHTMLAttributes<HTMLInputElement> & {
      onPressEnter?: () => void;
    }) => React.createElement('input', {
      ...props,
      onKeyDown: (event: React.KeyboardEvent<HTMLInputElement>) => {
        if (event.key === 'Enter') onPressEnter?.();
      },
    }),
    Modal: ({ open, title, children, onCancel }: {
      open?: boolean;
      title?: React.ReactNode;
      children?: React.ReactNode;
      onCancel?: () => void;
    }) => open ? React.createElement('div', { role: 'dialog' },
      React.createElement('h2', null, title),
      React.createElement('button', { type: 'button', onClick: onCancel }, '关闭'),
      children,
    ) : null,
    Select: ({ value, options, onChange, ...props }: {
      value: string;
      options: Array<{ label: React.ReactNode; value: string }>;
      onChange?: (value: string) => void;
      'aria-label'?: string;
      className?: string;
    }) => React.createElement('select', {
      ...props,
      value,
      onChange: (event: React.ChangeEvent<HTMLSelectElement>) => onChange?.(event.target.value),
    }, options.map((option) => React.createElement('option', {
      key: option.value,
      value: option.value,
    }, option.label))),
    Spin: () => null,
    Tag: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
  };
});

vi.mock('@/services/v2/bangumi', () => ({
  bangumiService: {
    listSources: services.listSources,
    search: services.searchBangumi,
    getDetail: services.getDetail,
  },
}));
vi.mock('@/services/v2/catalog', () => ({
  catalogService: {
    searchLocal: services.searchLocal,
    lookupSources: services.lookupSources,
    searchSource: services.searchSource,
  },
}));
vi.mock('@/services/v2/library', () => ({
  libraryService: {
    collectCandidate: services.collectCandidate,
    addItem: services.addItem,
  },
}));
vi.mock('@/services/v2/tmdb', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/v2/tmdb')>();
  return {
    ...actual,
    tmdbService: {
      search: services.searchTmdb,
      getWork: services.getWorkTmdb,
    },
  };
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

const sourceStates = [
  {
    source_id: 'bangumi.public',
    provider_id: 'bangumi',
    label: '公开 API',
    registered: true,
    enabled: true,
    available: true,
    status: 'available',
    reason: null,
    capabilities: ['lookup_search'],
    dataset_version: null,
    updated_at: null,
    freshness_seconds: 0,
  },
  {
    source_id: 'bangumi.archive',
    provider_id: 'bangumi',
    label: 'Archive',
    registered: true,
    enabled: true,
    available: true,
    status: 'available',
    reason: null,
    capabilities: ['lookup_search'],
    dataset_version: '2026-11-20',
    updated_at: '2026-11-20T00:00:00Z',
    freshness_seconds: 86400,
  },
];

const candidate = {
  provider_id: 'bangumi',
  entity_type: 'subject',
  external_id: '253',
  url: 'https://bgm.tv/subject/253',
  media_type: 'anime',
  entity_kind: 'series',
  title: 'Cowboy Bebop',
  language: 'ja',
  release_year: 1998,
  score: 9.0,
  cover_url: null,
  source_id: 'bangumi.public',
};

function searchResult(title: string, sourceId: string) {
  return {
    query: 'Cowboy',
    source_id: sourceId,
    status: 'available',
    items: sourceId === 'bangumi.public' ? [{ ...candidate, title }] : [],
    partial: false,
    error_code: null,
    fetched_at: '2026-11-25T00:00:00Z',
    freshness: sourceId === 'bangumi.archive' ? 'snapshot' : 'fresh',
    dataset_version: sourceId === 'bangumi.archive' ? '2026-11-20' : null,
    source_updated_at: null,
    next_cursor: null,
  };
}

function libraryItem(): LibraryItem {
  return {
    library_item_id: 'library-local-253',
    tenant_id: 'tenant-local',
    owner_id: 'user-local',
    media_id: 'media-local-253',
    status: 'planned',
    rating: null,
    notes: null,
    source: 'local',
    revision: 0,
    pinned: false,
    tags: [],
    created_at: '2026-11-25T00:00:00Z',
    updated_at: '2026-11-25T00:00:00Z',
    media_title: 'Cowboy Bebop',
    media_type: 'anime',
    entity_kind: 'series',
    custom_title: null,
    media_title_source: null,
    cover_url: null,
    progress: null,
    community_rating: null,
    display_title: null,
    bangumi_id: null,
  };
}

function tmdbCandidate(externalId: string, title: string) {
  return {
    provider_id: 'tmdb',
    entity_type: 'work',
    external_id: externalId,
    media_type: 'movie' as const,
    title,
    original_title: title,
    overview: null,
    release_date: '1999-10-15',
    poster_url: null,
    genre_ids: [] as number[],
    rating: 8.4 as number | null,
    vote_count: 1234 as number | null,
  };
}

function tmdbPage(page: number, nextPage: number | null, items: ReturnType<typeof tmdbCandidate>[]) {
  return { source_id: 'tmdb.api', language: 'zh-CN', page, next_page: nextPage, items };
}

function tmdbDetail(externalId: string, title: string) {
  return {
    provider_id: 'tmdb',
    entity_type: 'work',
    external_id: externalId,
    media_type: 'movie' as const,
    title,
    original_title: title,
    overview: 'A man fights.',
    release_date: '1999-10-15',
    poster_url: null,
    genre_ids: [18],
    genre_names: ['剧情'],
    origin_countries: ['US'],
    show_type: null as string | null,
    runtime_minutes: 139 as number | null,
    seasons: [],
  };
}

describe('FindWorksPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useMediaDetailStore.setState({ mediaId: null, preview: null });
    services.listSources.mockResolvedValue(sourceStates);
    services.lookupSources.mockResolvedValue({
      items: [],
      fetched_at: '2026-12-03T00:00:00Z',
    });
  });

  afterEach(() => cleanup());

  it('ignores an online response that arrives after switching to Archive', async () => {
    const online = deferred<ReturnType<typeof searchResult>>();
    services.searchBangumi
      .mockReturnValueOnce(online.promise)
      .mockResolvedValueOnce(searchResult('unused', 'bangumi.archive'));

    render(<FindWorksPanel libraryItems={[]} onOpenLibraryItem={vi.fn()} />);
    const source = await screen.findByLabelText('作品数据源');
    fireEvent.change(source, { target: { value: 'bangumi.public' } });
    fireEvent.change(screen.getByLabelText('查找作品关键词'), { target: { value: 'Cowboy' } });
    fireEvent.click(screen.getByText('搜索'));
    await waitFor(() => expect(services.searchBangumi).toHaveBeenCalledTimes(1));

    fireEvent.change(source, { target: { value: 'bangumi.archive' } });
    fireEvent.click(screen.getByText('搜索'));
    await screen.findByTestId('bangumi-search-results-bangumi.archive');

    online.resolve(searchResult('Stale online result', 'bangumi.public'));
    await waitFor(() => expect(screen.queryByText('Stale online result')).toBeNull());
    expect(screen.getByTestId('bangumi-search-results-bangumi.archive')).toBeTruthy();
    expect(services.searchBangumi.mock.calls.map(([input]) => input.source_id)).toEqual([
      'bangumi.public',
      'bangumi.archive',
    ]);
  });

  it('renders 18-NoMatch in static still mode when the local catalog returns no works', async () => {
    services.searchLocal.mockResolvedValue({
      query: 'zzzzzz123456789',
      items: [],
      providers: [],
      partial: false,
      fetched_at: '2026-12-22T00:00:00Z',
      next_cursor: null,
    });

    const { container } = render(
      <FindWorksPanel libraryItems={[]} onOpenLibraryItem={vi.fn()} />,
    );
    fireEvent.change(await screen.findByLabelText('查找作品关键词'), {
      target: { value: 'zzzzzz123456789' },
    });
    fireEvent.click(screen.getByText('搜索'));

    await screen.findByText('本地目录没有匹配作品');
    const mascot = container.querySelector("[data-neko-action='18']");
    expect(mascot).not.toBeNull();
    expect(mascot?.getAttribute('data-neko-play')).toBe('still');
    // The static variant carries no animation keyframes.
    expect(mascot?.querySelector('style')).toBeNull();
  });

  it('opens an online candidate in the shared detail window, then collects it there', async () => {
    const collected = deferred<{ item: LibraryItem }>();
    services.searchBangumi.mockResolvedValue(searchResult('星际牛仔', 'bangumi.public'));
    services.getDetail.mockResolvedValue({
      source_id: 'bangumi.public',
      status: 'available',
      provider_id: 'bangumi',
      entity_type: 'subject',
      external_id: '253',
      url: candidate.url,
      media_type: 'anime',
      entity_kind: 'series',
      title: 'Cowboy Bebop',
      titles: [
        { title: 'Cowboy Bebop', language: 'ja', title_type: 'original', is_primary: true },
        { title: '星际牛仔', language: 'zh', title_type: 'translated', is_primary: false },
      ],
      fields: { summary: 'A space western.' },
      ratings: [],
      source_updated_at: null,
      fetched_at: '2026-11-25T00:00:00Z',
      freshness: 'fresh',
      dataset_version: null,
      error_code: null,
    });
    services.collectCandidate.mockReturnValue(collected.promise);
    const onOpenLibraryItem = vi.fn();
    const onCollected = vi.fn();

    render(
      <FindWorksPanel
        libraryItems={[]}
        onOpenLibraryItem={onOpenLibraryItem}
        onCollected={onCollected}
      />,
    );
    fireEvent.change(await screen.findByLabelText('作品数据源'), {
      target: { value: 'bangumi.public' },
    });
    fireEvent.change(screen.getByLabelText('查找作品关键词'), { target: { value: 'Cowboy' } });
    fireEvent.click(screen.getByText('搜索'));
    // Search rows display the Chinese title supplied by the source.
    await screen.findByText('星际牛仔');
    fireEvent.click(screen.getByText('详情'));

    // The candidate reuses the collection detail window, it does not open a
    // private raw-field dialog.
    await waitFor(() => expect(useMediaDetailStore.getState().preview).not.toBeNull());
    const preview = useMediaDetailStore.getState().preview!;
    expect(useMediaDetailStore.getState().mediaId).toBeNull();
    expect(preview.model.title.display).toBe('星际牛仔');
    expect(preview.model.metadata.summary).toBe('A space western.');
    expect(services.getDetail).toHaveBeenCalledWith({
      external_id: '253',
      source_id: 'bangumi.public',
      entity_type: 'subject',
    });

    const pending = preview.collect!();
    await waitFor(() => expect(services.collectCandidate).toHaveBeenCalledWith(
      {
        provider: 'bangumi',
        entity_type: 'subject',
        external_id: '253',
        status: 'planned',
      },
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    ));
    expect(onOpenLibraryItem).not.toHaveBeenCalled();

    const item = libraryItem();
    collected.resolve({ item });
    await expect(pending).resolves.toBe(item);
    preview.onCollected?.(item);
    expect(onOpenLibraryItem).toHaveBeenCalledWith(item);
    // The Library page must learn about the new server-side item so its list can
    // refresh even if the user closes the detail modal immediately.
    expect(onCollected).toHaveBeenCalledWith(item);
    expect(onOpenLibraryItem.mock.calls[0]?.[0].media_id).toBe('media-local-253');
  });

  it('searches TMDB with the selected media filter and appends the next page', async () => {
    services.searchTmdb
      .mockResolvedValueOnce(tmdbPage(1, 2, [tmdbCandidate('550', '搏击俱乐部')]))
      .mockResolvedValueOnce(tmdbPage(2, null, [tmdbCandidate('13', '阿甘正传')]));

    render(<FindWorksPanel libraryItems={[]} onOpenLibraryItem={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText('作品数据源'), {
      target: { value: 'tmdb' },
    });
    fireEvent.change(screen.getByLabelText('TMDB 媒体类型'), { target: { value: 'tv' } });
    fireEvent.change(screen.getByLabelText('查找作品关键词'), { target: { value: 'pulp' } });
    fireEvent.click(screen.getByText('搜索'));

    await screen.findByTestId('tmdb-search-results');
    expect(services.searchTmdb).toHaveBeenCalledWith({
      query: 'pulp',
      media_type: 'tv',
      page: 1,
    });
    expect(screen.getByText('搏击俱乐部')).toBeTruthy();
    expect(screen.getByText('TMDB 在线')).toBeTruthy();
    expect(screen.getByText('TMDB 在线 · 第 1 页')).toBeTruthy();

    fireEvent.click(screen.getByTestId('tmdb-load-more'));
    await screen.findByText('阿甘正传');
    expect(services.searchTmdb).toHaveBeenLastCalledWith({
      query: 'pulp',
      media_type: 'tv',
      page: 2,
    });
    // The first page stays visible after appending the second one.
    expect(screen.getByText('搏击俱乐部')).toBeTruthy();
    await waitFor(() => expect(screen.queryByTestId('tmdb-load-more')).toBeNull());
  });

  it('imports a TMDB candidate explicitly from the shared preview', async () => {
    services.searchTmdb.mockResolvedValue(
      tmdbPage(1, null, [tmdbCandidate('550', '搏击俱乐部')]),
    );
    services.getWorkTmdb.mockResolvedValue(tmdbDetail('550', '搏击俱乐部'));
    const item = libraryItem();
    services.collectCandidate.mockResolvedValue({ item });
    const onOpenLibraryItem = vi.fn();
    const onCollected = vi.fn();

    render(
      <FindWorksPanel
        libraryItems={[]}
        onOpenLibraryItem={onOpenLibraryItem}
        onCollected={onCollected}
      />,
    );
    fireEvent.change(await screen.findByLabelText('作品数据源'), {
      target: { value: 'tmdb' },
    });
    fireEvent.change(screen.getByLabelText('查找作品关键词'), { target: { value: 'fight' } });
    fireEvent.click(screen.getByText('搜索'));
    await screen.findByText('搏击俱乐部');
    fireEvent.click(screen.getByText('详情'));

    await waitFor(() => expect(useMediaDetailStore.getState().preview).not.toBeNull());
    const preview = useMediaDetailStore.getState().preview!;
    expect(services.getWorkTmdb).toHaveBeenCalledWith({
      media_type: 'movie',
      external_id: '550',
    });
    expect(preview.model.mediaId).toBe('tmdb:movie:550');
    expect(preview.model.metadata.runtimeMinutes).toBe(139);
    expect(preview.tmdb?.detail.title).toBe('搏击俱乐部');
    // TMDB search/preview stay read-only; the footer exposes only the
    // explicit, one-off import action.
    expect(services.collectCandidate).not.toHaveBeenCalled();
    expect(typeof preview.collect).toBe('function');

    const collected = await preview.collect!();
    expect(services.collectCandidate).toHaveBeenCalledWith(
      {
        provider: 'tmdb',
        entity_type: 'movie',
        external_id: '550',
        status: 'planned',
      },
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    );
    expect(collected).toEqual(item);
    preview.onCollected?.(item);
    expect(onCollected).toHaveBeenCalledWith(item);
    expect(onOpenLibraryItem).toHaveBeenCalledWith(item);
  });

  it('shows the TMDB rate-limit guidance instead of a generic failure', async () => {
    services.searchTmdb.mockRejectedValue(new ApiError(429, 'rate_limited', 'search'));

    render(<FindWorksPanel libraryItems={[]} onOpenLibraryItem={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText('作品数据源'), {
      target: { value: 'tmdb' },
    });
    fireEvent.change(screen.getByLabelText('查找作品关键词'), { target: { value: 'pulp' } });
    fireEvent.click(screen.getByText('搜索'));

    const alert = await screen.findByTestId('find-works-error');
    expect(alert.textContent).toContain('TMDB 请求过于频繁，请稍后重试。');
    expect(screen.queryByTestId('tmdb-search-results')).toBeNull();
  });

  it('discards a TMDB response that arrives after switching back to the local source', async () => {
    const pending = deferred<ReturnType<typeof tmdbPage>>();
    services.searchTmdb.mockReturnValueOnce(pending.promise);

    render(<FindWorksPanel libraryItems={[]} onOpenLibraryItem={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText('作品数据源'), {
      target: { value: 'tmdb' },
    });
    fireEvent.change(screen.getByLabelText('查找作品关键词'), { target: { value: 'pulp' } });
    fireEvent.click(screen.getByText('搜索'));
    await waitFor(() => expect(services.searchTmdb).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText('作品数据源'), { target: { value: 'local' } });
    pending.resolve(tmdbPage(1, null, [tmdbCandidate('1', '迟到的 TMDB 结果')]));

    await waitFor(() => expect(screen.queryByText('迟到的 TMDB 结果')).toBeNull());
    expect(screen.queryByTestId('tmdb-search-results')).toBeNull();
  });
});
