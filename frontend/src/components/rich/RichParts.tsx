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
import { sanitizeAssistantProse } from "@/components/chat/protocolLine";
import type {
  ResolvedRestrictedNavTarget,
  RestrictedNavReturnContext,
} from "@/lib/navigation/restrictedTargets";

import { summarizeRichBlock } from "./layout";
import { parseRichPartsForMessage } from "./parse";
import { useGenuiPreferences } from "./preferences";
import RichBlock, { RichFallback } from "./registry";
import RichPartsV3 from "./v3/RichPartsV3";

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
  /** Protocol version negotiated for this message (2 = frozen v2, 3 = v3). */
  specVersion?: 2 | 3;
  /** Transcript entry id (or live draft message id) that owns these blocks. */
  messageId: string;
  /** Committed entry revision id; null until the answer is settled. */
  revisionId: string | null;
  content: string;
  /** True only for answers flagged for this protocol version. */
  enabled: boolean;
  /** While streaming, an unterminated trailing line stays hidden. */
  streaming: boolean;
  /** False after cancellation/failure/timeout: existing blocks stay read-only. */
  interactive: boolean;
  /** False when the current model/deployment no longer negotiates GenUI. */
  available?: boolean;
  /** v3 only: true only after the owning assistant message is settled/committed. */
  committed?: boolean;
  /** v3 only: true for historical/read-only replays; keeps Navigate & controls inert. */
  readOnly?: boolean;
  /** v3 only: trusted out-of-band server verification for ScheduleTimeline. */
  serverVerified?: boolean;
  /** v3 only: optional return-location context for restricted navigation. */
  returnContext?: RestrictedNavReturnContext;
  /** v3 only: restricted navigation handler invoked only on explicit user click. */
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
}

/**
 * Renders one assistant answer exactly once per message row. The parse result is
 * memoised per (message id, revision, content) so streaming deltas and memoized
 * rows stay cheap, and history restore cannot mix blocks between messages.
 */
export default function RichParts(props: RichPartsProps) {
  if (props.specVersion === 3) {
    return (
      <RichPartsV3
        messageId={props.messageId}
        revisionId={props.revisionId}
        content={props.content}
        enabled={props.enabled}
        streaming={props.streaming}
        interactive={props.interactive}
        available={props.available}
        committed={props.committed}
        readOnly={props.readOnly}
        serverVerified={props.serverVerified}
        returnContext={props.returnContext}
        onNavigate={props.onNavigate}
      />
    );
  }
  return <RichPartsV2 {...props} />;
}

function RichPartsV2(props: RichPartsProps) {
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
            const sanitized = sanitizeAssistantProse(part.text, streaming);
            return sanitized.trim() ? (
              <Markdown key={`text-${index}`} {...MARKDOWN_PROPS} components={markdownComponents}>
                {sanitized}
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
          case "text": {
            const sanitized = sanitizeAssistantProse(part.text, streaming);
            return sanitized.trim() ? (
              <Markdown key={`text-${index}`} {...MARKDOWN_PROPS} components={markdownComponents}>
                {sanitized}
              </Markdown>
            ) : null;
          }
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
