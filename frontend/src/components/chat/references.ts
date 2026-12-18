/**
 * 结构化消息引用（structured message input v1）的前端模型与纯函数。
 *
 * 契约只认 `{id,type,target,annotation?}`；`title`/`subtitle` 是客户端显示提示，
 * 发送前必须剥离（`toAgentReference`）。历史消息只消费服务端 `display` 快照，
 * 不再回写或重新提交。
 */

import type {
  AgentMediaReferenceTarget,
  AgentQuoteReferenceTarget,
  AgentReferenceDisplayItem,
  AgentReferenceItem,
  AgentUiSelectionReferenceTarget,
} from "@/services/agent/client";
import type { SearchResultItem } from "./SearchBar";
import type { MediaChatReference } from "@/features/MediaAssist/chatReference";

/** 契约 + 客户端显示提示；显示字段不会进入请求体。 */
export type ComposerReference = AgentReferenceItem & {
  title?: string;
  subtitle?: string;
  /** 作品封面快照（仅媒体引用）；发送前剥离。 */
  cover?: string;
  /** 引用来源说明（如「引用自 AI 的回复」）；发送前剥离。 */
  sourceLabel?: string;
};

export interface ReferenceView {
  id: string;
  type: AgentReferenceItem["type"];
  available: boolean;
  title: string;
  subtitle?: string;
  unavailableReason?: string;
  quoteText?: string;
  annotation?: string;
  coverUrl?: string;
  sourceLabel?: string;
  target?:
    | AgentMediaReferenceTarget
    | AgentQuoteReferenceTarget
    | AgentUiSelectionReferenceTarget
    | { attachment_id: string };
}

export const MAX_REFERENCES = 16;
export const MAX_ANNOTATION_CODE_POINTS = 1024;
export const MAX_QUOTE_CODE_POINTS = 2048;

const TYPE_LABELS: Record<AgentReferenceItem["type"], string> = {
  media: "媒体",
  quote: "引用",
  image: "图片",
  file: "文件",
  ui_selection: "交互卡片",
};

export function referenceTypeLabel(type: AgentReferenceItem["type"]): string {
  return TYPE_LABELS[type];
}

