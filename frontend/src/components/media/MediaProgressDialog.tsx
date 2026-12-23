'use client';

import { App, Button, InputNumber, Modal, Space, Spin } from 'antd';
import { useEffect, useMemo, useState } from 'react';

import {
  advanceProgress,
  loadProgress,
  primaryProgressRecord,
  progressInfoFromView,
  setEpisodicProgress,
  setReadingProgress,
  supportsEpisodicProgress,
  supportsReadingProgress,
  useMediaLibraryStore,
} from '@/services/media/mediaLibrary';
import type { MediaDisplayModel } from '@/services/media/displayModel';
import { progressService } from '@/services/v2/progress';
import type { ProgressRecord } from '@/services/v2/types';

export interface MediaProgressDialogProps {
  open: boolean;
  media: MediaDisplayModel;
  onClose: () => void;
}

/**
 * Progress editor for one work. Episodic works edit watched/total episodes (or
 * volumes/chapters); reading works edit page/chapter/percent. A missing total
 * stays missing instead of being guessed.
 */
export function MediaProgressDialog({ open, media, onClose }: MediaProgressDialogProps) {
  const { message } = App.useApp();
  const cached = useMediaLibraryStore((state) => state.progress[media.mediaId]);
  const [loading, setLoading] = useState(false);
  const [record, setRecord] = useState<ProgressRecord | null>(null);
  const [current, setCurrent] = useState<number | null>(1);
  const [total, setTotal] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  const applyRecord = (next: ProgressRecord | null) => {
    setRecord(next);
    if (!next) {
      setCurrent(1);
      setTotal(null);
      return;
    }
    if (next.kind === 'episodic') {
      setCurrent(next.payload.watched_count);
      setTotal(next.payload.total_units);
      return;
    }
    if (next.kind === 'reading') {
      setCurrent(next.payload.position);
      setTotal(next.payload.total);
      return;
    }
    setCurrent(next.payload.completed ? 1 : 0);
    setTotal(1);
  };

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    const initial = cached ? primaryProgressRecord(cached) : null;
    applyRecord(initial);
    void loadProgress(media.mediaId).then((view) => {
      if (cancelled) return;
      setLoading(false);
      if (view) applyRecord(primaryProgressRecord(view));
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refresh only when the dialog opens
  }, [open, media.mediaId]);

  const unitLabel = useMemo(() => {
    if (!record) return '集';
    if (record.kind === 'episodic') {
      if (record.unit_kind === 'volume') return '卷';
      if (record.unit_kind === 'chapter') return '话';
      return '集';
    }
    if (record.kind === 'reading') {
      if (record.payload.unit === 'page') return '页';
      if (record.payload.unit === 'chapter') return '章';
      return '%';
    }
    return '';
  }, [record]);

  const save = async () => {
    if (current === null) {
      message.error('请填写当前进度。');
      return;
    }
    if (total !== null && current > total) {
      message.error('当前进度不能超过总数。');
      return;
    }
    setSaving(true);
    const result =
      record?.kind === 'reading'
        ? await setReadingProgress(media.mediaId, {
            unit: record.payload.unit,
            position: current,
            total,
          })
        : await setEpisodicProgress(media.mediaId, { current, total });
    setSaving(false);
    if (result.ok) {
      message.success('观看进度已保存。');
      onClose();
      return;
    }
    message.error(result.error ?? '进度保存失败，请重试。');
  };

  const quickAdvance = async () => {
    setSaving(true);
    const result = await advanceProgress(media.mediaId);
    setSaving(false);
    if (result.ok) {
      message.success('已记录下一集。');
      onClose();
      return;
    }
    message.error(result.error ?? '进度更新失败，请重试。');
  };

  const clear = async () => {
    if (!record) return;
    setSaving(true);
    try {
      await progressService.deleteRecord(media.mediaId, record.progress_id, record.revision);
    } catch {
      setSaving(false);
      message.error('清除进度失败，请重试。');
      return;
    }
    const store = useMediaLibraryStore.getState();
    store.forgetProgress(media.mediaId);
    const item = store.items[media.mediaId];
    if (item) store.apply({ ...item, progress: null });
    setSaving(false);
    message.success('已清除观看进度。');
    onClose();
  };

  const summary = progressInfoFromView(cached ?? null);
  const canAdvance =
    supportsEpisodicProgress(record) && record !== null && record.kind === 'episodic';

  return (
    <Modal
      open={open}
      title="更新观看进度"
      onCancel={onClose}
      destroyOnHidden
      width={420}
      footer={
        <Space>
          {record ? (
            <Button type="text" danger disabled={saving} onClick={() => void clear()}>
              清除进度
            </Button>
          ) : null}
          <Button onClick={onClose}>取消</Button>
          {canAdvance ? (
            <Button onClick={() => void quickAdvance()} disabled={saving}>
              记录下一集
            </Button>
          ) : null}
          <Button type="primary" loading={saving} onClick={() => void save()}>
            保存
          </Button>
        </Space>
      }
    >
      {loading ? (
        <div style={{ padding: 24, textAlign: 'center' }}>
          <Spin />
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 8 }}>
          <div style={{ color: 'var(--text-secondary)', fontSize: 12 }}>
            {media.title.display}
            {summary ? ` · 当前 ${summary.current}${summary.total === null ? '' : ` / ${summary.total}`}` : ''}
          </div>
          {supportsReadingProgress(record) && record?.kind === 'reading' ? (
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span style={{ minWidth: 64 }}>当前{unitLabel}</span>
              <InputNumber min={0} value={current} onChange={(next) => setCurrent(next)} />
              <span style={{ minWidth: 40 }}>总数</span>
              <InputNumber
                min={1}
                value={total}
                placeholder="未知"
                onChange={(next) => setTotal(next ?? null)}
              />
            </label>
          ) : (
            <>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ minWidth: 64 }}>{unitLabel ? `当前进度（${unitLabel}）` : '当前进度'}</span>
                <InputNumber min={0} value={current} onChange={(next) => setCurrent(next)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ minWidth: 64 }}>{unitLabel ? `总${unitLabel}数` : '总进度'}</span>
                <InputNumber
                  min={1}
                  value={total}
                  placeholder="未知（留空）"
                  onChange={(next) => setTotal(next ?? null)}
                />
              </label>
            </>
          )}
          <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
            总数为空时只记录当前进度，不显示百分比。
          </span>
        </div>
      )}
    </Modal>
  );
}
