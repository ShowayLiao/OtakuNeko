/**
 * GENUI-R3 rich content protocol v2 — line-based parser.
 *
 * Splits one assistant answer into an ordered list of plain-Markdown parts,
 * complete rich blocks and per-block degradation markers. Rules (contract §2):
 * - only a line STARTING with `:::otaku-ui-v2 ` may become a block;
 * - fenced code (``` / ~~~), 4-space/tab indented code and blockquotes are inert;
 * - CRLF, arbitrary stream slices, multiple blocks and missing trailing newline
 *   are handled line by line (no cross-line greedy matching);
 * - a streaming half line is hidden entirely (raw JSON never reaches the UI);
 * - no fixed per-answer block count: every complete, valid block is rendered
 *   in protocol order while the surrounding text continues (each line remains
 *   bounded by its own byte/node limits);
 * - one bad block degrades alone and never swallows neighbouring text.
 *
 * Performance: ordinary answers skip line splitting; validated
 * lines are memoised, and settled answers can be cached per (message, revision).
 */

import {
  hasProtocolLine,
  isDanglingRichMarker,
  isIncompleteProtocolLine,
  isProtocolFragment,
  protocolLine,
} from "../chat/protocolLine";
import { RICH_LINE_PREFIX } from "./schema";
import type { RichPartItem, ValidationResult } from "./types";
import { validateRichLine } from "./validate";

const LINE_CACHE_LIMIT = 32;
const lineCache = new Map<string, ValidationResult>();

/** 测试辅助：清空行级校验缓存。 */
export function clearRichParseCache(): void {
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

function validateCachedLine(line: string): ValidationResult {
  const cached = lineCache.get(line);
  if (cached) return cached;
  const result = validateRichLine(line);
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

/** 缩进代码行 / 引用块行：即使有前缀也不当作富内容块。 */
function isInertLine(line: string): boolean {
  return /^ {0,3}>/.test(line) || /^( {4}|\t)/.test(line);
}

/** 关闭富内容 / 未协商 v2 时，每个协议块替换成的可读提示（绝不显示原文）。 */
export const RICH_DEGRADED_HINT = "（这张富内容卡片无法显示）";

function pushText(parts: RichPartItem[], buffer: string[]): void {
  if (buffer.length === 0) return;
  parts.push({ kind: "text", text: buffer.join("") });
  buffer.length = 0;
}

/**
 * @param content 当前 assistant 消息的完整正文（流式时持续增长）
 * @param enabled 该消息是否允许解析 v2（历史行仅在 genui.spec_version===2 时开启）
 * @param streaming 消息仍在流式输出；为 false 时最后一行的块视为已闭合
 */
export function parseRichParts(
  content: string,
  enabled: boolean,
  streaming = false,
): RichPartItem[] {
  if (!hasProtocolLine(content, streaming)) {
    return [{ kind: "text", text: content }];
  }

  const parts: RichPartItem[] = [];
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
      if (enabled && line.text.startsWith(RICH_LINE_PREFIX.trimEnd())) {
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
      // 流式半行：整行隐藏，既不显示前缀也不显示原始 JSON。
      continue;
    }

    if (enabled && line.text.startsWith(RICH_LINE_PREFIX)) {
      const result = validateCachedLine(line.text);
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

    // 未开启/未协商 v2：不解析 JSON，但协议行绝不作为普通 Markdown 显示。
    // 关闭开关的历史投影也要保留可读降级，且不得吞掉相邻正文。
    pushText(parts, textBuffer);
    parts.push({ kind: "text", text: RICH_DEGRADED_HINT });
  }

  pushText(parts, textBuffer);
  // enabled 且含前缀时，全部行被忽略（半包）也绝不回退原文。
  return parts;
}

/** 正文中「合法 v2 块」数量（用于测试与诊断）。 */
export function countRichBlocks(parts: readonly RichPartItem[]): number {
  return parts.reduce((total, part) => (part.kind === "rich" ? total + 1 : total), 0);
}

// ---------------------------------------------------------------------------
// Settled-answer cache (contract §5.1: cache key must include message + revision)
// ---------------------------------------------------------------------------

const MESSAGE_CACHE_LIMIT = 8;
const messageCache = new Map<string, RichPartItem[]>();

export interface RichParseRequest {
  messageId: string;
  /** Committed entry revision (`source_version` / entry id); null while live. */
  revisionId: string | null;
  content: string;
  enabled: boolean;
  streaming: boolean;
}

function messageCacheKey(request: RichParseRequest): string {
  return [
    request.messageId,
    request.revisionId ?? "",
    request.enabled ? "1" : "0",
    request.content,
  ].join("\u0000");
}

/**
 * Parse for one chat message. Streaming deltas bypass the cache so a growing
 * answer is never confused with an earlier slice; settled answers are cached by
 * (message id + revision + content) so history restore / switching cannot leak
 * parts between messages, and re-renders stay O(1).
 */
export function parseRichPartsForMessage(request: RichParseRequest): RichPartItem[] {
  if (request.streaming) {
    return parseRichParts(request.content, request.enabled, true);
  }
  const key = messageCacheKey(request);
  const cached = messageCache.get(key);
  if (cached) return cached;
  const parts = parseRichParts(request.content, request.enabled, false);
  if (messageCache.size >= MESSAGE_CACHE_LIMIT) {
    const oldest = messageCache.keys().next();
    if (!oldest.done) messageCache.delete(oldest.value);
  }
  messageCache.set(key, parts);
  return parts;
}