/** 生成单条消息内唯一的引用实例 id（同对象多实例使用不同 id）。 */
export function newReferenceId(): string {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi && typeof cryptoApi.randomUUID === "function") {
    return cryptoApi.randomUUID();
  }
  return `ref-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function canonicalValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonicalValue);
  if (value && typeof value === "object") {
    const sorted = Object.entries(value as Record<string, unknown>)
      .sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0))
      .map(([key, item]) => [key, canonicalValue(item)]);
    return Object.fromEntries(sorted);
  }
  return value;
}

/** 目标身份键；搜索入口重复选同一媒体时用它去重（同对象多实例仍可由桥接层添加）。 */
export function referenceTargetKey(reference: {
  type: AgentReferenceItem["type"];
  target: AgentReferenceItem["target"];
}): string {
  return `${reference.type}:${JSON.stringify(canonicalValue(reference.target))}`;
}

export function truncateText(text: string, max: number): string {
  if (text.length <= max) return text;
  return `${text.slice(0, Math.max(0, max - 1))}…`;
}

function codePointLength(text: string): number {
  return Array.from(text).length;
}

/** 清空评论后不应保留空字符串 annotation。 */
export function normalizeAnnotation(value: string | undefined): string | undefined {
  if (value == null) return undefined;
  if (value.length === 0) return undefined;
  return value;
}

export function clampAnnotation(value: string): string {
  const points = Array.from(value);
  if (points.length <= MAX_ANNOTATION_CODE_POINTS) return value;
  return points.slice(0, MAX_ANNOTATION_CODE_POINTS).join("");
}

/** 剥离客户端显示字段，得到可直接提交的契约引用（深拷贝 target/annotation）。 */
export function toAgentReference(item: ComposerReference): AgentReferenceItem {
  const base = {
    id: item.id,
    type: item.type,
    target: JSON.parse(JSON.stringify(item.target)) as AgentReferenceItem["target"],
  } as AgentReferenceItem;
  const annotation = normalizeAnnotation(item.annotation);
  return annotation ? { ...base, annotation } : base;
}

export function toAgentReferences(items: ComposerReference[]): AgentReferenceItem[] {
  return items.map(toAgentReference);
}

/** 显示用标题：优先客户端提示，其次用可安全展示的 target 摘要。 */
export function referenceTitleOf(
  type: AgentReferenceItem["type"],
  target: AgentReferenceItem["target"],
  fallback?: string | null,
): string {
  if (fallback) return fallback;
  if (type === "quote") {
    return truncateText(
      plainQuoteText((target as AgentQuoteReferenceTarget).selected_text),
      48,
    );
  }
  if (type === "ui_selection") {
    const values = (target as AgentUiSelectionReferenceTarget).values;
    return truncateText(values.length > 0 ? values.join("、") : "交互选择", 48);
  }
  if (type === "media") return "作品";
  return referenceTypeLabel(type);
}

export function mediaReferenceFromSearchItem(item: SearchResultItem): ComposerReference {
  const mediaId = item.catalogItem?.media_id ?? String(item.sourceId ?? item.id);
  const cover = item.cover?.trim();
  return {
    id: newReferenceId(),
    type: "media",
    target: { kind: "local", media_id: mediaId },
    title: item.title,
    subtitle: item.entityType ?? undefined,
    cover: cover ? cover : undefined,
  };
}

/** 作品卡片/详情桥接的引用：本地 media_id 优先，外部实体回退到 triple。 */
export function mediaReferenceFromChatReference(reference: MediaChatReference): ComposerReference {
  const external =
    reference.provider && reference.entityType && reference.externalId
      ? {
          kind: "external" as const,
          provider: reference.provider,
          entity_type: reference.entityType,
          external_id: reference.externalId,
        }
      : null;
  const cover = reference.cover?.trim();
  return {
    id: newReferenceId(),
    type: "media",
    target: external ?? { kind: "local", media_id: String(reference.sourceId || reference.id) },
    title: reference.title,
    subtitle: external?.provider,
    cover: cover ? cover : undefined,
  };
}

/** 客户端乐观引用 → 统一视图（与历史消息共用 ReferenceChipList/Detail）。 */
export function composerReferenceView(reference: ComposerReference): ReferenceView {
  const quoteText =
    reference.type === "quote"
      ? plainQuoteText((reference.target as AgentQuoteReferenceTarget).selected_text)
      : undefined;
  return {
    id: reference.id,
    type: reference.type,
    available: true,
    title: reference.title ?? referenceTitleOf(reference.type, reference.target),
    subtitle: reference.subtitle,
    quoteText,
    annotation: reference.annotation,
    coverUrl: reference.cover || undefined,
    sourceLabel: reference.sourceLabel,
    target: reference.target,
  };
}

/** 客户端乐观消息的 display 投影（与历史消息共用同一渲染结构）。 */
export function referenceDisplayOf(reference: ComposerReference): AgentReferenceDisplayItem {
  return {
    reference_id: reference.id,
    type: reference.type,
    available: true,
    title: reference.title ?? referenceTitleOf(reference.type, reference.target),
    subtitle: reference.subtitle ?? null,
    cover_url: reference.cover ?? null,
  };
}

/** 引用来源说明：历史消息根据被引用消息的作者角色生成。 */
export function quoteSourceLabel(role?: "user" | "assistant"): string {
  return role === "user" ? "引用自你的消息" : "引用自 AI 的回复";
}

/**
 * 历史引用视图：消费服务端 display 快照；提交引用只用于补出 target、
 * 已提交评论与引用正文（display 不携带这些字段）。
 */
export function historyReferenceViews(
  display: AgentReferenceDisplayItem[] | undefined,
  references?: AgentReferenceItem[],
  roleByEntryId?: ReadonlyMap<string, "user" | "assistant">,
): ReferenceView[] {
  if (!display || display.length === 0) return [];
  const submitted = new Map<string, AgentReferenceItem>();
  for (const item of references ?? []) submitted.set(item.id, item);
  return display.map((item) => {
    const reference = submitted.get(item.reference_id);
    const target = reference?.target;
    const quoteTarget = target as AgentQuoteReferenceTarget | undefined;
    const quoteText =
      item.available && item.type === "quote"
        ? plainQuoteText(quoteTarget?.selected_text ?? "")
        : undefined;
    const sourceLabel =
      item.type === "quote"
        ? quoteSourceLabel(roleByEntryId?.get(quoteTarget?.message_id ?? ""))
        : undefined;
    const fallbackTitle = target
      ? referenceTitleOf(item.type, target)
      : referenceTypeLabel(item.type);
    return {
      id: item.reference_id,
      type: item.type,
      available: item.available,
      title:
        item.type === "quote"
          ? truncateText(quoteText ?? "", 48) || "引用消息"
          : (item.title ?? fallbackTitle),
      subtitle: item.subtitle ?? undefined,
      unavailableReason: item.available
        ? undefined
        : (item.unavailable_reason ?? "来源不可用"),
      quoteText,
      annotation: reference?.annotation,
      coverUrl: item.cover_url ?? undefined,
      sourceLabel,
      target,
    };
  });
}

/** 显示用引用文本：去掉 Markdown 标记、折叠空白，避免把 `**` 等源码符号展示给用户。 */
export function plainQuoteText(text: string): string {
  return text
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/```[^\n]*\n?/g, "")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/~~([^~]+)~~/g, "$1")
    .replace(/(^|[\s（(])\*([^*\n]+)\*(?=$|[\s，。、）)!?:；])/g, "$1$2")
    .replace(/(^|[\s（(])_([^_\n]+)_(?=$|[\s，。、）)!?:；])/g, "$1$2")
    .replace(/\\([\\`*_{}[\]()#+\-.!|>~])/g, "$1")
    .replace(/[*_~`]+/g, "")
    .replace(/[ \t\r\n]+/g, " ")
    .trim();
}

