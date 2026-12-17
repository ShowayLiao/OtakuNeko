"use client";

import { ChevronDown, ChevronUp } from "lucide-react";
import { useEffect, useRef, useState } from "react";

/**
 * Long text: clamp to `lines` and only offer 展开 when it actually overflows.
 * Tying the expansion to the text itself means new content collapses
 * automatically without a state-resetting effect.
 */
export function ExpandableText({
  text,
  lines = 5,
  className = "media-detail__text",
}: {
  text: string;
  lines?: number;
  className?: string;
}) {
  const ref = useRef<HTMLParagraphElement | null>(null);
  const [expandedText, setExpandedText] = useState<string | null>(null);
  const [overflowing, setOverflowing] = useState(false);
  const expanded = expandedText === text;

  useEffect(() => {
    const node = ref.current;
    if (!node || expanded) return;
    const measure = () => {
      setOverflowing(node.scrollHeight - node.clientHeight > 1);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [text, lines, expanded]);

  return (
    <>
      <p
        ref={ref}
        className={className}
        data-clamped={!expanded && overflowing}
        style={!expanded ? { WebkitLineClamp: lines } : undefined}
      >
        {text}
      </p>
      {overflowing ? (
        <button
          type="button"
          className="media-detail__text-toggle"
          aria-expanded={expanded}
          onClick={() => setExpandedText(expanded ? null : text)}
        >
          {expanded ? "收起" : "展开"}
          {expanded ? (
            <ChevronUp size={13} aria-hidden="true" />
          ) : (
            <ChevronDown size={13} aria-hidden="true" />
          )}
        </button>
      ) : null}
    </>
  );
}
