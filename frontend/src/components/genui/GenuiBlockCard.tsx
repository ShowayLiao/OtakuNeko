"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Maximize2, X } from "lucide-react";

import { queueComposerReference } from "@/components/chat/composerReferenceQueue";
import {
  buildUiSelectionReferences,
  genuiBlockKey,
  setGenuiControlValues,
  useGenuiSelections,
} from "./cardState";
import { renderGenuiNode, type GenuiRenderContext } from "./registry";
import type { GenuiSelectionMap, ValidatedGenuiBlock } from "./schema";

const EMPTY_SELECTIONS: GenuiSelectionMap = {};

export interface GenuiBlockCardProps {
  /** Transcript entry id (or live draft message id) that owns this block. */
  messageId: string;
  /** Committed entry revision; required before a selection can be submitted. */
  revisionId: string | null;
  blockIndex: number;
  block: ValidatedGenuiBlock;
  /** False for failed/cancelled/terminal runs: controls stay visible but read-only. */
  interactive: boolean;
}

function CardContents({
  ctx,
  block,
}: {
  ctx: GenuiRenderContext;
  block: ValidatedGenuiBlock;
}) {
  return <>{renderGenuiNode(block.root, ctx, `${ctx.blockKey}-root`)}</>;
}

/**
 * One interactive UI block inside an assistant answer.
 *
 * State lives in the module-level card store keyed by transcript message id +
 * block index, so selections survive streaming deltas and re-renders of the
 * memoized message row, and are dropped once the composer submission succeeds.
 *
 * The card never renders through the Markdown renderer, never scrolls its own
 * container (`followScroll` owns scrolling), and reports height changes through
 * normal layout so the existing scroll ResizeObserver observes them.
 */
export default function GenuiBlockCard({
  messageId,
  revisionId,
  blockIndex,
  block,
  interactive,
}: GenuiBlockCardProps) {
  const blockKey = genuiBlockKey(messageId, blockIndex);
  const selections = useGenuiSelections(blockKey) ?? EMPTY_SELECTIONS;
  const seededRef = useRef(false);
  const [zoomOpen, setZoomOpen] = useState(false);
  const zoomTriggerRef = useRef<HTMLButtonElement | null>(null);
  const zoomDialogRef = useRef<HTMLDivElement | null>(null);
  const zoomCloseRef = useRef<HTMLButtonElement | null>(null);

  // Seed spec defaults once per mounted block. Never re-seed after the user
  // clears a control, so a stale default cannot resurrect itself.
  useEffect(() => {
    if (seededRef.current || !interactive) return;
    seededRef.current = true;
    for (const [controlId, control] of block.controls) {
      if (selections[controlId] === undefined && control.defaultValue) {
        const defaults = Array.isArray(control.defaultValue)
          ? control.defaultValue
          : [control.defaultValue];
        setGenuiControlValues(blockKey, controlId, defaults);
      }
    }
  }, [block, blockKey, interactive, selections]);

  useEffect(() => {
    if (!zoomOpen) return;
    const trigger = zoomTriggerRef.current;
    const dialog = zoomDialogRef.current;
    zoomCloseRef.current?.focus();
    const focusables = (): HTMLElement[] => {
      if (!dialog) return [];
      return Array.from(
        dialog.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => element.getAttribute("aria-hidden") !== "true");
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setZoomOpen(false);
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusables();
      if (items.length === 0) {
        event.preventDefault();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (!dialog || !active || !dialog.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
        return;
      }
      if (event.shiftKey) {
        if (active === first || active === dialog) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      trigger?.focus();
    };
  }, [zoomOpen]);

  const submitHandler = interactive && revisionId
    ? (controlIds: readonly string[]) => {
        const references = buildUiSelectionReferences({
          messageId,
          revisionId,
          blockIndex,
          block,
          controlIds,
          selections,
        });
        for (const reference of references) queueComposerReference(reference);
      }
    : undefined;

  const renderCtx: GenuiRenderContext = {
    blockKey,
    interactive,
    testIds: true,
    selections,
    onSetControl: (controlId, values) => {
      if (!interactive) return;
      setGenuiControlValues(blockKey, controlId, values);
    },
    onAddToComposer: submitHandler,
  };

  const previewCtx: GenuiRenderContext = {
    ...renderCtx,
    testIds: false,
    onSetControl: (controlId, values) => {
      if (!interactive) return;
      setGenuiControlValues(blockKey, controlId, values);
    },
  };

  return (
    <div
      data-testid="genui-block"
      data-block-index={blockIndex}
      data-spec-version={block.specVersion}
      className="my-3 min-w-0 max-w-full rounded-xl border border-[var(--ant-color-border-secondary)] bg-[var(--ant-color-fill-quaternary)] p-3"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <CardContents ctx={renderCtx} block={block} />
        </div>
        <button
          ref={zoomTriggerRef}
          type="button"
          data-testid="genui-zoom-open"
          aria-label="放大交互卡片"
          aria-haspopup="dialog"
          aria-expanded={zoomOpen}
          title="放大交互卡片"
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[var(--ant-color-text-tertiary)] hover:bg-[var(--ant-color-fill-secondary)] hover:text-[var(--ant-color-text)]"
          onClick={() => setZoomOpen(true)}
        >
          <Maximize2 size={14} aria-hidden />
        </button>
      </div>

      {zoomOpen
        ? createPortal(
            <div
              className="fixed inset-0 z-[1000] flex items-center justify-center bg-black/40 p-4"
              onClick={() => setZoomOpen(false)}
            >
              <div
                ref={zoomDialogRef}
                role="dialog"
                aria-modal="true"
                aria-label="交互卡片预览"
                data-testid="genui-zoom-dialog"
                className="max-h-[85vh] w-full max-w-[760px] overflow-y-auto rounded-2xl border border-[var(--ant-color-border)] bg-[var(--ant-color-bg-container)] p-5 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
              >
                <div className="mb-3 flex items-center justify-end">
                  <button
                    ref={zoomCloseRef}
                    type="button"
                    data-testid="genui-zoom-close"
                    aria-label="关闭交互卡片预览"
                    className="inline-flex h-8 w-8 items-center justify-center rounded-md text-[var(--ant-color-text-tertiary)] hover:bg-[var(--ant-color-fill-secondary)] hover:text-[var(--ant-color-text)]"
                    onClick={() => setZoomOpen(false)}
                  >
                    <X size={16} aria-hidden />
                  </button>
                </div>
                <CardContents ctx={previewCtx} block={block} />
              </div>
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}

/** Fixed readable fallback for an invalid UI block; surrounding text stays intact. */
export function GenuiFallback({
  blockIndex,
  error,
}: {
  blockIndex: number;
  error: string;
}) {
  return (
    <div
      data-testid="genui-fallback"
      data-block-index={blockIndex}
      data-error={error}
      className="my-3 min-w-0 rounded-lg border border-dashed border-[var(--ant-color-border)] bg-[var(--ant-color-fill-quaternary)] px-3 py-2"
    >
      <p className="text-[13px] leading-5 text-[var(--ant-color-text-secondary)]">
        交互卡片内容无法显示，已保留前后正文。
      </p>
    </div>
  );
}
