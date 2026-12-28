import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { LibraryItem } from '@/services/v2/types';

const track = vi.fn();
const openMediaDetail = vi.fn();
const readDeepLinkedMediaId = vi.fn<() => string | null>(() => null);

const listItems = vi.fn();
const updateCollectionStatus = vi.fn();
const removeCollectionItem = vi.fn();

vi.mock('@/services/v2/library', () => ({
  libraryService: {
    listItems: (...args: unknown[]) => listItems(...args),
  },
}));

vi.mock('@/services/media/mediaLibrary', () => ({
  updateCollectionStatus: (...args: unknown[]) => updateCollectionStatus(...args),
  removeCollectionItem: (...args: unknown[]) => removeCollectionItem(...args),
  useMediaLibraryStore: Object.assign(() => undefined, {
    getState: () => ({ track }),
  }),
}));

vi.mock('@/services/media/detailController', () => ({
  openMediaDetail: (mediaId: string) => openMediaDetail(mediaId),
  readDeepLinkedMediaId: () => readDeepLinkedMediaId(),
}));

type GridItem = { mediaId: string; title: { display: string } };

vi.mock('@/components/media/MediaPosterGrid', () => ({
  MediaListView: ({ items, onOpen }: { items: GridItem[]; onOpen: (media: unknown) => void }) => (
    <div data-testid="media-list">
      {items.map((media) => (
        <button key={media.mediaId} type="button" onClick={() => onOpen(media)}>
          list:{media.title.display}
        </button>
      ))}
    </div>
  ),
  MediaPosterGrid: ({
    items,
    onOpen,
    selection,
  }: {
    items: GridItem[];
    onOpen: (media: unknown) => void;
    selection?: { selectedIds: ReadonlySet<string>; onToggle: (mediaId: string) => void };
  }) => (
    <div data-testid="media-grid">
      {items.map((media) => (
        <div key={media.mediaId}>
          <button type="button" onClick={() => onOpen(media)}>
            poster:{media.title.display}
          </button>
          {selection ? (
            <input
              type="checkbox"
              aria-label={`select:${media.mediaId}`}
              checked={selection.selectedIds.has(media.mediaId)}
              onChange={() => selection.onToggle(media.mediaId)}
            />
          ) : null}
        </div>
      ))}
    </div>
  ),
}));

vi.mock('@/components/header/CollectionHeader', () => ({
  default: ({
    onFilterChange,
    onAddWork,
    onToggleSelectionMode,
    totalCount,
  }: {
    onFilterChange: (value: string) => void;
    onAddWork?: () => void;
    onToggleSelectionMode?: () => void;
    totalCount?: number;
  }) => (
    <div>
      <span>header:{totalCount}</span>
      <button type="button" onClick={() => onFilterChange('books')}>
        书籍筛选
      </button>
      <button type="button" onClick={() => onFilterChange('anime')}>
        动画筛选
      </button>
      <button type="button" onClick={onAddWork}>
        添加作品
      </button>
      <button type="button" onClick={onToggleSelectionMode}>
        选择
      </button>
    </div>
  ),
}));

vi.mock('@/components/collection/FindWorksPanel', () => ({
  FindWorksPanel: () => <div data-testid="find-works" />,
}));

vi.mock('antd', () => ({
  App: {
    useApp: () => ({
      message: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
      modal: { confirm: vi.fn() },
    }),
  },
  Button: ({ children, ...rest }: React.ComponentProps<'button'>) => (
    <button type="button" {...rest}>
      {children}
    </button>
  ),
  Dropdown: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  Empty: ({ description, children }: { description: React.ReactNode; children?: React.ReactNode }) => (
    <div>
      <span>{description}</span>
      {children}
    </div>
  ),
  Spin: () => <span>loading</span>,
  Modal: ({ open, children }: { open?: boolean; children?: React.ReactNode }) =>
    open ? <div data-testid="modal">{children}</div> : null,
}));

function libraryItem(overrides: Partial<LibraryItem> = {}): LibraryItem {
  return {
    library_item_id: 'library-1',
    tenant_id: 'tenant-local',
    owner_id: 'user-local',
    media_id: 'media-1',
    status: 'completed',
    rating: 9,
    notes: null,
    source: 'local',
    revision: 1,
    pinned: false,
    tags: [],
    created_at: '2026-11-25T00:00:00Z',
    updated_at: '2026-11-26T00:00:00Z',
    media_title: '天气之子',
    media_type: 'movie',
    entity_kind: 'work',
    custom_title: null,
    media_title_source: null,
    cover_url: null,
    progress: null,
    community_rating: null,
    display_title: null,
    bangumi_id: null,
    ...overrides,
  };
}

async function importPage() {
  const pageModule = await import('@/app/collections/page');
  return pageModule.default;
}

