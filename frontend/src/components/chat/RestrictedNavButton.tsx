"use client";

import {
  Bookmark,
  Calendar,
  CalendarPlus,
  Plus,
  Search,
  Settings,
  type LucideIcon,
} from "lucide-react";
import { useMemo } from "react";

import {
  parseRestrictedNavIntent,
  type ResolvedRestrictedNavTarget,
  type RestrictedNavReturnContext,
  type RestrictedNavTargetName,
} from "@/lib/navigation/restrictedTargets";

import styles from "./RestrictedNavButton.module.css";

const TARGET_ICONS: Readonly<Record<RestrictedNavTargetName, LucideIcon>> = {
  settings: Settings,
  collection: Bookmark,
  timeline: Calendar,
  searchWorks: Search,
  addWork: Plus,
  addSchedule: CalendarPlus,
};

export interface RestrictedNavButtonProps {
  /** Untrusted navigation payload; always re-validated against the allowlist. */
  intent: unknown;
  /**
   * True only after the owning assistant message has been committed/settled.
   * Defaults to `false` (fail-closed) so partial or unverified output stays inert.
   */
  committed?: boolean;
  /** True while the owning message is still streaming; forces non-interactive state. */
  streaming?: boolean;
  /** True for historical/untrusted replays; prevents navigation triggers. */
  readOnly?: boolean;
  /** Optional return-location value object to restore session/scroll on return. */
  returnContext?: RestrictedNavReturnContext;
  /** Called only on explicit user click when committed, settled, and valid. */
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
  className?: string;
  testId?: string;
}

/**
 * Restricted navigation trigger for chat responses (`#59` item 09 foundation).
 *
 * Renders a native `<button>` (never an arbitrary `<a>` href) with client-owned
 * icon and label. Clicking only emits the validated navigation/modal intent to
 * the trusted caller — it never writes drafts, sends messages, saves settings,
 * or touches browser storage.
 */
export function RestrictedNavButton({
  intent,
  committed = false,
  streaming = false,
  readOnly = false,
  returnContext,
  onNavigate,
  className,
  testId,
}: RestrictedNavButtonProps) {
  const parsed = useMemo(() => parseRestrictedNavIntent(intent), [intent]);

  if (!parsed.ok) {
    return (
      <span
        className={styles.unavailable}
        role="note"
        data-testid={testId ?? "restricted-nav-unavailable"}
        data-nav-error={parsed.code}
      >
        （该导航目标不可用）
      </span>
    );
  }

  const resolved = parsed.value;
  const Icon = TARGET_ICONS[resolved.target];
  const disabledReason = readOnly
    ? "read_only"
    : streaming
      ? "streaming"
      : !committed
        ? "uncommitted"
        : !onNavigate
          ? "no_handler"
          : undefined;
  const disabled = disabledReason !== undefined;

  const handleClick = () => {
    if (disabled || !onNavigate) return;
    onNavigate(resolved, returnContext);
  };

  return (
    <button
      type="button"
      className={className ? `${styles.button} ${className}` : styles.button}
      data-testid={testId ?? "restricted-nav-button"}
      data-nav-target={resolved.target}
      data-nav-kind={resolved.kind}
      data-nav-disabled-reason={disabledReason}
      disabled={disabled}
      onClick={handleClick}
    >
      <span className={styles.icon} aria-hidden="true">
        <Icon size={14} strokeWidth={2} />
      </span>
      <span className={styles.label}>{resolved.label}</span>
    </button>
  );
}

export default RestrictedNavButton;
