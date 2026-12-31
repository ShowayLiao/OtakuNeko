/**
 * Rich Content Output Protocol v3 — CommonMark fence-aware line parser.
 *
 * Rules (RFC-rich-content-v3 §6.2):
 * - Only lines starting with `:::otaku-ui-v3 ` may become v3 blocks;
 * - Fenced code (``` / ~~~, up to 3 leading spaces), 4-space/tab indented code,
 *   and blockquotes are inert;
 * - Streaming incomplete lines (fragments or unterminated protocol lines) stay
 *   completely hidden and non-interactive (zero raw JSON leakage);
 * - Non-v3 protocol lines (v1/v2/future) or v3 lines when `enabled=false` are
 *   degraded to `RICH_DEGRADED_HINT`, never passed to the v2 parser;
 * - Settled-answer cache keys include messageId, revisionId, enabled, and content.
 */

import {
  hasProtocolLine,
  isDanglingRichMarker,
  isIncompleteProtocolLine,
  isProtocolFragment,
  protocolLine,
} from "@/components/chat/protocolLine";

import { RICH_DEGRADED_HINT } from "../parse";
import {
  RICH_V3_PREFIX,
  type RichV3PartItem,
  type ValidationV3Result,
} from "./types";
import { validateRichV3Line } from "./validate";

const LINE_CACHE_LIMIT = 32;
const lineCache = new Map<string, ValidationV3Result>();

const MESSAGE_CACHE_LIMIT = 8;
const messageCache = new Map<string, RichV3PartItem[]>();

/** Clear v3 line & message caches (for tests). */
export function clearRichV3ParseCache(): void {
  lineCache.clear();
  messageCache.clear();
}

interface SourceLine {
  text: string;
  terminated: boolean;
}

function splitSourceLines(content: string): SourceLine[] {
  const lines: SourceLine[] = [];
  let start = 0;
  for (let index = 0; index < content.length; index += 1) {
    if (content.charCodeAt(index) !== 10) continue;
    let text = content.slice(start, index);
    if (text.endsWith("\r")) text = text.slice(0, -1);
    lines.push({ text, terminated: true });
    start = index + 1;
  }
  if (start < content.length) {
    let text = content.slice(start);
    if (text.endsWith("\r")) text = text.slice(0, -1);
    lines.push({ text, terminated: false });
  }
  return lines;
}

function validateCachedV3Line(line: string): ValidationV3Result {
  const cached = lineCache.get(line);
  if (cached) return cached;
  const result = validateRichV3Line(line);
  if (!result.ok && result.error === "limit_exceeded") return result;
  if (lineCache.size >= LINE_CACHE_LIMIT) {
    const oldest = lineCache.keys().next();
    if (!oldest.done) lineCache.delete(oldest.value);
  }
  lineCache.set(line, result);
  return result;
}

interface FenceState {
  marker: "`" | "~";
  length: number;
}

function fenceOpener(line: string): FenceState | null {
  const match = /^ {0,3}(`{3,}|~{3,})/.exec(line);
  if (!match) return null;
  const marker = match[1][0] as "`" | "~";
  return { marker, length: match[1].length };
}

function closesFence(line: string, fence: FenceState): boolean {
  const match = /^ {0,3}(`{3,}|~{3,})\s*$/.exec(line);
  if (!match) return false;
  return match[1][0] === fence.marker && match[1].length >= fence.length;
}

function isInertLine(line: string): boolean {
  return /^ {0,3}>/.test(line) || /^( {4}|\t)/.test(line);
}

function pushText(parts: RichV3PartItem[], buffer: string[]): void {
  if (buffer.length === 0) return;
  parts.push({ kind: "text", text: buffer.join("") });
  buffer.length = 0;
}

export function parseRichV3Parts(
  content: string,
  enabled: boolean,
  streaming = false,
): RichV3PartItem[] {
  if (!hasProtocolLine(content, streaming)) {
    return [{ kind: "text", text: content }];
  }

  const parts: RichV3PartItem[] = [];
  const textBuffer: string[] = [];
  let fence: FenceState | null = null;
  let blockCount = 0;
  const lines = splitSourceLines(content);

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const lastLine = index === lines.length - 1;
    const closed = line.terminated || (!streaming && lastLine);
    if (fence) {
      textBuffer.push(line.text, closed ? "\n" : "");
      if (closesFence(line.text, fence)) fence = null;
      continue;
    }
    const opener = fenceOpener(line.text);
    if (opener) {
      fence = opener;
      textBuffer.push(line.text, closed ? "\n" : "");
      continue;
    }
    if (isInertLine(line.text)) {
      textBuffer.push(line.text, closed ? "\n" : "");
      continue;
    }
    if (isDanglingRichMarker(line.text)) continue;
    if (!closed && (isProtocolFragment(line.text) || isIncompleteProtocolLine(line.text))) {
      continue;
    }
    if (isIncompleteProtocolLine(line.text)) {
      pushText(parts, textBuffer);
      if (enabled && line.text.startsWith(RICH_V3_PREFIX.trimEnd())) {
        parts.push({
          kind: "invalid",
          error: "json_invalid",
          reason: "incomplete protocol line",
        });
      } else {
        parts.push({ kind: "text", text: RICH_DEGRADED_HINT });
      }
      continue;
    }
    if (!protocolLine.test(line.text)) {
      textBuffer.push(line.text, closed ? "\n" : "");
      continue;
    }

    if (!closed) {
      // Streaming half-line: hide completely so raw JSON never appears.
      continue;
    }

    if (enabled && line.text.startsWith(RICH_V3_PREFIX)) {
      const result = validateCachedV3Line(line.text);
      if (!result.ok) {
        pushText(parts, textBuffer);
        parts.push({
          kind: "invalid",
          error: result.error,
          reason: result.reason,
        });
        continue;
      }
      pushText(parts, textBuffer);
      parts.push({ kind: "rich", blockIndex: blockCount, root: result.root });
      blockCount += 1;
      continue;
    }

    pushText(parts, textBuffer);
    parts.push({ kind: "text", text: RICH_DEGRADED_HINT });
  }

  pushText(parts, textBuffer);
  return parts;
}

export function countRichV3Blocks(parts: readonly RichV3PartItem[]): number {
  return parts.reduce((total, part) => (part.kind === "rich" ? total + 1 : total), 0);
}

export interface RichV3ParseRequest {
  messageId: string;
  revisionId: string | null;
  content: string;
  enabled: boolean;
  streaming: boolean;
}

function messageCacheKey(request: RichV3ParseRequest): string {
  return [
    "v3",
    request.messageId,
    request.revisionId ?? "",
    request.enabled ? "1" : "0",
    request.content,
  ].join("\u0000");
}

export function parseRichV3PartsForMessage(
  request: RichV3ParseRequest,
): RichV3PartItem[] {
  if (request.streaming) {
    return parseRichV3Parts(request.content, request.enabled, true);
  }
  const key = messageCacheKey(request);
  const cached = messageCache.get(key);
  if (cached) return cached;
  const parts = parseRichV3Parts(request.content, request.enabled, false);
  if (messageCache.size >= MESSAGE_CACHE_LIMIT) {
    const oldest = messageCache.keys().next();
    if (!oldest.done) messageCache.delete(oldest.value);
  }
  messageCache.set(key, parts);
  return parts;
}
