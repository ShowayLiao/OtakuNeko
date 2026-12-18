"use client";

// GENUI-R3 rich content protocol v2 — answer renderer.
//
// Replaces the answer body with an ordered sequence of:
//   Markdown text segment -> RichBlock (validated v2 block) -> RichFallback.
// Coexists with the v1 `GenuiParts` renderer: MessageList picks exactly one per
// message from `interactiveUi` (1 -> GenuiParts, 2 -> RichParts).
//
// Degradation rules (contract §5.1/§5.3/§6.3):
// - `enabled=false` (no v2 capability / not flagged): render the plain Markdown
//   body exactly like the pre-existing answer path;
// - display mode "text" or GenUI disabled: each block becomes a deterministic
//   one-line readable summary — never raw JSON, never HTML;
// - invalid blocks become a readable one-line note and never swallow neighbours.

import "./styles/base.css";
import "./styles/components.css";

import Markdown from "@lobehub/ui/es/Markdown/index";
import { useMemo, type ComponentProps } from "react";

import { markdownComponents } from "@/components/chat/markdownComponents";

import { summarizeRichBlock } from "./layout";
import { parseRichPartsForMessage } from "./parse";
import { useGenuiPreferences } from "./preferences";
import RichBlock, { RichFallback } from "./registry";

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

export interface RichPartsProps {
  /** Transcript entry id (or live draft message id) that owns these blocks. */
  messageId: string;
  /** Committed entry revision id; null until the answer is settled. */
  revisionId: string | null;
  content: string;
  /** True only for answers flagged as v2-capable (`genui.spec_version === 2`). */
  enabled: boolean;
  /** While streaming, an unterminated trailing line stays hidden. */
  streaming: boolean;
  /** False after cancellation/failure/timeout: existing blocks stay read-only. */
  interactive: boolean;
  /** False when the current model/deployment no longer negotiates GenUI. */
  available?: boolean;
}

/**
 * Renders one assistant answer exactly once per message row. The parse result is
 * memoised per (message id, revision, content) so streaming deltas and memoized
 * rows stay cheap, and history restore cannot mix blocks between messages.
 */
export default function RichParts(props: RichPartsProps) {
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
  // Parse even when `enabled=false`: protocol lines must be stripped/degraded
  // into readable text, never rendered as raw JSON Markdown (contract §6.3).
  const parts = useMemo(
    () =>
      parseRichPartsForMessage({ messageId, revisionId, content, enabled, streaming }),
    [content, enabled, messageId, revisionId, streaming],
  );

  const plainText =
    !enabled ||
    !available ||
    !preferences.enabled ||
    preferences.displayMode === "text";

  if (plainText) {
    return (
      <>
        {parts.map((part, index) => {
          if (part.kind === "text") {
            return part.text ? (
              <Markdown key={`text-${index}`} {...MARKDOWN_PROPS} components={markdownComponents}>
                {part.text}
              </Markdown>
            ) : null;
          }
          if (part.kind === "rich") {
            return (
              <p
                key={`rich-${index}`}
                className="rich-text-projection"
                data-testid="rich-text-projection"
              >
                {summarizeRichBlock(part.root.root)}
              </p>
            );
          }
          return (
            <RichFallback
              key={`invalid-${index}`}
              error={part.error}
              reason={part.reason}
              blockIndex={undefined}
            />
          );
        })}
      </>
    );
  }

  return (
    <>
      {parts.map((part, index) => {
        switch (part.kind) {
          case "text":
            return part.text ? (
              <Markdown key={`text-${index}`} {...MARKDOWN_PROPS} components={markdownComponents}>
                {part.text}
              </Markdown>
            ) : null;
          case "rich":
            return (
              <RichBlock
                key={`rich-${part.blockIndex}`}
                messageId={messageId}
                revisionId={revisionId}
                blockIndex={part.blockIndex}
                root={part.root}
                interactive={interactive}
              />
            );
          case "invalid":
            return (
              <RichFallback
                key={`invalid-${index}`}
                error={part.error}
                reason={part.reason}
                blockIndex={undefined}
              />
            );
          default:
            return null;
        }
      })}
    </>
  );
}
