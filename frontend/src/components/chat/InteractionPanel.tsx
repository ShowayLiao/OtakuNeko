"use client";

import type { ReactNode } from "react";
import styles from "./InteractionPanel.module.css";

export interface InteractionPanelProps {
  /** Accessible name of the whole interaction region. */
  ariaLabel: string;
  testId?: string;
  icon?: ReactNode;
  title?: string;
  headerAside?: ReactNode;
  /** Optional supplementary block, rendered only when the caller has real data. */
  context?: ReactNode;
  footerLeft?: ReactNode;
  footerRight?: ReactNode;
  busy?: boolean;
  children: ReactNode;
}

/**
 * Shared shell for the interaction cards that sit above the chat composer.
 *
 * The shell owns only the surface, radius, border, spacing and the optional
 * header / context / footer regions. Callers own the actual interaction
 * content so the ask and approval panels do not have to look identical.
 */
export const InteractionPanel = ({
  ariaLabel,
  testId,
  icon,
  title,
  headerAside,
  context,
  footerLeft,
  footerRight,
  busy = false,
  children,
}: InteractionPanelProps) => {
  const hasHeader = Boolean(title || headerAside);
  const hasFooter = Boolean(footerLeft || footerRight);

  return (
    <section
      className={styles.panel}
      aria-label={ariaLabel}
      aria-busy={busy || undefined}
      data-testid={testId}
    >
      {hasHeader && (
        <header className={styles.header}>
          {icon && (
            <span className={styles.icon} aria-hidden="true">
              {icon}
            </span>
          )}
          {title && <h2 className={styles.title}>{title}</h2>}
          {headerAside && (
            <span className={styles.headerAside}>{headerAside}</span>
          )}
        </header>
      )}
      <div className={styles.body}>{children}</div>
      {context && <div className={styles.context}>{context}</div>}
      {hasFooter && (
        <footer className={styles.footer}>
          {footerLeft && <div className={styles.footerLeft}>{footerLeft}</div>}
          {footerRight && (
            <div className={styles.footerRight}>{footerRight}</div>
          )}
        </footer>
      )}
    </section>
  );
};

export default InteractionPanel;
