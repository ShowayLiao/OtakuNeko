"use client";

import type { ReactNode } from "react";

import { MediaPoster } from "@/components/media/MediaPoster";
import type { MediaType } from "@/services/v2/types";

export interface MediaResultRowProps {
  title: string;
  /** Secondary line: type/year/rating tags or provenance text. */
  meta?: ReactNode;
  /** Trailing state badge, e.g. "已收藏". */
  badge?: ReactNode;
  coverUrl?: string | null;
  mediaType?: MediaType;
  /** Primary action; clicking the card body triggers it. */
  onSelect?: () => void;
  /** Accessible name for the body action, e.g. "加入引用". */
  selectLabel: string;
  /** Right-aligned secondary actions (e.g. 详情). */
  actions?: ReactNode;
}

/**
 * Compact media row used by search result lists: cover + title + meta + actions.
 *
 * Kept presentational so the chat search, the `添加作品` panel and future
 * remote-candidate rows can share one card look.
 */
export function MediaResultRow({
  title,
  meta,
  badge,
  coverUrl,
  mediaType,
  onSelect,
  selectLabel,
  actions,
}: MediaResultRowProps) {
  const body = (
    <>
      <MediaPoster
        src={coverUrl}
        alt={title}
        mediaType={mediaType}
        className="media-poster--thumb"
      />
      <span className="media-result-row__body">
        <span className="media-result-row__title" title={title}>
          {title}
        </span>
        {meta || badge ? (
          <span className="media-result-row__meta">
            {meta}
            {badge}
          </span>
        ) : null}
      </span>
    </>
  );

  return (
    <div className="media-result-row">
      {onSelect ? (
        <button
          type="button"
          className="media-result-row__open"
          onClick={onSelect}
          aria-label={`${selectLabel}：${title}`}
        >
          {body}
        </button>
      ) : (
        <div className="media-result-row__open">{body}</div>
      )}
      {actions ? (
        <div className="media-result-row__actions">{actions}</div>
      ) : null}
    </div>
  );
}
