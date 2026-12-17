"use client";

import type { AgentSourceCitation } from "@/services/agent/client";
import { safeExternalHost, toSafeExternalHref } from "@/lib/safeExternalLink";
import styles from "./MessageSources.module.css";

interface MessageSourcesProps {
  citations: AgentSourceCitation[];
  /**
   * Citations the server could not resolve for this answer. They are rendered
   * as an aggregate notice only: no URL/title is known, so no link is invented.
   */
  unresolvedCount?: number | null;
}

/**
 * Verified sources attached to one persisted assistant answer. Citations come
 * from the server projection, are rendered verbatim as plain text, and never
 * become images or trigger a network request of their own.
 */
export default function MessageSources({
  citations,
  unresolvedCount,
}: MessageSourcesProps) {
  const unresolved = Math.max(0, unresolvedCount ?? 0);
  if (citations.length === 0 && unresolved === 0) {
    return null;
  }

  return (
    <section
      className={styles.sources}
      data-testid="message-sources"
      aria-label="来源"
    >
      <div className={styles.label}>来源</div>
      <ol className={styles.list}>
        {citations.map((citation, index) => {
          // An unavailable source keeps only its textual identity; no anchor.
          const href = citation.available
            ? toSafeExternalHref(citation.url)
            : null;
          const host = safeExternalHost(citation.url);
          return (
            <li
              key={`${citation.source_id}-${index}`}
              className={styles.item}
              data-testid="message-source"
            >
              {href ? (
                <a
                  className={styles.title}
                  href={href}
                  title={citation.title}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {citation.title}
                </a>
              ) : (
                <span className={styles.title}>{citation.title}</span>
              )}
              {host && <span className={styles.host}>{host}</span>}
              {!citation.available ? (
                <span className={`${styles.badge} ${styles.badgeUnavailable}`}>
                  不可用
                </span>
              ) : (
                <span className={styles.badge}>
                  {citation.read ? "已读正文" : "仅搜索摘要"}
                </span>
              )}
            </li>
          );
        })}
      </ol>
      {unresolved > 0 && (
        <p
          className={styles.unresolved}
          data-testid="message-sources-unresolved"
        >
          {unresolved} 条来源无法验证（未解析），不计入上方引用。
        </p>
      )}
    </section>
  );
}
