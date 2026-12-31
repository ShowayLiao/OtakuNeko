/** Only classify candidates. The parsers handle fences before consuming a line. */
const prefix = ":::otaku-ui-v";
export const protocolLine = /^:::otaku-ui-v\d+ /;

const DANGLING_COLONS_RE = /^:{3,}[ \t]*$/;
const DANGLING_COLONS_IN_TEXT_RE = /(?:^|\n):{3,}[ \t]*(?:\r?\n|$)/;
const INCOMPLETE_PROTOCOL_RE = /^:::otaku-ui-v(?:\d+(?:\S.*)?)?$/;
const INDENTED_CODE_RE = /^(?: {4}|\t)/;

const DSML_PIPE = "[｜|]";
const DSML_TAG_RE = new RegExp(`<\\/?${DSML_PIPE}\\s*DSML\\s*${DSML_PIPE}[^>]*>`, "i");
const DSML_PARTIAL_TAIL_RE = new RegExp(`<\\/?${DSML_PIPE}\\s*DSML\\s*${DSML_PIPE}[^\\n]*$`, "i");
const DSML_STREAM_PARTIAL_RE = new RegExp(
  `<\\/?${DSML_PIPE}(?:D(?:S(?:M(?:L)?)?)?)?$`,
  "i",
);
const DSML_BLOCK_OPEN_RE = new RegExp(
  `<${DSML_PIPE}\\s*DSML\\s*${DSML_PIPE}\\s*(function_calls|invoke)\\b[^>]*>`,
  "i",
);
const DSML_BLOCK_CLOSE_RE = new RegExp(
  `<\\/${DSML_PIPE}\\s*DSML\\s*${DSML_PIPE}\\s*(function_calls|invoke)\\s*>`,
  "i",
);

const KNOWN_SUMMARY_NODE_PATTERN =
  "(?:MediaCollection|MediaDetail|ComparisonTable|DataTable|Chart|Timeline|" +
  "ProcessSteps|PersonProfile|KnowledgeCard|Stats|ChoiceGroup|DatePicker|" +
  "Button|Navigate|ScheduleTimeline|AreaChart|RadarChart|CalendarHeatmap|" +
  "WatchProgressBar|RatingDistribution|ScatterChart|TagCloud|PeriodicReport|" +
  "Stack|Row|Grid|Carousel|SplitView|Heading|Text|Image|Divider)";

const ECHOED_INVALID_SUMMARY_RE = /^\[富内容：无效块\]$/;
const ECHOED_OMITTED_SUMMARY_RE = /^\[富内容：另有 \d+ 个块因摘要预算省略\]$/;
const ECHOED_RICH_SUMMARY_RE = new RegExp(
  `^\\[富内容：${KNOWN_SUMMARY_NODE_PATTERN}(?:《|[：(]|\\]|$)[^\\n]*\\]$`,
);

export const ECHOED_SUMMARY_FALLBACK = "（此处资料不足，暂未生成新卡片）";
export const ECHOED_INVALID_FALLBACK = "（此处卡片资料不足，暂无法展示）";
export const ECHOED_OMITTED_FALLBACK = "（部分内容因长度限制已省略）";

export function isDanglingRichMarker(line: string): boolean {
  return DANGLING_COLONS_RE.test(line);
}

export function isIncompleteProtocolLine(line: string): boolean {
  return !!line && !protocolLine.test(line) && INCOMPLETE_PROTOCOL_RE.test(line);
}

export function isProtocolFragment(line: string): boolean {
  return !!line && (prefix.startsWith(line) || /^:::otaku-ui-v\d+$/.test(line));
}