interface VisibleProjection {
  /** 渲染后可见字符的紧凑文本（去掉空白与 Markdown 标记，保持出现顺序）。 */
  text: string;
  /** 每个紧凑字符对应的原文 UTF-16 起点。 */
  starts: number[];
  /** 每个紧凑字符对应的原文 UTF-16 终点（不含）。 */
  ends: number[];
}

function isMarkdownWhitespace(char: string): boolean {
  return (
    char === " " ||
    char === "\t" ||
    char === "\n" ||
    char === "\r" ||
    char === "\f" ||
    char === "\u00a0"
  );
}

function lineEndAt(content: string, index: number): number {
  const next = content.indexOf("\n", index);
  return next < 0 ? content.length : next;
}

function findClosingMarker(content: string, from: number, marker: string): number {
  let index = from;
  while (index < content.length) {
    index = content.indexOf(marker, index);
    if (index < 0) return -1;
    // 结束标记后不能紧跟字母数字，避免把 `3 * 4 * 5` 当成强调。
    const after = content[index + marker.length];
    if (after === undefined || !/[A-Za-z0-9]/.test(after)) return index;
    index += marker.length;
  }
  return -1;
}

/**
 * 由原始 Markdown 生成「渲染后可见文本」投影，并保留每个可见字符的原文区间。
 *
 * 只处理对话里常见的轻量 Markdown（标题/列表/引用前缀、粗体/斜体/删除线/
 * 行内代码/围栏代码/链接、表格分隔线）。复杂结构匹配失败时返回 null 由调用方
 * 退回“仅复制”，绝不猜测原文。
 */
