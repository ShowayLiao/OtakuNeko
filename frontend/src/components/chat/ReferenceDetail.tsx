"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronUp, MessageSquare, Quote } from "lucide-react";
import AnnotationEditor from "./AnnotationEditor";
import ReferenceThumb from "./ReferenceThumb";
import type { ReferenceView } from "./references";
import styles from "./Composer.module.css";

interface ReferenceDetailProps {
  id: string;
  reference: ReferenceView;
  mode: "edit" | "readonly";
  onAnnotationChange?: (value: string) => void;
  onViewSource?: (reference: ReferenceView) => void;
  onCollapse?: () => void;
  /** 由“引用”动作自动展开时聚焦评论框。 */
  autoFocusAnnotation?: boolean;
}

/**
 * 引用详情：一块轻量的上下文预览，不再是调试表单。
 * 只展示用户可理解的字段（标题、来源说明、被引用文字、封面），
 * 不渲染 UUID / media_id / message_id 等内部标识。
 */
export default function ReferenceDetail({
  id,
  reference,
  mode,
  onAnnotationChange,
  onViewSource,
  onCollapse,
  autoFocusAnnotation = false,
}: ReferenceDetailProps) {
  const [quoteExpanded, setQuoteExpanded] = useState(false);
  const [quoteOverflows, setQuoteOverflows] = useState(false);
  const quoteRef = useRef<HTMLQuoteElement | null>(null);

  // 收起状态下检测引用文字是否被高度截断；展开后保留“收起”入口。
  useEffect(() => {
    if (quoteExpanded) return;
    const element = quoteRef.current;
    if (!element) return;
    const measure = () =>
      setQuoteOverflows(element.scrollHeight > element.clientHeight + 1);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [quoteExpanded, reference.quoteText]);

  const annotation = reference.annotation;

  const preview = () => {
    if (!reference.available) {
      return (
        <>
          {reference.type === "media" && (
            <div className={styles.referencePreviewRow}>
              <ReferenceThumb
                type="media"
                coverUrl={reference.coverUrl}
                variant="detail"
              />
              <div className={styles.referencePreviewText}>
                <p className={styles.referenceDetailTitle}>{reference.title}</p>
              </div>
            </div>
          )}
          <p className={styles.referenceDetailUnavailable} role="status">
            {reference.unavailableReason ?? "来源不可用"}
          </p>
          {reference.type === "media" && onViewSource && (
            <div className={styles.referenceSourceRow}>
              <button
                type="button"
                className={styles.referenceViewSource}
                disabled
              >
                查看来源
              </button>
            </div>
          )}
        </>
      );
    }

    if (reference.type === "quote") {
      return (
        <>
          <div className={styles.referenceSourceRow}>
            <Quote
              size={13}
              className={styles.referenceSourceIcon}
              aria-hidden="true"
            />
            <span className={styles.referenceSourceLabel}>
              {reference.sourceLabel ?? "引用自 AI 的回复"}
            </span>
            {onViewSource && (
              <button
                type="button"
                className={styles.referenceViewSource}
                onClick={() => onViewSource(reference)}
              >
                查看来源
              </button>
            )}
          </div>
          <blockquote
            ref={quoteRef}
            data-testid="reference-quote-text"
            className={`${styles.referenceDetailQuote} ${
              quoteExpanded
                ? styles.referenceDetailQuoteExpanded
                : styles.referenceDetailQuoteClamped
            }`}
          >
            {reference.quoteText}
          </blockquote>
          {quoteOverflows && (
            <button
              type="button"
              className={styles.referenceQuoteToggle}
              onClick={() => setQuoteExpanded((expanded) => !expanded)}
            >
              {quoteExpanded ? "收起" : "展开全文"}
            </button>
          )}
        </>
      );
    }

    if (reference.type === "media") {
      return (
        <div className={styles.referencePreviewRow}>
          <ReferenceThumb
            type="media"
            coverUrl={reference.coverUrl}
            variant="detail"
          />
          <div className={styles.referencePreviewText}>
            <p className={styles.referenceDetailTitle}>{reference.title}</p>
            <div className={styles.referenceSourceRow}>
              <span className={styles.referenceSourceLabel}>作品引用</span>
              {onViewSource && (
                <button
                  type="button"
                  className={styles.referenceViewSource}
                  onClick={() => onViewSource(reference)}
                >
                  查看来源
                </button>
              )}
            </div>
          </div>
        </div>
      );
    }

    return (
      <div className={styles.referencePreviewRow}>
        <ReferenceThumb
          type={reference.type}
          coverUrl={reference.coverUrl}
          variant="detail"
        />
        <div className={styles.referencePreviewText}>
          <p className={styles.referenceDetailTitle}>{reference.title}</p>
          {reference.subtitle && (
            <p className={styles.referenceDetailLabel}>{reference.subtitle}</p>
          )}
        </div>
      </div>
    );
  };

  return (
    <section
      id={id}
      data-testid="reference-detail"
      data-reference-id={reference.id}
      data-reference-mode={mode}
      aria-label="引用详情"
      className={styles.referenceDetail}
    >
      {onCollapse && (
        <button
          type="button"
          className={styles.referenceDetailCollapse}
          aria-label="收起引用详情"
          title="收起引用详情"
          onClick={onCollapse}
        >
          <ChevronUp size={15} aria-hidden="true" />
        </button>
      )}
      {preview()}
      {mode === "edit" && onAnnotationChange ? (
        <AnnotationEditor
          value={annotation ?? ""}
          onChange={onAnnotationChange}
          onSubmit={onCollapse}
          autoFocus={autoFocusAnnotation}
        />
      ) : annotation ? (
        <div
          className={styles.referenceDetailComment}
          data-testid="reference-comment"
        >
          <MessageSquare
            size={13}
            className={styles.referenceCommentIcon}
            aria-hidden="true"
          />
          <span className={styles.referenceCommentText}>{annotation}</span>
        </div>
      ) : null}
    </section>
  );
}
