"use client";

import { useMemo, type ComponentProps } from "react";
import Markdown from "@lobehub/ui/es/Markdown/index";

import { markdownComponents } from "@/components/chat/markdownComponents";
import { sanitizeAssistantProse } from "@/components/chat/protocolLine";
import { useGenuiPreferences } from "@/components/rich/preferences";
import GenuiBlockCard, { GenuiFallback } from "./GenuiBlockCard";
import { parseAnswerParts } from "./parse";
import type { GenuiAnswerPart } from "./schema";
import { summarizeGenuiBlock } from "./summarize";

/** Markdown presentation shared with the pre-existing chat answer renderer. */
const MARKDOWN_PROPS = {
  variant: "chat",
  enableStream: false,
  fontSize: 15.5,
  lineHeight: 1.7,
  marginMultiple: 1.55,
  headerMultiple: 0.3,
  borderRadius: 10,
  className: "chat-markdown min-w-0 max-w-full break-words",
} satisfies Partial<ComponentProps<typeof Markdown>>;

export interface GenuiAnswerPartsProps {
  /** Transcript entry id (or live draft message id) that owns these blocks. */
  messageId: string;
  /** Committed entry revision id; null until the answer is settled. */
  revisionId: string | null;
  content: string;
  /** Parse interactive blocks only for answers flagged as UI-capable. */
  enabled: boolean;
  /** While streaming, an unterminated trailing block line becomes a placeholder. */
  streaming: boolean;
  /** False after cancellation/failure/timeout: existing blocks stay read-only. */
  interactive: boolean;
  /** False when the current model/deployment no longer negotiates GenUI. */
  available?: boolean;
}

function renderPart(
  part: GenuiAnswerPart & { kind: "text" },
  streaming: boolean,
) {
  const sanitized = sanitizeAssistantProse(part.text, streaming);
  if (!sanitized.trim()) return null;
  return (
    <Markdown
      key={part.key}
      {...MARKDOWN_PROPS}
      components={markdownComponents}
    >
      {sanitized}
    </Markdown>
  );
}

/**
 * Renders one assistant answer as an ordered sequence of Markdown paragraphs and
 * interactive UI cards. Falls back to a single Markdown block when the answer has
 * no UI blocks, so the existing rendering path is preserved byte-for-byte.
 */
export default function GenuiAnswerParts(props: GenuiAnswerPartsProps) {
  const {
    messageId,
    revisionId,
    content,
    enabled,
    streaming,
    interactive,
    available = true,
  } = props;
  const preferences = useGenuiPreferences();
  const parts = useMemo(
    () => parseAnswerParts(content, enabled, streaming),
    [content, enabled, streaming],
  );
  // Local master switch / plain-text mode and server unavailability degrade
  // v1 cards to a deterministic readable summary (no JSON, no interactivity).
  const plainText =
    !available || !preferences.enabled || preferences.displayMode === "text";

  return (
    <>
      {parts.map((part) => {
        switch (part.kind) {
          case "text":
            return renderPart(part, streaming);
          case "block":
            return plainText ? (
              <p
                key={part.key}
                className="my-3 min-w-0 whitespace-pre-wrap break-words text-sm leading-6 text-[var(--ant-color-text-secondary)]"
                data-testid="genui-text-projection"
              >
                {summarizeGenuiBlock(part.block)}
              </p>
            ) : (
              <GenuiBlockCard
                key={part.key}
                messageId={messageId}
                revisionId={revisionId}
                blockIndex={part.blockIndex}
                block={part.block}
                interactive={interactive}
              />
            );
          case "fallback":
            return (
              <GenuiFallback
                key={part.key}
                blockIndex={part.blockIndex}
                error={part.error}
              />
            );
          case "pending":
            return (
              <div
                key={part.key}
                data-testid="genui-pending"
                className="my-3 flex min-w-0 items-center gap-2 rounded-xl border border-dashed border-[var(--ant-color-border)] bg-[var(--ant-color-fill-quaternary)] px-3 py-2 text-[13px] leading-5 text-[var(--ant-color-text-secondary)]"
              >
                <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-[var(--ant-color-text-quaternary)]" />
                正在生成交互卡片…
              </div>
            );
          default:
            return null;
        }
      })}
    </>
  );
}
