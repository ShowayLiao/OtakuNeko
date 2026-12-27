"use client";

// GENUI-R3 rich content — media collection leaf (grid / carousel / list).
//
// The model owns the *content*; layout stays CSS-first and responsive:
// - grid: auto-fill columns that collapse on narrow chat columns;
// - carousel: scroll-snap row with keyboard-accessible prev/next buttons;
// - list: compact horizontal rows for dense recommendations.
// The display preference may override the requested layout (preferences.ts).

import { useCallback, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { resolveCollectionLayout, useGenuiPreferences } from "../preferences";
import type { LeafComponentProps, MediaCollectionNode, MediaItem } from "../types";
import { MediaCard, type MediaCardVariant } from "./MediaCard";
import { MediaDetailPanel } from "./MediaDetailPanel";
import { cx } from "./mediaUtils";

export interface MediaCollectionBlockProps extends LeafComponentProps<MediaCollectionNode> {
  /** Optional explicit user-click handler for list quick-collect buttons. */
  onQuickCollect?: (item: MediaItem) => void;
}

export function MediaCollectionBlock({ node, onQuickCollect }: MediaCollectionBlockProps) {
  const prefs = useGenuiPreferences();
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const [openItem, setOpenItem] = useState<MediaItem | null>(null);
  const layout = resolveCollectionLayout(node.layout, prefs);
  const items = node.items ?? [];

  const closeDetail = useCallback(() => setOpenItem(null), []);

  if (items.length === 0) return null;

  const variant: MediaCardVariant = layout === "list" ? "list" : "grid";

  const scrollByPage = (direction: 1 | -1) => {
    const scroller = scrollerRef.current;
    if (!scroller) return;
    const reducedMotion =
      !prefs.animations ||
      (typeof window !== "undefined" &&
        typeof window.matchMedia === "function" &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    scroller.scrollBy({
      left: direction * Math.max(scroller.clientWidth * 0.85, 220),
      behavior: reducedMotion ? "auto" : "smooth",
    });
  };

  return (
    <section
      className={cx("rich-media-collection", `rich-media-collection--${layout}`)}
      data-rich-type="MediaCollection"
      data-testid="rich-media-collection"
    >
      {node.title && <h3 className="rich-media-collection__title">{node.title}</h3>}

      {layout === "carousel" ? (
        <div className="rich-media-collection__carousel">
          <div
            ref={scrollerRef}
            className="rich-media-collection__scroller"
            role="group"
            aria-label={node.title ? `${node.title}（横向滚动）` : "媒体列表（横向滚动）"}
            tabIndex={0}
          >
            {items.map((item) => (
              <div className="rich-media-collection__slide" key={`${item.provider}:${item.provider_id}`}>
                <MediaCard item={item} variant="carousel" onOpen={setOpenItem} />
              </div>
            ))}
          </div>
          <button
            type="button"
            className="rich-carousel-button rich-carousel-button--prev"
            aria-label="上一张"
            onClick={() => scrollByPage(-1)}
          >
            <ChevronLeft size={16} strokeWidth={2.2} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="rich-carousel-button rich-carousel-button--next"
            aria-label="下一张"
            onClick={() => scrollByPage(1)}
          >
            <ChevronRight size={16} strokeWidth={2.2} aria-hidden="true" />
          </button>
        </div>
      ) : (
        <div className={cx("rich-media-collection__grid", layout === "list" && "rich-media-collection__grid--list")}>
          {items.map((item) => (
            <MediaCard
              key={`${item.provider}:${item.provider_id}`}
              item={item}
              variant={variant}
              onOpen={setOpenItem}
              onQuickCollect={onQuickCollect}
            />
          ))}
        </div>
      )}

      {openItem && <MediaDetailPanel item={openItem} onClose={closeDetail} />}
    </section>
  );
}
