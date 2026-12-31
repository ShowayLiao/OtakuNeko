"use client";

// Rich Content Output Protocol v3 — answer renderer.
//
// Strictly isolated from frozen v2 (`../RichParts.tsx` / `../parse.ts`):
// - Parses only `:::otaku-ui-v3 ` blocks when `enabled=true`;
// - Never feeds v3 lines to the v2 parser;
// - Degrades to deterministic readable text summaries (zero raw JSON leakage)
//   when GenUI is unavailable, disabled in preferences, or in text display mode;
// - Keeps `Navigate` inert until `committed && !streaming && !readOnly`;
// - Passes only out-of-band `serverVerified` (default false) to `ScheduleTimeline`.

import "../styles/base.css";
import "../styles/components.css";

import Markdown from "@lobehub/ui/es/Markdown/index";
import { useMemo, type ComponentProps } from "react";

import { markdownComponents } from "@/components/chat/markdownComponents";
import { sanitizeAssistantProse } from "@/components/chat/protocolLine";
import type {
  ResolvedRestrictedNavTarget,
  RestrictedNavReturnContext,
} from "@/lib/navigation/restrictedTargets";

import { useGenuiPreferences } from "../preferences";
import { RichFallback } from "../registry";
import { summarizeRichV3Block } from "./layout";
import { parseRichV3PartsForMessage } from "./parse";
import RichBlockV3 from "./registry";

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

export interface RichPartsV3Props {
  messageId: string;
  revisionId: string | null;
  content: string;
  /** True only for answers flagged as v3-capable (`genui.spec_version === 3`). */
  enabled: boolean;
  /** While streaming, trailing incomplete lines stay hidden and Navigate stays inert. */
  streaming: boolean;
  /** False after cancellation/failure/timeout: interactive blocks stay read-only. */
  interactive: boolean;
  /** False when the current model/deployment no longer negotiates GenUI/v3. */
  available?: boolean;
  /**
   * True only after the owning assistant message is settled/committed.
   * Fail-closed: defaults to `Boolean(revisionId) && !streaming`.
   */
  committed?: boolean;
  /** True for historical/untrusted replays; prevents Navigate and control writes. */
  readOnly?: boolean;
  /**
   * Out-of-band server verification receipt flag for `ScheduleTimeline`.
   * Fail-closed default `false`; NEVER read from model wire JSON.
   */
  serverVerified?: boolean;
  returnContext?: RestrictedNavReturnContext;
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
}

export default function RichPartsV3(props: RichPartsV3Props) {
  const {
    messageId,
    revisionId,
    content,
    enabled,
    streaming,
    interactive,
    available = true,
    committed = Boolean(revisionId) && !streaming,
    readOnly = !interactive,
    serverVerified = false,
    returnContext,
    onNavigate,
  } = props;

  const preferences = useGenuiPreferences();
  const parts = useMemo(
    () =>
      parseRichV3PartsForMessage({
        messageId,
        revisionId,
        content,
        enabled,
        streaming,
      }),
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
              <Markdown
                key={`text-${index}`}
                {...MARKDOWN_PROPS}
                components={markdownComponents}
              >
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
                {summarizeRichV3Block(part.root.root, { serverVerified })}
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
              <Markdown
                key={`text-${index}`}
                {...MARKDOWN_PROPS}
                components={markdownComponents}
              >
                {sanitized}
              </Markdown>
            ) : null;
          }
          case "rich":
            return (
              <RichBlockV3
                key={`rich-${part.blockIndex}`}
                messageId={messageId}
                revisionId={revisionId}
                blockIndex={part.blockIndex}
                root={part.root}
                interactive={interactive}
                committed={committed}
                streaming={streaming}
                readOnly={readOnly}
                serverVerified={serverVerified}
                returnContext={returnContext}
                onNavigate={onNavigate}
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
