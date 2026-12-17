'use client';

import { App, Button, Dropdown, type MenuProps } from 'antd';
import {
  BookmarkPlus,
  CalendarPlus,
  Check,
  Copy,
  ExternalLink,
  MessageSquare,
  MoreHorizontal,
  PenLine,
  Star,
  Trash2,
} from 'lucide-react';
import { useMemo, useState } from 'react';

import { MediaProgressDialog } from '@/components/media/MediaProgressDialog';
import { MediaRatingDialog } from '@/components/media/MediaRatingDialog';
import { externalLinkContextOf } from '@/components/media/externalLinkContext';
import { AddToPlanDialog } from '@/features/MediaPlan/AddToPlanDialog';
import { useMediaAssist } from '@/features/MediaAssist';
import { collectionStatusLabel, type MediaDisplayModel } from '@/services/media/displayModel';
import { useExternalLinks } from '@/services/media/externalLinks';
import {
  addToCollection,
  removeCollectionItem,
  updateCollectionStatus,
  useMediaLibraryStore,
} from '@/services/media/mediaLibrary';
import { copyText, mediaDeepLink } from '@/services/media/detailController';
import { LIBRARY_STATUSES, type LibraryItem, type LibraryStatus } from '@/services/v2/types';

type MenuEntry = NonNullable<MenuProps['items']>[number];

export interface MediaActionMenuProps {
  media: MediaDisplayModel;
  /** `overlay` is the poster quick-action style; `ghost` is used in the detail modal. */
  variant?: 'overlay' | 'ghost';
  onRemoved?: () => void;
}

const ADVANCED_PROGRESS_TYPES = new Set(['anime', 'tv', 'book', 'manga', 'game', 'music']);

/**
 * One shared action menu for the poster wall and the global detail modal.
 * Items are derived from the real capabilities of the current work: no
 * "remove" for works that are not collected, no episodic progress for movies.
 */
export function MediaActionMenu({ media, variant = 'overlay', onRemoved }: MediaActionMenuProps) {
  const { message, modal } = App.useApp();
  const { discuss } = useMediaAssist();
  const { resolved } = useExternalLinks();
  const item = useMediaLibraryStore((state) => state.items[media.mediaId]) as LibraryItem | undefined;
  const [ratingOpen, setRatingOpen] = useState(false);
  const [progressOpen, setProgressOpen] = useState(false);
  const [planOpen, setPlanOpen] = useState(false);

  const links = useMemo(() => resolved(externalLinkContextOf(media)), [media, resolved]);

  const applyStatus = async (status: LibraryStatus) => {
    if (!item) {
      const result = await addToCollection(media.mediaId, status);
      if (result.ok) {
        message.success(`已加入收藏（${collectionStatusLabel(status, media.mediaType)}）。`);
        return;
      }
      message.error(result.error ?? '加入收藏失败，请重试。');
      return;
    }
    const result = await updateCollectionStatus(item, status);
    if (result.ok) {
      message.success(`收藏状态已更新为「${collectionStatusLabel(status, media.mediaType)}」。`);
      return;
    }
    message.error(result.error ?? '收藏状态更新失败，请重试。');
  };

  const confirmRemove = () => {
    if (!item) return;
    modal.confirm({
      title: '移出收藏',
      content: `确定将《${media.title.display}》移出收藏？个人评分、进度与评价记录会一并移除。`,
      okText: '移出收藏',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        const result = await removeCollectionItem(item);
        if (result.ok) {
          message.success('已移出收藏。');
          onRemoved?.();
          return;
        }
        message.error(result.error ?? '移出收藏失败，请重试。');
      },
    });
  };

  const copyLink = async () => {
    const copied = await copyText(mediaDeepLink(media.mediaId));
    if (copied) {
      message.success('作品链接已复制。');
      return;
    }
    message.error('复制失败，请手动复制。');
  };

  const statusItems: MenuEntry[] = LIBRARY_STATUSES.map((status) => ({
    key: `status:${status}`,
    label: collectionStatusLabel(status, media.mediaType),
    icon: item?.status === status ? <Check size={14} /> : <span style={{ width: 14 }} />,
    onClick: () => void applyStatus(status),
  }));

  const externalItems: MenuEntry[] =
    links.length > 0
      ? links.map((link) => ({
          key: `link:${link.id}`,
          label:
            link.mode === 'direct' ? `在 ${link.name} 打开作品页面` : `在 ${link.name} 搜索作品`,
          icon: <ExternalLink size={14} />,
          onClick: () => window.open(link.href, '_blank', 'noopener,noreferrer'),
        }))
      : [
          {
            key: 'link:none',
            label: '前往设置配置外部平台',
            icon: <ExternalLink size={14} />,
            onClick: () => window.open('/console/settings/external-links', '_blank', 'noopener,noreferrer'),
          },
        ];

  const items: MenuEntry[] = [
    item
      ? {
          key: 'status',
          label: '修改收藏状态',
          icon: <BookmarkPlus size={14} />,
          children: statusItems,
        }
      : {
          key: 'collect',
          label: '加入收藏',
          icon: <BookmarkPlus size={14} />,
          children: statusItems,
        },
    {
      key: 'rating',
      label: item?.rating ? `修改评分（${item.rating.toFixed(1)}）` : '修改评分',
      icon: <Star size={14} />,
      disabled: !item,
      onClick: () => setRatingOpen(true),
    },
    {
      key: 'progress',
      label: '更新观看进度',
      icon: <PenLine size={14} />,
      disabled: !item || !(ADVANCED_PROGRESS_TYPES.has(media.mediaType) || item.progress !== null),
      onClick: () => setProgressOpen(true),
    },
    { type: 'divider' },
    {
      key: 'plan',
      label: '加入观看计划',
      icon: <CalendarPlus size={14} />,
      onClick: () => setPlanOpen(true),
    },
    {
      key: 'discuss',
      label: '与 AI 讨论作品',
      icon: <MessageSquare size={14} />,
      onClick: () => void discuss(media),
    },
    { type: 'divider' },
    {
      key: 'external',
      label: '外部链接',
      icon: <ExternalLink size={14} />,
      children: externalItems,
    },
    {
      key: 'copy',
      label: '复制作品链接',
      icon: <Copy size={14} />,
      onClick: () => void copyLink(),
    },
    item
      ? { type: 'divider' as const }
      : { type: 'divider' as const },
    ...(item
      ? [
          {
            key: 'remove',
            label: '移出收藏',
            icon: <Trash2 size={14} />,
            danger: true,
            onClick: confirmRemove,
          } as MenuEntry,
        ]
      : []),
  ];

  const trigger =
    variant === 'overlay' ? (
      <button
        type="button"
        className="media-quick-actions__button"
        aria-label={`更多操作：${media.title.display}`}
        title="更多操作"
      >
        <MoreHorizontal size={17} />
      </button>
    ) : (
      <Button
        type="text"
        aria-label={`更多操作：${media.title.display}`}
        icon={<MoreHorizontal size={17} />}
      />
    );

  return (
    <>
      <Dropdown
        trigger={['click']}
        placement="bottomRight"
        menu={{
          items,
          className: 'media-action-menu',
          style: { minWidth: 220, maxWidth: 280 },
        }}
        styles={{ root: { zIndex: 1100 } }}
      >
        {trigger}
      </Dropdown>
      <MediaRatingDialog open={ratingOpen} media={media} onClose={() => setRatingOpen(false)} />
      <MediaProgressDialog open={progressOpen} media={media} onClose={() => setProgressOpen(false)} />
      <AddToPlanDialog open={planOpen} media={media} onClose={() => setPlanOpen(false)} />
    </>
  );
}