export function hasProtocolLine(content: string, streaming: boolean): boolean {
  if (content.includes(prefix)) return true;
  if (DANGLING_COLONS_IN_TEXT_RE.test(content)) return true;
  if (!streaming) return false;
  return isProtocolFragment(content.slice(content.lastIndexOf("\n") + 1).replace(/\r$/, ""));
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

function stripDsmlInline(
  line: string,
  activeBlock: string | null,
  streaming: boolean,
): { cleaned: string; activeBlock: string | null; consumedWhole: boolean } {
  let remaining = line;
  let block = activeBlock;
  let touched = false;
  let out = "";

  while (remaining.length > 0) {
    if (block !== null) {
      const closeMatch = DSML_BLOCK_CLOSE_RE.exec(remaining);
      if (!closeMatch) {
        return { cleaned: "", activeBlock: block, consumedWhole: true };
      }
      if (closeMatch[1].toLowerCase() === block) {
        block = null;
      }
      remaining = remaining.slice(closeMatch.index + closeMatch[0].length);
      touched = true;
      continue;
    }

    const openMatch = DSML_BLOCK_OPEN_RE.exec(remaining);
    const tagMatch = DSML_TAG_RE.exec(remaining);
    let nextMatch: RegExpExecArray | null = null;
    let isBlockOpen = false;
    if (openMatch && (!tagMatch || openMatch.index <= tagMatch.index)) {
      nextMatch = openMatch;
      isBlockOpen = true;
    } else if (tagMatch) {
      nextMatch = tagMatch;
    }

    if (!nextMatch) {
      const partial = DSML_PARTIAL_TAIL_RE.exec(remaining);
      if (partial) {
        out += remaining.slice(0, partial.index);
        touched = true;
      } else if (streaming) {
        const streamPartial = DSML_STREAM_PARTIAL_RE.exec(remaining);
        if (streamPartial) {
          out += remaining.slice(0, streamPartial.index);
          touched = true;
        } else {
          out += remaining;
        }
      } else {
        out += remaining;
      }
      break;
    }

    out += remaining.slice(0, nextMatch.index);
    remaining = remaining.slice(nextMatch.index + nextMatch[0].length);
    touched = true;
    if (isBlockOpen && !nextMatch[0].trimEnd().endsWith("/>")) {
      block = nextMatch[1].toLowerCase();
    }
  }

  return {
    cleaned: out,
    activeBlock: block,
    consumedWhole: touched && out.trim().length === 0,
  };
}

function replaceEchoedSummary(line: string): string | null {
  const trimmed = line.trim();
  if (ECHOED_INVALID_SUMMARY_RE.test(trimmed)) return ECHOED_INVALID_FALLBACK;
  if (ECHOED_OMITTED_SUMMARY_RE.test(trimmed)) return ECHOED_OMITTED_FALLBACK;
  if (ECHOED_RICH_SUMMARY_RE.test(trimmed)) return ECHOED_SUMMARY_FALLBACK;
  return null;
}

/**
 * Sanitize untrusted assistant prose outside code fences before Markdown rendering:
 * - removes leaked DSML tags/blocks (fullwidth `｜` and ASCII `|`) and streaming tails;
 * - removes standalone dangling `:::` lines (preserving `:::note`);
 * - replaces echoed internal `[富内容：…]` history summary lines with readable notes.
 */
export function sanitizeAssistantProse(content: string, streaming = false): string {
  if (!content) return content;
  const mayNeedWork =
    content.includes("DSML") ||
    content.toLowerCase().includes("dsml") ||
    content.includes(":::") ||
    content.includes("[富内容：") ||
    (streaming && (content.includes("｜") || content.includes("|")));
  if (!mayNeedWork) return content;

  const lines = content.split("\n");
  const out: string[] = [];
  let fence: FenceState | null = null;
  let activeBlock: string | null = null;

  for (let index = 0; index < lines.length; index += 1) {
    const rawLine = lines[index];
    const body = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
    const isLastLine = index === lines.length - 1;

    if (fence) {
      out.push(body);
      if (closesFence(body, fence)) fence = null;
      continue;
    }
    const opener = fenceOpener(body);
    if (opener) {
      fence = opener;
      out.push(body);
      continue;
    }
    if (INDENTED_CODE_RE.test(body)) {
      out.push(body);
      continue;
    }

    if (activeBlock === null) {
      if (isDanglingRichMarker(body)) continue;
      if (isIncompleteProtocolLine(body)) continue;
      const fallback = replaceEchoedSummary(body);
      if (fallback !== null) {
        out.push(fallback);
        continue;
      }
    }

    const result = stripDsmlInline(body, activeBlock, streaming && isLastLine);
    activeBlock = result.activeBlock;
    if (result.consumedWhole) continue;
    out.push(result.cleaned);
  }

  return out.join("\n");
}
