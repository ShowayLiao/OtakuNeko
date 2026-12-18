'use client';

import { App, Button, Modal, Rate, Space } from 'antd';
import { useState } from 'react';

import { updateCollectionRating, useMediaLibraryStore } from '@/services/media/mediaLibrary';
import type { MediaDisplayModel } from '@/services/media/displayModel';
import type { LibraryItem } from '@/services/v2/types';

export interface MediaRatingDialogProps {
  open: boolean;
  media: MediaDisplayModel;
  onClose: () => void;
}

interface RatingEditorProps {
  media: MediaDisplayModel;
  item: LibraryItem | undefined;
  onDone: () => void;
}

/**
 * Editor body. The modal unmounts its children while closed, so the draft
 * starts from the persisted rating on every open without an effect.
 */
function RatingEditor({ media, item, onDone }: RatingEditorProps) {
  const { message } = App.useApp();
  const storedRating = item?.rating ?? media.collection?.rating ?? null;
  const [value, setValue] = useState<number>(storedRating ?? 0);
  const [saving, setSaving] = useState(false);

  const commit = async (next: number | null) => {
    if (!item) {
      message.error('只能在已收藏的作品上评分。');
      return;
    }
    setSaving(true);
    const result = await updateCollectionRating(item, next);
    setSaving(false);
    if (result.ok) {
      message.success(next === null ? '已清除评分。' : `评分已更新为 ${next.toFixed(1)}。`);
      onDone();
      return;
    }
    message.error(result.error ?? '评分保存失败，请重试。');
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 8 }}>
      <div style={{ fontSize: 28, fontWeight: 600, lineHeight: 1.2 }}>
        {value > 0 ? value.toFixed(1) : '未评分'}
      </div>
      <Rate count={10} value={value} onChange={setValue} style={{ fontSize: 22 }} />
      <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
        点击星星修改评分，保存后同步到收藏卡片与作品详情。
      </span>
      <Space style={{ marginTop: 8 }}>
        <Button onClick={() => void commit(null)} disabled={saving || storedRating === null}>
          清除评分
        </Button>
        <Button type="primary" loading={saving} onClick={() => void commit(value || null)}>
          保存
        </Button>
      </Space>
    </div>
  );
}

/** Personal rating editor. Backend rating is an integer 0-10; the UI shows ten stars. */
export function MediaRatingDialog({ open, media, onClose }: MediaRatingDialogProps) {
  const item = useMediaLibraryStore((state) => state.items[media.mediaId]);

  return (
    <Modal open={open} title="修改评分" onCancel={onClose} destroyOnHidden width={400} footer={null}>
      <RatingEditor media={media} item={item} onDone={onClose} />
    </Modal>
  );
}
