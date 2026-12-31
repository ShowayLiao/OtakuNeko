import { describe, expect, it } from "vitest";

import {
  ECHOED_INVALID_FALLBACK,
  ECHOED_OMITTED_FALLBACK,
  ECHOED_SUMMARY_FALLBACK,
  hasProtocolLine,
  isDanglingRichMarker,
  isIncompleteProtocolLine,
  sanitizeAssistantProse,
} from "./protocolLine";

describe("protocolLine · 协议残片与历史摘要回显防护（Issue #125 item 5）", () => {
  it("识别孤立 ::: 与不完整协议前缀，保留 :::note", () => {
    expect(isDanglingRichMarker(":::")).toBe(true);
    expect(isDanglingRichMarker("::::  ")).toBe(true);
    expect(isDanglingRichMarker(":::note")).toBe(false);

    expect(isIncompleteProtocolLine(":::otaku-ui-v")).toBe(true);
    expect(isIncompleteProtocolLine(":::otaku-ui-v3")).toBe(true);
    expect(isIncompleteProtocolLine(':::otaku-ui-v3{"root":')).toBe(true);
    expect(isIncompleteProtocolLine(':::otaku-ui-v3 {"specVersion":3}')).toBe(false);

    expect(hasProtocolLine("正文\n:::\n后文", false)).toBe(true);
    expect(hasProtocolLine("正文\n:::otaku-ui-v3", false)).toBe(true);
    expect(hasProtocolLine("正文\n:::note\n后文", false)).toBe(false);
  });

  it("流式与刷新/历史回放均剥离 DSML 标签与块，保留围栏与缩进代码", () => {
    const raw = [
      "为你找到两部作品：",
      "</｜DSML｜function_calls>",
      "<｜DSML｜function_calls>",
      '<｜DSML｜invoke name="tmdb_search">',
      '<｜DSML｜parameter name="query">沙丘</｜DSML｜parameter>',
      "</｜DSML｜invoke>",
      "</｜DSML｜function_calls>",
      "</|DSML|function_calls>",
      "继续说明。",
      "```xml",
      "</｜DSML｜function_calls>",
      ":::",
      "```",
      "    </|DSML|invoke>",
    ].join("\n");

    for (const streaming of [true, false]) {
      const cleaned = sanitizeAssistantProse(raw, streaming);
      expect(cleaned).toContain("为你找到两部作品：");
      expect(cleaned).toContain("继续说明。");
      expect(cleaned).toContain("```xml\n</｜DSML｜function_calls>\n:::\n```");
      expect(cleaned).toContain("    </|DSML|invoke>");
      const outside = cleaned.split("```xml")[0];
      expect(outside).not.toContain("DSML");
      expect(outside).not.toContain("tmdb_search");
      expect(outside).not.toContain(":::");
    }
  });

  it("流式末尾不完整的 DSML 前缀与未闭合协议行不会泄漏", () => {
    expect(sanitizeAssistantProse("正常内容\n<｜DSML", true)).toBe("正常内容");
    expect(sanitizeAssistantProse("正常内容\n</|DS", true)).toBe("正常内容");
    expect(sanitizeAssistantProse("正常内容\n:::", true)).toBe("正常内容");
    expect(sanitizeAssistantProse("正常内容\n:::otaku-ui-v3", true)).toBe("正常内容");
    expect(sanitizeAssistantProse('正常内容\n:::otaku-ui-v3{"root":', false)).toBe("正常内容");
    expect(sanitizeAssistantProse("正常内容\n:::note", false)).toBe("正常内容\n:::note");
  });

  it("回显的内部 [富内容：…] 摘要行替换为可读说明，不泄露内部标记", () => {
    const raw = [
      "以下是切换后的结果：",
      "[富内容：MediaCollection《科幻推荐》(2)：黑客帝国/tmdb:603]",
      "[富内容：MediaDetail：沙丘/tmdb:438631]",
      "[富内容：无效块]",
      "[富内容：另有 2 个块因摘要预算省略]",
    ].join("\n");

    const cleaned = sanitizeAssistantProse(raw, false);
    expect(cleaned).toContain("以下是切换后的结果：");
    expect(cleaned).toContain(ECHOED_SUMMARY_FALLBACK);
    expect(cleaned).toContain(ECHOED_INVALID_FALLBACK);
    expect(cleaned).toContain(ECHOED_OMITTED_FALLBACK);
    expect(cleaned).not.toContain("[富内容：");
    expect(cleaned).not.toContain("MediaCollection");
    expect(cleaned).not.toContain("MediaDetail");
  });
});
