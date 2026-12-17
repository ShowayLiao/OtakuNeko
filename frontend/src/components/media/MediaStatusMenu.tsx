'use client';

import { App, Dropdown, type MenuProps } from 'antd';
import { Check, ChevronDown } from 'lucide-react';

import { collectionStatusLabel, mediaDisplayTitle, type MediaDisplayModel } from '@/services/media/displayModel';
import { addToCollection, updateCollectionStatus } from '@/services/media/mediaLibrary';
import type { LibraryItem, LibraryStatus } from '@/services/v2/types';

/** Visual order of the status menu; distinct from the stored enum order. */
const STATUS_MENU_ORDER: LibraryStatus[] = ['planned', 'in_progress', 'on_hold', 'completed', 'dropped'];

export interface MediaStatusMenuProps {
  media: MediaDisplayModel;
  /** Current library row, or `null` for a work that is not collected yet. */
  item: LibraryItem | null;
  /** Lets the page re-apply its status filter after a change. */
  onChanged?: (mediaId: string, status: LibraryStatus) => void;
  className?: string;
}

/**
 * The status line itself is the affordance (P7): clicking it opens a compact
 * menu using the same write path as the more-menu and the detail modal.
 */
export function MediaStatusMenu({ media, item, onChanged, className }: MediaStatusMenuProps) {
  const { message } = App.useApp();
  const current = item?.status ?? null;
  const title = mediaDisplayTitle(media);

  const items: MenuProps['items'] = [
    ...STATUS_MENU_ORDER.map((status) => ({
      key: status,
      label: (
        <span className="media-status-option">
          <span>{collectionStatusLabel(status, media.mediaType)}</span>
          {current === status ? <Check aria-hidden size={14} /> : null}
        </span>
      ),
    })),
  ];

  const select = async (status: LibraryStatus) => {
    if (current === status) return;
    const label = collectionStatusLabel(status, media.mediaType);
    const result = item
      ? await updateCollectionStatus(item, status)
      : await addToCollection(media.mediaId, status);
    if (result.ok) {
      message.success(`已标记为${label}。`);
      onChanged?.(media.mediaId, status);
      return;
    }
    message.error(result.error ?? '收藏状态更新失败，请重试。');
  };

  const triggerLabel =
    current === null ? '加入收藏' : collectionStatusLabel(current, media.mediaType);

  return (
    <Dropdown
      trigger={['click']}
      placement="bottomLeft"
      menu={{
        items,
        onClick: ({ key }) => {
          void select(key as LibraryStatus);
        },
      }}
      styles={{ root: { zIndex: 1100 } }}
    >
      <button
        type="button"
        className={className ? `media-status-trigger ${className}` : 'media-status-trigger'}
        aria-label={`${title}：修改收藏状态（当前${triggerLabel}）`}
        title="点击修改收藏状态"
        onClick={(event) => event.stopPropagation()}
      >
        <span>{triggerLabel}</span>
        <ChevronDown aria-hidden size={12} className="media-status-trigger__caret" />
      </button>
    </Dropdown>
  );
}