describe('collections page', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    readDeepLinkedMediaId.mockReturnValue(null);
    listItems.mockResolvedValue({ items: [libraryItem()], next_cursor: null });
    updateCollectionStatus.mockResolvedValue({ ok: true });
    removeCollectionItem.mockResolvedValue({ ok: true });
  });

  it('renders the poster wall from real library data', async () => {
    const Page = await importPage();
    render(<Page />);

    expect(await screen.findByText('poster:天气之子')).toBeTruthy();
    expect(screen.getByText('header:1')).toBeTruthy();
    expect(listItems).toHaveBeenCalledWith(
      expect.objectContaining({ limit: 100, status: undefined, media_type: undefined }),
    );
    await waitFor(() => {
      expect(track).toHaveBeenCalledWith([expect.objectContaining({ media_id: 'media-1' })]);
    });
  });

  it('filters book and manga results on the client and never sends a media_type', async () => {
    listItems.mockResolvedValue({
      items: [
        libraryItem({
          library_item_id: 'library-1',
          media_id: 'media-anime',
          media_title: '冰菓',
          media_type: 'anime',
        }),
        libraryItem({
          library_item_id: 'library-2',
          media_id: 'media-book',
          media_title: '文学少女',
          media_type: 'book',
        }),
      ],
      next_cursor: null,
    });
    const Page = await importPage();
    render(<Page />);

    await screen.findByText('poster:冰菓');
    fireEvent.click(screen.getByText('书籍筛选'));

    expect(await screen.findByText('poster:文学少女')).toBeTruthy();
    expect(screen.queryByText('poster:冰菓')).toBeNull();
    await waitFor(() => {
      expect(listItems).toHaveBeenLastCalledWith(expect.objectContaining({ media_type: undefined }));
    });
  });

  it('opens the single global detail modal for a clicked poster', async () => {
    const Page = await importPage();
    render(<Page />);

    fireEvent.click(await screen.findByText('poster:天气之子'));
    expect(openMediaDetail).toHaveBeenCalledWith('media-1');
  });

  it('opens the deep-linked media passed through the media query parameter', async () => {
    readDeepLinkedMediaId.mockReturnValue('media-deep');
    const Page = await importPage();
    render(<Page />);

    await waitFor(() => expect(openMediaDetail).toHaveBeenCalledWith('media-deep'));
  });

  it('shows the welcome empty state with dual CTAs when the library is truly empty', async () => {
    listItems.mockResolvedValue({ items: [], next_cursor: null });
    const Page = await importPage();
    render(<Page />);

    expect(await screen.findByTestId('collections-empty-welcome')).toBeTruthy();
    expect(screen.getByText('收藏库还是空的')).toBeTruthy();
    expect(screen.getByRole('button', { name: '搜索作品' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '搜索作品' }));
    expect(screen.getByTestId('find-works')).toBeTruthy();
  });

  it('opens the add-work modal from the welcome CTA and switches to list view once an item is added', async () => {
    listItems.mockResolvedValueOnce({ items: [], next_cursor: null });
    const Page = await importPage();
    const { rerender } = render(<Page />);

    expect(await screen.findByTestId('collections-empty-welcome')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: '添加作品' })[1]);
    expect(screen.getByTestId('find-works')).toBeTruthy();

    listItems.mockResolvedValue({ items: [libraryItem()], next_cursor: null });
    fireEvent.click(screen.getByText('动画筛选'));
    rerender(<Page />);
    expect(await screen.findByText('poster:天气之子')).toBeTruthy();
    expect(screen.queryByTestId('collections-empty-welcome')).toBeNull();
  });

  it('shows a simpler empty-filter hint instead of the welcome illustration when filters match nothing', async () => {
    listItems.mockResolvedValueOnce({ items: [libraryItem()], next_cursor: null });
    const Page = await importPage();
    render(<Page />);

    await screen.findByText('poster:天气之子');
    listItems.mockResolvedValue({ items: [], next_cursor: null });
    fireEvent.click(screen.getByText('动画筛选'));

    expect(await screen.findByTestId('collections-empty-filter')).toBeTruthy();
    expect(screen.getByText('没有找到匹配的作品')).toBeTruthy();
    expect(screen.queryByTestId('collections-empty-welcome')).toBeNull();

    listItems.mockResolvedValue({ items: [libraryItem()], next_cursor: null });
    fireEvent.click(screen.getByRole('button', { name: '重置筛选' }));
    expect(await screen.findByText('poster:天气之子')).toBeTruthy();
  });

  it('only exposes checkboxes after entering the explicit selection mode', async () => {
    const Page = await importPage();
    render(<Page />);

    await screen.findByText('poster:天气之子');
    expect(screen.queryByLabelText('select:media-1')).toBeNull();

    fireEvent.click(screen.getByText('选择'));
    const checkbox = screen.getByLabelText('select:media-1') as HTMLInputElement;
    fireEvent.click(checkbox);
    expect(checkbox.checked).toBe(true);
    const clearButton = screen.getByText('清空选择') as HTMLButtonElement;
    expect(clearButton.disabled).toBe(false);
  });
});
