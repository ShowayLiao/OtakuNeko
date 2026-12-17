"use client";

import { App, Dropdown, type MenuProps } from "antd";
import { Check, ChevronDown } from "lucide-react";

import {
  collectionStatusLabel,
  type MediaDisplayModel,
} from "@/services/media/displayModel";
import {
  addToCollection,
  updateCollectionStatus,
  useMediaLibraryStore,
} from "@/services/media/mediaLibrary";
import { LIBRARY_STATUSES, type LibraryStatus } from "@/services/v2/types";

/**
 * Status pill used in the detail modal. Changing the status goes through the
 * same shared write layer as the poster action menu.
 */
export function MediaStatusControl({ media }: { media: MediaDisplayModel }) {
  const { message } = App.useApp();
  const item = useMediaLibraryStore((state) => state.items[media.mediaId]);
  const current = item?.status ?? null;

  const apply = async (status: LibraryStatus) => {
    const result = item
      ? await updateCollectionStatus(item, status)
      : await addToCollection(media.mediaId, status);
    if (result.ok) {
      message.success(
        item
          ? `收藏状态已更新为「${collectionStatusLabel(status, media.mediaType)}」。`
          : `已加入收藏（${collectionStatusLabel(status, media.mediaType)}）。`,
      );
      return;
    }
    message.error(result.error ?? "收藏状态更新失败，请重试。");
  };

  const items: MenuProps["items"] = LIBRARY_STATUSES.map((status) => ({
    key: status,
    label: collectionStatusLabel(status, media.mediaType),
    icon:
      current === status ? <Check size={14} /> : <span style={{ width: 14 }} />,
    onClick: () => void apply(status),
  }));

  return (
    <Dropdown trigger={["click"]} menu={{ items }}>
      <button
        type="button"
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
          height: 30,
          padding: "0 10px",
          borderRadius: 999,
          border: "1px solid var(--ds-border-subtle)",
          background: "var(--ds-surface-main)",
          color: current ? "var(--ds-accent)" : "var(--ds-text-secondary)",
          fontSize: 13,
          cursor: "pointer",
        }}
        aria-label="修改收藏状态"
      >
        {current ? collectionStatusLabel(current, media.mediaType) : "加入收藏"}
        <ChevronDown size={14} aria-hidden />
      </button>
    </Dropdown>
  );
}