function buildVisibleProjection(content: string): VisibleProjection {
  const chars: string[] = [];
  const starts: number[] = [];
  const ends: number[] = [];

  const emit = (char: string, start: number, end: number) => {
    chars.push(char);
    starts.push(start);
    ends.push(end);
  };

  const emitPlainRun = (text: string, offset: number) => {
    for (let index = 0; index < text.length; index += 1) {
      const char = text[index];
      if (isMarkdownWhitespace(char)) continue;
      emit(char, offset + index, offset + index + 1);
    }
  };

  let index = 0;
  let inFence = false;
  let fenceMarker = "";
  let atLineStart = true;

  while (index < content.length) {
    const char = content[index];

    if (inFence) {
      if (atLineStart) {
        let probe = index;
        while (probe < content.length && content[probe] === " ") probe += 1;
        if (content.startsWith(fenceMarker, probe)) {
          index = lineEndAt(content, probe) + 1;
          inFence = false;
          atLineStart = true;
          continue;
        }
      }
      if (char === "\n") {
        atLineStart = true;
        index += 1;
        continue;
      }
      if (!isMarkdownWhitespace(char)) emit(char, index, index + 1);
      atLineStart = false;
      index += 1;
      continue;
    }

    // 围栏代码块开头：``` 或 ~~~
    if (atLineStart) {
      const fence = /^( {0,3})(```+|~~~+)/.exec(content.slice(index, index + 8));
      if (fence) {
        fenceMarker = fence[2][0].repeat(3);
        inFence = true;
        index += fence[0].length;
        index = lineEndAt(content, index) + 1;
        atLineStart = true;
        continue;
      }

      let lineIndex = index;
      while (lineIndex < content.length && content[lineIndex] === " ") lineIndex += 1;
      const rest = content.slice(lineIndex);

      // 标题前缀
      const heading = /^#{1,6}[ \t]+/.exec(rest);
      if (heading) {
        index = lineIndex + heading[0].length;
        atLineStart = false;
        continue;
      }
      // 引用前缀
      if (rest.startsWith(">")) {
        index = lineIndex + 1;
        if (content[index] === " ") index += 1;
        atLineStart = false;
        continue;
      }
      // 无序/有序列表前缀
      const listMarker = /^(?:[-+*]|\d{1,9}[.)])[ \t]+/.exec(rest);
      if (listMarker) {
        index = lineIndex + listMarker[0].length;
        atLineStart = false;
        continue;
      }
      // 分隔线与表格分隔行（渲染后没有文本）
      const line = content.slice(lineIndex, lineEndAt(content, lineIndex));
      if (
        /^([-*_])(?:[ \t]*\1){2,}[ \t]*$/.test(line) ||
        /^\|?[ \t:|-]+\|[ \t:|-]*$/.test(line)
      ) {
        index = lineEndAt(content, lineIndex) + 1;
        atLineStart = true;
        continue;
      }
      atLineStart = false;
    }

    if (char === "\n") {
      atLineStart = true;
      index += 1;
      continue;
    }
    if (isMarkdownWhitespace(char)) {
      index += 1;
      continue;
    }

    // 转义字符：渲染为后面那个字符。
    if (char === "\\" && index + 1 < content.length) {
      emit(content[index + 1], index, index + 2);
      index += 2;
      continue;
    }

    // 行内 HTML 标签：渲染后不产生文本（<br>、<span> 等）。
    if (char === "<") {
      const tag = /^<\/?[A-Za-z][^<>]*>/.exec(content.slice(index, index + 200));
      if (tag) {
        index += tag[0].length;
        continue;
      }
    }

    // HTML 实体：渲染为对应字符。
    if (char === "&") {
      const entity = /^&(amp|lt|gt|quot|#39|nbsp|#\d{1,7}|#x[0-9a-fA-F]{1,6});/.exec(
        content.slice(index, index + 12),
      );
      if (entity) {
        const decoded =
          entity[1] === "amp"
            ? "&"
            : entity[1] === "lt"
              ? "<"
              : entity[1] === "gt"
                ? ">"
                : entity[1] === "quot"
                  ? '"'
                  : entity[1] === "#39"
                    ? "'"
                    : entity[1] === "nbsp"
                      ? " "
                      : String.fromCodePoint(
                          entity[1].startsWith("#x")
                            ? Number.parseInt(entity[1].slice(2), 16)
                            : Number.parseInt(entity[1].slice(1), 10),
                        );
        if (decoded !== " ") emit(decoded, index, index + entity[0].length);
        index += entity[0].length;
        continue;
      }
    }

    // 图片：渲染后没有文本。
    if (char === "!" && content[index + 1] === "[") {
      const close = content.indexOf("]", index + 2);
      if (close >= 0 && content[close + 1] === "(") {
        const paren = content.indexOf(")", close + 2);
        if (paren >= 0) {
          index = paren + 1;
          continue;
        }
      }
    }

    // 链接：[文字](url) → 只保留文字。
    if (char === "[") {
      const close = content.indexOf("]", index + 1);
      if (close >= 0 && content[close + 1] === "(") {
        const paren = content.indexOf(")", close + 2);
        if (paren >= 0) {
          emitPlainRun(content.slice(index + 1, close), index + 1);
          index = paren + 1;
          continue;
        }
      }
    }

    // 行内代码：`code` → 保留 code 文本。
    if (char === "`") {
      let run = 1;
      while (content[index + run] === "`") run += 1;
      const marker = "`".repeat(run);
      const close = content.indexOf(marker, index + run);
      if (close >= 0) {
        emitPlainRun(content.slice(index + run, close), index + run);
        index = close + run;
        continue;
      }
    }

    // 粗体/斜体/删除线：跳过标记，递归处理内部文本。
    const strongMarker =
      (content.startsWith("**", index) && "**") ||
      (content.startsWith("__", index) && "__") ||
      (content.startsWith("~~", index) && "~~") ||
      (char === "*" && "*") ||
      (char === "_" && "_");
    if (strongMarker) {
      const close = findClosingMarker(content, index + strongMarker.length, strongMarker);
      if (close >= 0) {
        emitPlainRun(content.slice(index + strongMarker.length, close), index + strongMarker.length);
        index = close + strongMarker.length;
        continue;
      }
    }

    // 表格竖线：渲染后只是单元格拼接，没有可见符号。
    if (char === "|") {
      index += 1;
      continue;
    }

    emit(char, index, index + 1);
    index += 1;
  }

  return { text: chars.join(""), starts, ends };
}

/** 紧凑化选区文本：去掉空白（渲染层换行/缩进不属于原文内容）。 */
function compactSelectionText(text: string): string {
  return Array.from(text)
    .filter((char) => !isMarkdownWhitespace(char))
    .join("");
}

function countOccurrences(text: string, needle: string): number {
  if (!needle) return 0;
  let count = 0;
  let index = text.indexOf(needle);
  while (index >= 0) {
    count += 1;
    index = text.indexOf(needle, index + 1);
  }
  return count;
}

/**
 * 纯文本选区 → 引用：优先在原文中按 occurrence 找精确连续切片；若选区来自
 * Markdown 渲染结果（粗体标记、列表序号、硬换行等导致与源码不一致），退回
 * 可见文本投影定位，并把结果落回原文连续切片（服务端仍校验 `原文[start:end]
 * === selected_text`）。无法可靠定位时返回 null，调用方只提供复制。
 */
export function quoteReferenceFromSelection(options: {
  messageId: string;
  revisionId: string;
  content: string;
  selectedText: string;
  /** 0-based occurrence of selectedText before the selection inside rendered text. */
  occurrence: number;
  /** 可选：渲染后 DOM 文本；与 renderedStart 一起用于投影定位。 */
  renderedText?: string;
  /** 可选：选区起点在 renderedText 中的 UTF-16 偏移。 */
  renderedStart?: number;
}): ComposerReference | null {
  const { messageId, revisionId, content, selectedText, occurrence } = options;
  if (!selectedText || selectedText.trim().length === 0) return null;
  const selectedPoints = codePointLength(selectedText);
  if (selectedPoints > MAX_QUOTE_CODE_POINTS) return null;

  const buildReference = (rawSlice: string, rawIndex: number) => {
    const start = codePointLength(content.slice(0, rawIndex));
    const end = start + codePointLength(rawSlice);
    return {
      id: newReferenceId(),
      type: "quote" as const,
      target: {
        message_id: messageId,
        revision_id: revisionId,
        selected_text: rawSlice,
        range: { start, end },
      },
      title: truncateText(plainQuoteText(rawSlice), 48),
      subtitle: "引用消息",
    };
  };

  let index = -1;
  let from = 0;
  for (let found = 0; found <= occurrence; found += 1) {
    index = content.indexOf(selectedText, from);
    if (index < 0) break;
    from = index + 1;
  }
  if (index >= 0 && content.slice(index, index + selectedText.length) === selectedText) {
    return buildReference(selectedText, index);
  }

  // 回退：按渲染后可见文本做紧凑匹配，再把区间映射回原文。
  const compactSelected = compactSelectionText(selectedText);
  if (compactSelected.length === 0) return null;
  const projection = buildVisibleProjection(content);
  const renderedText = options.renderedText;
  const renderedStart = options.renderedStart;
  const matchesBefore =
    renderedText !== undefined && renderedStart !== undefined
      ? countOccurrences(
          compactSelectionText(renderedText.slice(0, renderedStart)),
          compactSelected,
        )
      : occurrence;
  let projectedIndex = -1;
  let projectedFrom = 0;
  for (let found = 0; found <= matchesBefore; found += 1) {
    projectedIndex = projection.text.indexOf(compactSelected, projectedFrom);
    if (projectedIndex < 0) return null;
    projectedFrom = projectedIndex + 1;
  }
  const rawStart = projection.starts[projectedIndex];
  const rawEnd = projection.ends[projectedIndex + compactSelected.length - 1];
  if (rawStart === undefined || rawEnd === undefined) return null;
  const rawSlice = content.slice(rawStart, rawEnd);
  if (rawSlice.length === 0 || codePointLength(rawSlice) > MAX_QUOTE_CODE_POINTS) {
    return null;
  }
  return buildReference(rawSlice, rawStart);
}
