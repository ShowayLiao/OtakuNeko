"use client";

// GENUI-R3 rich content — in-chat media detail dialog.
//
// Contract §5.2: opened from a media card, stays inside the chat page, exposes
// role=dialog, closes on Escape/backdrop, returns focus to the trigger and owns
// its own scroll instead of nesting a scroll container inside the message list.
// Rendering through a portal keeps it out of the chat scroller entirely.

import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";

import type { MediaDetailSection, MediaItem } from "../types";
import { MediaDetailBody } from "./MediaDetailBody";

export interface MediaDetailPanelProps {
  item: MediaItem;
  sections?: MediaDetailSection[];
  onClose: () => void;
}

type Focusable = HTMLElement;

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function trapFocus(event: KeyboardEvent, container: HTMLElement | null): void {
  if (!container) return;
  const focusables = Array.from(
    container.querySelectorAll<Focusable>(FOCUSABLE_SELECTOR),
  ).filter((element) => element.getAttribute("aria-hidden") !== "true");
  if (focusables.length === 0) {
    event.preventDefault();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;
  if (event.shiftKey && (active === first || active === container)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus();
  }
}

export function MediaDetailPanel({ item, sections, onClose }: MediaDetailPanelProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const returnFocusRef = useRef<Focusable | null>(null);
  const onCloseRef = useRef(onClose);
  const titleId = useId();

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const active = document.activeElement;
    returnFocusRef.current =
      active instanceof HTMLElement && typeof active.focus === "function"
        ? (active as Focusable)
        : null;

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key === "Tab") trapFocus(event, panelRef.current);
    };
    document.addEventListener("keydown", handleKeyDown, true);

    return () => {
      document.removeEventListener("keydown", handleKeyDown, true);
      document.body.style.overflow = previousOverflow;
      returnFocusRef.current?.focus();
    };
  }, []);

  if (typeof document === "undefined") return null;

  return createPortal(
    <div
      className="rich-detail-overlay"
      data-testid="rich-detail-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        className="rich-detail-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`rich-detail-title-${titleId}`}
        data-testid="rich-detail-panel"
      >
        <button
          ref={closeButtonRef}
          type="button"
          className="rich-detail-panel__close"
          aria-label="关闭详情"
          data-testid="rich-detail-close"
          onClick={onClose}
        >
          ×
        </button>
        <MediaDetailBody
          item={item}
          sections={sections}
          headingId={`rich-detail-title-${titleId}`}
        />
      </div>
    </div>,
    document.body,
  );
}
