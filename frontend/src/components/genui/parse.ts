/**
 * 把一条 assistant 正文拆成「正文段落 + 交互卡片」有序片段。
 *
 * 规则（genui-interactive-output-v1）：
 * - 只有行首恰好是 `:::otaku-ui-v1 ` 的行才可能是卡片块；
 * - 代码围栏内、引用块内、缩进代码行内的同前缀行按普通文本处理；
 * - 单条回答最多 6 个合法块，超出忽略该行并继续正文；
 * - 非法块降级为固定可读提示，绝不把原始 JSON 展示给用户；
 * - 流式未闭合的半行只显示占位骨架，不解析、不可提交；
 * - 正文段落保持原有换行，交给 Markdown 渲染，卡片内不跑 Markdown。
 *
 * 性能：只对「已换行结束」的候选行做一次严格校验，按行内容记忆化；
 * 普通回答（不含前缀）走 O(1) 快路径，不会每 token 全量重校验。
 */

import { hasProtocolLine, protocolLine, isProtocolFragment } from "../chat/protocolLine";
import {
  GENUI_LIMITS,
  GENUI_LINE_PREFIX,
  type GenuiAnswerPart,
  type GenuiValidationResult,
} from "./schema";
import { validateGenuiLine } from "./validate";

const LINE_CACHE_LIMIT = 32;
const lineCache = new Map<string, GenuiValidationResult>();

/** 测试辅助：清空行级校验缓存。 */
export function clearGenuiParseCache(): void {
  lineCache.clear();
}

function validateCachedLine(line: string): GenuiValidationResult {
  const cached = lineCache.get(line);
  if (cached) return cached;
  const result = validateGenuiLine(line);
  if (lineCache.size >= LINE_CACHE_LIMIT) {
    const oldest = lineCache.keys().next();
    if (!oldest.done) lineCache.delete(oldest.value);
  }
  lineCache.set(line, result);
  return result;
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

/** 缩进代码行 / 引用块行：即使有前缀也不当作卡片块。 */
function isInertLine(line: string): boolean {
  return /^ {0,3}>/.test(line) || /^( {4}|\t)/.test(line);
}

function pushText(parts: GenuiAnswerPart[], buffer: string[]): void {
  if (buffer.length === 0) return;
  parts.push({
    kind: "text",
    key: `text-${parts.length}`,
    text: buffer.join(""),
  });
  buffer.length = 0;
}

/**
 * @param content 当前 assistant 消息的完整正文（流式时持续增长）
 * @param enabled 该消息是否允许解析卡片（历史行仅在 interactiveUi===1 时开启）
 * @param streaming 消息仍在流式输出；为 false 时最后一行的块视为已闭合
 */
export function parseAnswerParts(
  content: string,
  enabled: boolean,
  streaming = false,
): GenuiAnswerPart[] {
  if (!enabled || !hasProtocolLine(content, streaming)) {
    return [{ kind: "text", key: "text-0", text: content }];
  }

  const parts: GenuiAnswerPart[] = [];
  const textBuffer: string[] = [];
  let fence: FenceState | null = null;
  let blockCount = 0;
  let sawPending = false;
  let sawIgnoredLine = false;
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

    const candidate = protocolLine.test(line.text) ||
      (!closed && isProtocolFragment(line.text));
    if (!candidate) {
      textBuffer.push(line.text, closed ? "\n" : "");
      continue;
    }

    if (!closed) {
      // 流式半行：保留前缀或卡片行都只放占位，不能解析，也不泄露原始 JSON。
      pushText(parts, textBuffer);
      if (!sawPending) {
        parts.push({ kind: "pending", key: `pending-${parts.length}` });
        sawPending = true;
      }
      continue;
    }

    sawPending = false;
    if (!line.text.startsWith(GENUI_LINE_PREFIX)) {
      textBuffer.push("（这张富内容卡片无法显示）\n");
      continue;
    }
    const result = validateCachedLine(line.text);
    if (!result.ok) {
      if (result.error === "line_too_long") {
        // 超长行按契约忽略，不产生块也不降级提示。
        sawIgnoredLine = true;
        continue;
      }
      pushText(parts, textBuffer);
      parts.push({
        kind: "fallback",
        key: `fallback-${parts.length}`,
        blockIndex: blockCount,
        error: result.error,
      });
      continue;
    }
    if (blockCount >= GENUI_LIMITS.maxBlocksPerAnswer) {
      // 超过 6 个合法块：忽略该块，正文继续。
      continue;
    }
    pushText(parts, textBuffer);
    parts.push({
      kind: "block",
      key: `block-${blockCount}`,
      blockIndex: blockCount,
      block: result.block,
    });
    blockCount += 1;
  }

  pushText(parts, textBuffer);
  if (parts.length === 0) {
    // 整条回答只有一个被忽略的超长卡片行：降级为固定提示，绝不把协议原文
    // 或整段 JSON 当正文展示。
    if (sawIgnoredLine) {
      return [
        { kind: "fallback", key: "fallback-0", blockIndex: 0, error: "line_too_long" },
      ];
    }
    return [{ kind: "text", key: "text-0", text: content }];
  }
  return parts;
}

/** 正文中「合法块」数量（用于测试与诊断）。 */
export function countGenuiBlocks(parts: readonly GenuiAnswerPart[]): number {
  return parts.reduce((total, part) => (part.kind === "block" ? total + 1 : total), 0);
}
