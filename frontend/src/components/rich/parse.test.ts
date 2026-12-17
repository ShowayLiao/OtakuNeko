/**
 * GENUI-R3 rich content v2 解析器单测。
 *
 * 覆盖契约 §2 行状态机与 §5 流式/历史规则：
 * - 前缀行 / 单行 JSON / 围栏 / 缩进 / 引用块的判定；
 * - CRLF、半包、多块、>48KiB、无固定块数上限；
 * - 流式半包与关闭开关时绝不显示原始 JSON（Lead review 两个契约问题）；
 * - 非法块只降级自身，不吞相邻正文；
 * - 历史缓存键含 message id + revision。
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { beforeEach, describe, expect, it } from "vitest";

import {
  RICH_DEGRADED_HINT,
  clearRichParseCache,
  countRichBlocks,
  parseRichParts,
  parseRichPartsForMessage,
} from "./parse";
import { isRichSpecVersion, RICH_LIMITS, RICH_LINE_PREFIX } from "./schema";
import type { RichPartItem } from "./types";

function readRepoFile(relativeToTestFile: string): string {
  return readFileSync(
    fileURLToPath(new URL(relativeToTestFile, import.meta.url)),
    "utf8",
  );
}

const MIXED = readRepoFile(
  "../../../../docs/frontend-qa/deepseek/v3/fixtures/rich-mixed.md",
);

const VALID_HEADING = `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"Heading","text":"内容标题"}}`;
const VALID_MEDIA = `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"MediaCollection","items":[{"provider":"tmdb","provider_id":"603","media_type":"movie","title":"黑客帝国","source_name":"TMDB"}]}}`;
const INVALID_VERSION = `${RICH_LINE_PREFIX}{"specVersion":1,"root":{"type":"Text","text":"旧版本"}}`;
const HALF_LINE = `${RICH_LINE_PREFIX}{"specVersion":2,"root":`;
const LONG_LINE = `${RICH_LINE_PREFIX}${"x".repeat(RICH_LIMITS.maxLineBytes + 1)}`;

function kinds(parts: readonly RichPartItem[]): string[] {
  return parts.map((part) => part.kind);
}

function textOf(parts: readonly RichPartItem[]): string {
  return parts
    .filter((part): part is Extract<RichPartItem, { kind: "text" }> => part.kind === "text")
    .map((part) => part.text)
    .join("");
}

beforeEach(() => {
  clearRichParseCache();
});

describe("parseRichParts · 混排样例 rich-mixed.md", () => {
  it("解析出 2 个块并保留前后正文顺序", () => {
    const parts = parseRichParts(MIXED, true);
    expect(countRichBlocks(parts)).toBe(2);

    const rich = parts.filter(
      (part): part is Extract<RichPartItem, { kind: "rich" }> => part.kind === "rich",
    );
    expect(rich[0].blockIndex).toBe(0);
    expect(rich[0].root.root.type).toBe("Stack");
    const firstChildren =
      rich[0].root.root.type === "Stack" ? rich[0].root.root.children : [];
    expect(firstChildren.map((child) => child.type)).toContain("MediaCollection");
    expect(rich[1].blockIndex).toBe(1);
    expect(rich[1].root.root.type).toBe("ComparisonTable");
    expect(rich[1].root.root.type === "ComparisonTable" && rich[1].root.root.title).toBe(
      "补充对比",
    );

    const text = textOf(parts);
    expect(text).toContain("这是块之前的普通 Markdown 正文");
    expect(text).toContain("卡片之后继续输出正文");
    // 真正的协议块行不得以原文出现在正文中。
    expect(text).not.toContain('"type":"MediaCollection"');
    expect(text).not.toContain('"type":"ComparisonTable"');
    // 围栏里的假前缀属于代码样例：不能被解析，仍留在 Markdown 文本里。
    expect(text).toContain("// 围栏内出现的前缀不能被解析");
    expect(text).toContain('"不应解析"');
  });

  it("只有被前缀起始的行才会成为块；缩进/引用行即使带前缀也不解析", () => {
    const content = [
      `  ${VALID_HEADING}`,
      `> ${VALID_HEADING}`,
      `\t${VALID_HEADING}`,
      "正文",
    ].join("\n");
    const parts = parseRichParts(content, true);
    expect(countRichBlocks(parts)).toBe(0);
    expect(textOf(parts)).toContain("正文");
  });

  it("缺省 source_name 且根对象后多一个 } 的媒体行正常成块，不泄漏尾部字符", () => {
    const recoverableMedia = `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"MediaCollection","items":[{"provider":"bangumi","provider_id":"400602","media_type":"anime","title":"葬送的芙莉莲"}]}}}`;
    const parts = parseRichParts(`前文\n${recoverableMedia}\n后文`, true);
    expect(kinds(parts)).toEqual(["text", "rich", "text"]);
    const rich = parts.find(
      (part): part is Extract<RichPartItem, { kind: "rich" }> => part.kind === "rich",
    );
    expect(rich?.root.root.type).toBe("MediaCollection");
    if (rich?.root.root.type === "MediaCollection") {
      expect(rich.root.root.items[0].source_name).toBe("Bangumi");
    }
    const text = textOf(parts);
    expect(text).toContain("前文");
    expect(text).toContain("后文");
    expect(text).not.toContain('"type":"MediaCollection"');
    expect(text).not.toContain("400602");
  });
});

describe("parseRichParts · 流式半包（契约 §5.1）", () => {
  it("未闭合的最后一行整行隐藏，不显示前缀或 JSON 片段", () => {
    const parts = parseRichParts(`${RICH_LINE_PREFIX}{"specVersion"`, true, true);
    expect(parts).toEqual([]);
  });

  it("正文之后的半包不泄漏原文，也不吞掉正文", () => {
    const parts = parseRichParts(`前文\n${HALF_LINE}`, true, true);
    expect(textOf(parts)).toContain("前文");
    const joined = textOf(parts);
    expect(joined).not.toContain(RICH_LINE_PREFIX);
    expect(joined).not.toContain('{"specVersion"');
    expect(countRichBlocks(parts)).toBe(0);
  });

  it("流式中已完整但仍缺换行的块保持隐藏，闭合后才渲染", () => {
    expect(parseRichParts(VALID_HEADING, true, true)).toEqual([]);
    expect(countRichBlocks(parseRichParts(VALID_HEADING, true, false))).toBe(1);
  });

  it("流式末尾半包被隐藏后，前面的完整块仍正常渲染", () => {
    const parts = parseRichParts(`${VALID_MEDIA}\n${VALID_HEADING}\n${HALF_LINE}`, true, true);
    expect(countRichBlocks(parts)).toBe(2);
    expect(textOf(parts)).not.toContain('{"specVersion":2,"root":');
  });
});

describe("parseRichParts · 降级与上限（契约 §2.4/§2.5）", () => {
  it("超过 48KiB 的协议行降级且不泄漏原文", () => {
    const parts = parseRichParts(`前文\n${LONG_LINE}\n后文`, true);
    expect(countRichBlocks(parts)).toBe(0);
    expect(parts[1]).toMatchObject({ kind: "invalid", error: "limit_exceeded" });
    expect(textOf(parts)).toContain("前文");
    expect(textOf(parts)).toContain("后文");
    expect(textOf(parts)).not.toContain(RICH_LINE_PREFIX);
  });

  it("没有固定块数上限：12 个合法块全部渲染并保留协议顺序", () => {
    const blockCount = 12;
    const content = Array.from(
      { length: blockCount },
      (_value, index) =>
        `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"Heading","text":"块 ${index}"}}`,
    ).join("\n");
    const parts = parseRichParts(content, true);
    expect(countRichBlocks(parts)).toBe(blockCount);
    const rich = parts.filter(
      (part): part is Extract<RichPartItem, { kind: "rich" }> => part.kind === "rich",
    );
    expect(rich.map((part) => part.blockIndex)).toEqual(
      Array.from({ length: blockCount }, (_value, index) => index),
    );
    expect(textOf(parts)).toBe("");
  });

  it("非法块只降级自身，前后正文保留且不出现在文本里", () => {
    const parts = parseRichParts(`前文\n${INVALID_VERSION}\n后文`, true);
    expect(kinds(parts)).toEqual(["text", "invalid", "text"]);
    const invalid = parts.find(
      (part): part is Extract<RichPartItem, { kind: "invalid" }> => part.kind === "invalid",
    );
    expect(invalid?.error).toBe("version_invalid");
    const text = textOf(parts);
    expect(text).toContain("前文");
    expect(text).toContain("后文");
    expect(text).not.toContain(RICH_LINE_PREFIX);
  });

  it("块序号只统计合法块（坏行不占号）", () => {
    const parts = parseRichParts(
      `前文\n${INVALID_VERSION}\n${VALID_HEADING}\n中段\n${VALID_MEDIA}`,
      true,
    );
    const rich = parts.filter(
      (part): part is Extract<RichPartItem, { kind: "rich" }> => part.kind === "rich",
    );
    expect(rich.map((part) => part.blockIndex)).toEqual([0, 1]);
    expect(rich[1].root.root.type).toBe("MediaCollection");
  });
});

describe("parseRichParts · enabled=false 可读降级（契约 §6.3/§7.3）", () => {
  it("关闭总开关时删除协议行、给一行提示并保留其余正文", () => {
    const parts = parseRichParts(`前文\n${VALID_MEDIA}\n后文`, false);
    expect(countRichBlocks(parts)).toBe(0);
    expect(parts.some((part) => part.kind === "invalid")).toBe(false);
    const text = textOf(parts);
    expect(text).toContain("前文");
    expect(text).toContain("后文");
    expect(text).toContain(RICH_DEGRADED_HINT);
    expect(text).not.toContain(RICH_LINE_PREFIX);
    expect(text).not.toContain('"type":"MediaCollection"');
  });

  it("关闭态下非法协议行也只显示提示", () => {
    const text = textOf(parseRichParts(`前文\n${INVALID_VERSION}\n后文`, false));
    expect(text).toContain(RICH_DEGRADED_HINT);
    expect(text).not.toContain(RICH_LINE_PREFIX);
    expect(text).not.toContain('"specVersion":1');
  });

  it("关闭态下流式半包同样隐藏", () => {
    const parts = parseRichParts(`前文\n${HALF_LINE}`, false, true);
    expect(textOf(parts)).toContain("前文");
    expect(textOf(parts)).not.toContain(RICH_LINE_PREFIX);
  });
});

describe("parseRichParts · 换行与边界", () => {
  it("CRLF 与无尾换行都能正确分块", () => {
    const crlf = `前文\r\n${VALID_HEADING}\r\n后文`;
    const parts = parseRichParts(crlf, true);
    expect(countRichBlocks(parts)).toBe(1);
    expect(textOf(parts)).toContain("前文");
    expect(textOf(parts)).toContain("后文");

    const noTrailingNewline = `前文\n${VALID_HEADING}`;
    expect(countRichBlocks(parseRichParts(noTrailingNewline, true))).toBe(1);
  });

  it("无前缀内容走快速路径原样返回；空内容返回空文本段", () => {
    const plain = "只有普通 Markdown，没有协议行。";
    expect(parseRichParts(plain, true)).toEqual([{ kind: "text", text: plain }]);
    expect(parseRichParts("", false)).toEqual([{ kind: "text", text: "" }]);
  });

  it("仅一个协议块时 parts 只有 rich 段", () => {
    const parts = parseRichParts(VALID_MEDIA, true);
    expect(parts).toHaveLength(1);
    expect(parts[0].kind).toBe("rich");
  });
});

describe("parseRichPartsForMessage · 历史/流式缓存（契约 §5.1）", () => {
  const request = {
    messageId: "m-1",
    revisionId: "rev-7",
    content: `前文\n${VALID_MEDIA}\n后文`,
    enabled: true,
    streaming: false,
  };

  it("同一条消息同一 revision 命中缓存（引用相同）", () => {
    const first = parseRichPartsForMessage(request);
    const second = parseRichPartsForMessage(request);
    expect(second).toBe(first);
    expect(countRichBlocks(first)).toBe(1);
  });

  it("不同消息 id / revision / enabled 不复用结果", () => {
    const first = parseRichPartsForMessage(request);
    const otherMessage = parseRichPartsForMessage({ ...request, messageId: "m-2" });
    const otherRevision = parseRichPartsForMessage({ ...request, revisionId: "rev-8" });
    const disabled = parseRichPartsForMessage({ ...request, enabled: false });
    expect(otherMessage).not.toBe(first);
    expect(otherRevision).not.toBe(first);
    expect(countRichBlocks(otherMessage)).toBe(1);
    expect(countRichBlocks(otherRevision)).toBe(1);
    expect(countRichBlocks(disabled)).toBe(0);
    expect(textOf(disabled)).toContain(RICH_DEGRADED_HINT);
  });

  it("流式请求绕过 settled 缓存", () => {
    const first = parseRichPartsForMessage({ ...request, streaming: true });
    const second = parseRichPartsForMessage({ ...request, streaming: true });
    expect(first).not.toBe(second);
    expect(first).toEqual(second);
  });
});

it("逐字符切分协议前缀，围栏内保留原文", () => {
  for (let i = 1; i < RICH_LINE_PREFIX.length; i++) {
    const fragment = RICH_LINE_PREFIX.slice(0, i);
    expect(textOf(parseRichParts("前文\n" + fragment, true, true))).toBe("前文\n");
    expect(textOf(parseRichParts("~~~\n" + fragment, true, true))).toContain(fragment);
  }
  expect(textOf(parseRichParts(":::note", true, true))).toBe(":::note");
});

it("只接受明确声明的 v2 版本", () => {
  expect(isRichSpecVersion(2)).toBe(true);
  for (const version of [undefined, null, 1, 3]) {
    expect(isRichSpecVersion(version)).toBe(false);
  }
});
