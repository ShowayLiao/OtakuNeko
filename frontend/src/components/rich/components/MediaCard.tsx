"use client";

// GENUI-R3 rich content — one media card inside a MediaCollection.
//
// Poster-first card used by grid / carousel / list layouts. All fields are
// optional except title/provider/source; missing values are simply skipped so a
// half-filled tool result still reads as a truthful card instead of fake data.
// The whole card body is a single button so keyboard users get Enter/Space for
// free and the in-chat detail dialog (`aria-haspopup="dialog"`).

import { useCallback, useState } from "react";
import { BookmarkPlus, Star } from "lucide-react";

import type { MediaItem } from "../types";
import { cx, mediaMeta, ratingText, sourceLabel } from "./mediaUtils";
import { SafeImage } from "./SafeImage";

export type MediaCardVariant = "grid" | "carousel" | "list";

export interface MediaCardProps {
  item: MediaItem;
  variant?: MediaCardVariant;
  onOpen: (item: MediaItem) => void;
  /** Optional explicit user-click handler for quick-collect (never called automatically). */
  onQuickCollect?: (item: MediaItem) => void;
}

/** True only when an item carries a non-empty, authorized provider identity. */
export function hasAuthorizedMediaId(item: Pick<MediaItem, "provider" | "provider_id">): boolean {
  return (
    typeof item.provider === "string" &&
    item.provider.trim().length > 0 &&
    typeof item.provider_id === "string" &&
    item.provider_id.trim().length > 0
  );
}

export function MediaCard({ item, variant = "grid", onOpen, onQuickCollect }: MediaCardProps) {
  const meta = mediaMeta(item);
  const rating = item.rating;
  const genres = item.genres?.slice(0, 3) ?? [];
  const [posterFallback, setPosterFallback] = useState(false);
  const hasId = hasAuthorizedMediaId(item);

  const handlePosterFallback = useCallback((fallback: boolean) => {
    setPosterFallback((current) => (current === fallback ? current : fallback));
  }, []);

  // #59 item 06: compact scannable row layout for multi-work lists.
  if (variant === "list") {
    const handleCollectClick = () => {
      if (!hasId) return;
      if (onQuickCollect) {
        onQuickCollect(item);
        return;
      }
      // Without an injected write handler, open the safe confirmation dialog.
      onOpen(item);
    };

    return (
      <article
        className="rich-media-row"
        data-testid="rich-media-card"
        data-variant="list"
        data-provider={item.provider}
        data-media-type={item.media_type}
        data-has-id={hasId ? "1" : "0"}
      >
        <div className="rich-media-row__main">
          <div className="rich-media-row__headline">
            {hasId ? (
              <button
                type="button"
                className="rich-media-row__title-btn"
                aria-haspopup="dialog"
                aria-label={`查看《${item.title}》详情`}
                onClick={() => onOpen(item)}
              >
                <span className="rich-media-row__title" data-testid="rich-media-title">
                  {item.title}
                </span>
              </button>
            ) : (
              <span
                className="rich-media-row__title rich-media-row__title--readonly"
                data-testid="rich-media-title"
              >
                {item.title}
              </span>
            )}

            {meta.length > 0 && (
              <span className="rich-media-row__meta" data-testid="rich-media-meta">
                {meta.join(" · ")}
              </span>
            )}
          </div>

          {genres.length > 0 && (
            <ul className="rich-media-row__tags" aria-label="类型">
              {genres.map((genre) => (
                <li className="rich-media-row__tag" key={genre}>
                  {genre}
                </li>
              ))}
            </ul>
          )}

          {item.recommendation && (
            <p className="rich-media-row__note">{item.recommendation}</p>
          )}
        </div>

        <div className="rich-media-row__aside">
          {rating && (
            <span
              className="rich-media-row__rating"
              data-testid="rich-media-rating"
              aria-label={`评分 ${ratingText(rating.value)} / ${rating.scale}，来源 ${rating.source}`}
            >
              <Star
                size={13}
                className="rich-media-row__star"
                aria-hidden="true"
                fill="currentColor"
              />
              <strong className="rich-media-row__score">{ratingText(rating.value)}</strong>
            </span>
          )}

          {hasId && (
            <button
              type="button"
              className="rich-media-row__collect"
              data-testid="rich-media-quick-collect"
              aria-label={`快捷收藏《${item.title}》`}
              onClick={handleCollectClick}
            >
              <BookmarkPlus size={14} aria-hidden="true" />
              <span className="rich-media-row__collect-label">收藏</span>
            </button>
          )}
        </div>
      </article>
    );
  }

  return (
    <article
      className={cx("rich-media-card", `rich-media-card--${variant}`)}
      data-testid="rich-media-card"
      data-provider={item.provider}
      data-media-type={item.media_type}
      data-fallback={posterFallback ? "1" : undefined}
    >
      <button
        type="button"
        className="rich-media-card__trigger"
        aria-haspopup="dialog"
        aria-label={`查看《${item.title}》详情`}
        onClick={() => onOpen(item)}
      >
        <span className="rich-media-card__poster">
          <SafeImage
            src={item.poster_url}
            alt={`${item.title} 海报`}
            aspect="poster"
            testId="rich-media-poster"
            onFallbackChange={handlePosterFallback}
          />
          {rating && (
            <span
              className="rich-rating rich-rating--badge"
              data-testid="rich-media-rating"
              aria-label={`评分 ${ratingText(rating.value)} / ${rating.scale}，来源 ${rating.source}`}
            >
              <strong className="rich-rating__value">{ratingText(rating.value)}</strong>
              <span className="rich-rating__scale" aria-hidden="true">
                /{rating.scale}
              </span>
            </span>
          )}
        </span>

        <span className="rich-media-card__body">
          <span className="rich-media-card__heading">
            <span className="rich-media-card__title" data-testid="rich-media-title">
              {item.title}
            </span>
            {typeof item.year === "number" && (
              <span className="rich-media-card__year">{item.year}</span>
            )}
          </span>

          {item.original_title && item.original_title !== item.title && (
            <span className="rich-media-card__original">{item.original_title}</span>
          )}

          {meta.length > 0 && <span className="rich-media-card__meta">{meta.join(" · ")}</span>}

          {genres.length > 0 && (
            <span className="rich-chips rich-chips--compact" aria-label="类型">
              {genres.map((genre) => (
                <span className="rich-chip" key={genre}>
                  {genre}
                </span>
              ))}
            </span>
          )}

          {item.overview && (
            <span className="rich-media-card__overview">{item.overview}</span>
          )}

          {!item.overview && item.recommendation && (
            <span className="rich-media-card__recommendation">{item.recommendation}</span>
          )}

          <span className="rich-media-card__footer">
            <span className="rich-media-card__source">{sourceLabel(item.source_name)}</span>
            {rating && <span className="rich-media-card__rating-source">{rating.source}</span>}
          </span>
        </span>
      </button>
    </article>
  );
}
