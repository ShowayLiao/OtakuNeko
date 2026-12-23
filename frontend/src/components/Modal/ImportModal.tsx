'use client';

import { useRef, useState } from 'react';
import { Button, Input, Modal, Spin, Tag, message } from 'antd';
import { catalogService } from '@/services/v2/catalog';
import { idempotencyKeyFor } from '@/services/v2/http';
import { libraryService } from '@/services/v2/library';
import type { MediaSummary } from '@/services/v2/types';

interface ImportModalProps {
  isOpen: boolean;
  onClose: () => void;
}

function keyFor(item: MediaSummary): string {
  return `media:${item.media_id}`;
}

export default function ImportModal({ isOpen, onClose }: ImportModalProps) {
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<MediaSummary[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const writeKeys = useRef(new Map<string, string>());

  const search = async (loadMore = false) => {
    if (!query.trim() && !loadMore) return;
    setLoading(true);
    try {
      const result = await catalogService.searchLocal({
        query: query.trim(),
        limit: 20,
        cursor: loadMore ? cursor ?? undefined : undefined,
      });
      setItems((current) => loadMore ? [...current, ...result.items] : result.items);
      setCursor(result.next_cursor);
    } catch {
      message.error('媒体搜索失败，请稍后重试。');
      if (!loadMore) setItems([]);
    } finally {
      setLoading(false);
    }
  };

  const addMedia = async (item: MediaSummary) => {
    setSavingKey(item.media_id);
    const operation = `library:add:${item.media_id}`;
    try {
      const idempotencyKey = idempotencyKeyFor(writeKeys.current, operation);
      await libraryService.addItem(
        { media_id: item.media_id, status: 'planned', tags: [] },
        { idempotencyKey },
      );
      writeKeys.current.delete(operation);
      message.success('已加入 Library。');
    } catch {
      message.error('加入结果未确认；请先查看 Library，再决定是否重试。');
    } finally {
      setSavingKey(null);
    }
  };

  return (
    <Modal
      title="从媒体目录加入 Library"
      open={isOpen}
      onCancel={onClose}
      footer={null}
      width={640}
      destroyOnHidden
    >
      <p className="mb-3 text-sm" style={{ color: 'var(--ds-text-secondary)' }}>
        当前仅支持从媒体目录搜索并加入 Library；旧版 Douban JSON 导入尚未接入新服务。
      </p>
      <div className="mb-4 flex gap-2">
        <Input
          aria-label="媒体搜索关键词"
          placeholder="搜索媒体名称"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onPressEnter={() => void search()}
        />
        <Button type="primary" loading={loading} onClick={() => void search()}>搜索</Button>
      </div>
      <div className="max-h-[55vh] space-y-3 overflow-y-auto">
        {items.map((item) => (
          <article
            key={keyFor(item)}
            className="rounded-xl border p-3"
            style={{
              borderColor: 'var(--ds-border-subtle)',
              background: 'var(--ds-surface-raised)',
            }}
          >
            <div className="font-medium">{item.title}</div>
            <div className="my-2 flex flex-wrap gap-2">
              <Tag>{item.media_type} · {item.entity_kind}</Tag>
              <Tag color="blue">media_id: {item.media_id}</Tag>
            </div>
            <Button size="small" loading={savingKey === item.media_id} onClick={() => void addMedia(item)}>
              加入 Library
            </Button>
          </article>
        ))}
        {loading && items.length === 0 ? <div className="py-8 text-center"><Spin /></div> : null}
        {!loading && items.length === 0 ? (
          <div className="py-8 text-center" style={{ color: 'var(--ds-text-secondary)' }}>
            输入关键词搜索媒体目录。
          </div>
        ) : null}
      </div>
      {cursor ? <div className="pt-4 text-center"><Button loading={loading} onClick={() => void search(true)}>加载更多</Button></div> : null}
    </Modal>
  );
}
