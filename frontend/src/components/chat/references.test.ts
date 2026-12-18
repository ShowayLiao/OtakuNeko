import { describe, expect, it } from "vitest";

import {
  composerReferenceView,
  historyReferenceViews,
  mediaReferenceFromChatReference,
  mediaReferenceFromSearchItem,
  quoteReferenceFromSelection,
  quoteSourceLabel,
  referenceDisplayOf,
  referenceTargetKey,
  toAgentReferences,
  type ComposerReference,
} from "./references";

const localMedia: ComposerReference = {
  id: "ref-local",
  type: "media",
  target: { kind: "local", media_id: "42" },
  title: "本地作品",
  subtitle: "动画",
  cover: "/cover-local.jpg",
};

describe("references model", () => {
  it("strips client-only display fields before submitting", () => {
    const annotated: ComposerReference = {
      ...localMedia,
      annotation: "喜欢这部",
      sourceLabel: "引用自你的消息",
    };

    const [plain, commented] = toAgentReferences([localMedia, annotated]);

    expect(plain).toEqual({
      id: "ref-local",
      type: "media",
      target: { kind: "local", media_id: "42" },
    });
    expect(plain).not.toHaveProperty("title");
    expect(plain).not.toHaveProperty("cover");
    expect(plain).not.toHaveProperty("sourceLabel");
    expect(commented?.annotation).toBe("喜欢这部");
  });

  it("keeps blank comments out of the submitted reference", () => {
    const [plain] = toAgentReferences([{ ...localMedia, annotation: "" }]);

    expect(plain).not.toHaveProperty("annotation");
  });

  it("uses the local media id first and falls back to the external triple", () => {
    const fromSearch = mediaReferenceFromSearchItem({
      id: "anime-1",
      sourceId: "legacy-1",
      title: "千与千寻",
      cover: "",
      score: 0,
      tags: [],
      hasCollection: false,
      source: "internal",
      catalogItem: {
        media_id: "media-9",
        entity_kind: "anime",
        title: "千与千寻",
      } as never,
    });
    expect(fromSearch.target).toEqual({ kind: "local", media_id: "media-9" });
    // 空封面不进入显示字段，避免渲染出破图。
    expect(fromSearch.cover).toBeUndefined();

    const fromSearchWithCover = mediaReferenceFromSearchItem({
      id: "anime-2",
      sourceId: "legacy-2",
      title: "龙猫",
      cover: "/covers/totoro.jpg",
      score: 0,
      tags: [],
      hasCollection: false,
      source: "internal",
      catalogItem: {
        media_id: "media-10",
        entity_kind: "anime",
        title: "龙猫",
      } as never,
    });
    expect(fromSearchWithCover.cover).toBe("/covers/totoro.jpg");

    const external = mediaReferenceFromChatReference({
      id: "bangumi-1",
      title: "外部作品",
      cover: "",
      score: 0,
      tags: [],
      hasCollection: false,
      source: "media-library",
      sourceId: "bangumi-1",
      entityType: "anime",
      provider: "bangumi",
      externalId: "123",
    });
    expect(external.target).toEqual({
      kind: "external",
      provider: "bangumi",
      entity_type: "anime",
      external_id: "123",
    });

    const local = mediaReferenceFromChatReference({
      id: "local-1",
      title: "本地作品",
      cover: "",
      score: 0,
      tags: [],
      hasCollection: false,
      source: "media-library",
      sourceId: "local-1",
      entityType: "anime",
    });
    expect(local.target).toEqual({ kind: "local", media_id: "local-1" });

    // 作品卡片桥接的真实封面同样保留。
    const withCover = mediaReferenceFromChatReference({
      id: "local-2",
      title: "有封面的作品",
      cover: "/covers/chat-cover.jpg",
      score: 0,
      tags: [],
      hasCollection: false,
      source: "media-library",
      sourceId: "local-2",
      entityType: "anime",
    });
    expect(withCover.cover).toBe("/covers/chat-cover.jpg");
  });

  it("keys repeated targets canonically for search-entry dedupe", () => {
    const first = referenceTargetKey(localMedia);
    const second = referenceTargetKey({
      type: "media",
      target: { media_id: "42", kind: "local" } as never,
    });

    expect(first).toBe(second);
  });

  it("builds a display snapshot for optimistic messages", () => {
    expect(referenceDisplayOf({ ...localMedia, annotation: "x" })).toEqual({
      reference_id: "ref-local",
      type: "media",
      available: true,
      title: "本地作品",
      subtitle: "动画",
      cover_url: "/cover-local.jpg",
    });

    // 没有副标题/封面时仍显式给出 null，骨架与历史快照一致。
    expect(
      referenceDisplayOf({
        id: "ref-plain",
        type: "media",
        target: { kind: "local", media_id: "5" },
        title: "普通作品",
      }),
    ).toEqual({
      reference_id: "ref-plain",
      type: "media",
      available: true,
      title: "普通作品",
      subtitle: null,
      cover_url: null,
    });
  });

  it("projects composer display hints into the shared view", () => {
    const media = composerReferenceView({ ...localMedia, annotation: "喜欢这部" });
    expect(media.coverUrl).toBe("/cover-local.jpg");
    expect(media.annotation).toBe("喜欢这部");

    const quote = composerReferenceView({
      id: "ref-quote-display",
      type: "quote",
      target: {
        message_id: "entry-1",
        revision_id: "rev-1",
        selected_text: "第一句。",
        range: { start: 0, end: 4 },
      },
      sourceLabel: "引用自你的消息",
    });
    expect(quote.quoteText).toBe("第一句。");
    expect(quote.sourceLabel).toBe("引用自你的消息");
  });

  it("labels quote sources by the quoted author role", () => {
    expect(quoteSourceLabel("user")).toBe("引用自你的消息");
    expect(quoteSourceLabel("assistant")).toBe("引用自 AI 的回复");
    expect(quoteSourceLabel()).toBe("引用自 AI 的回复");
  });

  it("recovers annotation, cover, quote text and source label for history references", () => {
    const views = historyReferenceViews(
      [
        {
          reference_id: "ref-media",
          type: "media",
          available: true,
          title: "千与千寻",
          subtitle: "2001 · 剧场版",
          cover_url: "/covers/spirited-away.jpg",
        },
        {
          reference_id: "ref-quote",
          type: "quote",
          available: true,
          title: "引用「第一句。」",
          cover_url: null,
        },
      ],
      [
        {
          id: "ref-media",
          type: "media",
          target: { kind: "local", media_id: "42" },
          annotation: "喜欢这部",
        },
        {
          id: "ref-quote",
          type: "quote",
          target: {
            message_id: "entry-1",
            revision_id: "rev-1",
            selected_text: "第一句。",
            range: { start: 0, end: 4 },
          },
        },
      ],
      new Map<string, "user" | "assistant">([["entry-1", "user"]]),
    );

    expect(views).toHaveLength(2);
    expect(views[0]).toMatchObject({
      id: "ref-media",
      type: "media",
      available: true,
      title: "千与千寻",
      annotation: "喜欢这部",
      coverUrl: "/covers/spirited-away.jpg",
    });
    expect(views[0]?.sourceLabel).toBeUndefined();
    expect(views[1]).toMatchObject({
      id: "ref-quote",
      type: "quote",
      // 引用卡片标题使用纯文本摘录，而不是 display.title。
      title: "第一句。",
      quoteText: "第一句。",
      sourceLabel: "引用自你的消息",
    });
    expect(views[1]?.annotation).toBeUndefined();
  });

  it("uses the quoted message author role for the source label", () => {
    const display = [
      {
        reference_id: "ref-quote",
        type: "quote" as const,
        available: true,
        title: "引用「AI 的回答」",
      },
    ];
    const references = [
      {
        id: "ref-quote",
        type: "quote" as const,
        target: {
          message_id: "entry-ai",
          revision_id: "rev-ai",
          selected_text: "AI 的回答",
          range: { start: 0, end: 6 },
        },
      },
    ];

    const fromAssistant = historyReferenceViews(
      display,
      references,
      new Map<string, "user" | "assistant">([["entry-ai", "assistant"]]),
    );
    expect(fromAssistant[0]?.sourceLabel).toBe("引用自 AI 的回复");

    // 角色缺失时按 AI 回复展示，不误标成用户自己的消息。
    expect(historyReferenceViews(display, references)[0]?.sourceLabel).toBe(
      "引用自 AI 的回复",
    );
  });

  it("does not leak quote text for an unavailable historical source", () => {
    const views = historyReferenceViews(
      [
        {
          reference_id: "ref-local",
          type: "media",
          available: false,
          title: null,
          unavailable_reason: "源媒体已删除",
        },
      ],
      [localMedia],
    );

    expect(views).toHaveLength(1);
    expect(views[0]).toMatchObject({
      id: "ref-local",
      available: false,
      unavailableReason: "源媒体已删除",
    });
    expect(views[0]?.quoteText).toBeUndefined();
  });

  it("converts a Chinese selection to a half-open code point range", () => {
    const content = "第一句。第二句！第三句？";
    const selectedText = "第二句";
    const quote = quoteReferenceFromSelection({
      messageId: "entry-1",
      revisionId: "rev-1",
      content,
      selectedText,
      occurrence: 0,
    });

    expect(quote).not.toBeNull();
    expect(quote?.target).toEqual({
      message_id: "entry-1",
      revision_id: "rev-1",
      selected_text: "第二句",
      range: {
        start: Array.from(content.slice(0, content.indexOf(selectedText))).length,
        end:
          Array.from(content.slice(0, content.indexOf(selectedText))).length +
          Array.from(selectedText).length,
      },
    });
  });

  it("counts code points for emoji and repeated sentences", () => {
    const content = "看过🎬千与千寻。又说千与千寻。";
    const quote = quoteReferenceFromSelection({
      messageId: "entry-2",
      revisionId: "rev-2",
      content,
      selectedText: "千与千寻",
      occurrence: 1,
    });

    const secondIndex = content.lastIndexOf("千与千寻");
    expect(quote?.target).toMatchObject({
      selected_text: "千与千寻",
      range: {
        start: Array.from(content.slice(0, secondIndex)).length,
        end: Array.from(content.slice(0, secondIndex)).length + 4,
      },
    });
  });

  it("refuses selections that cannot map back to the original text", () => {
    const base = {
      messageId: "entry-3",
      revisionId: "rev-3",
      content: "正文",
    };

    expect(
      quoteReferenceFromSelection({
        ...base,
        selectedText: "不存在的片段",
        occurrence: 0,
      }),
    ).toBeNull();
    expect(
      quoteReferenceFromSelection({
        ...base,
        selectedText: "   ",
        occurrence: 0,
      }),
    ).toBeNull();
    expect(
      quoteReferenceFromSelection({
        ...base,
        selectedText: "x".repeat(2049),
        occurrence: 0,
      }),
    ).toBeNull();
  });

  it("maps a selection crossing Markdown emphasis markers to the raw slice", () => {
    const content = "这是**重要**的结论，请记住。";
    const renderedText = "这是重要的结论，请记住。";
    const selectedText = "重要的结论";
    const quote = quoteReferenceFromSelection({
      messageId: "entry-bold",
      revisionId: "rev-bold",
      content,
      selectedText,
      occurrence: 0,
      renderedText,
      renderedStart: renderedText.indexOf(selectedText),
    });

    expect(quote?.target).toMatchObject({
      message_id: "entry-bold",
      revision_id: "rev-bold",
      selected_text: "重要**的结论",
      range: { start: 4, end: 11 },
    });
    expect(quote?.title).toBe("重要的结论");
  });

  it("maps a selection that spans a Markdown hard line break", () => {
    const content = "第一行  \n第二行";
    const renderedText = "第一行第二行";
    const quote = quoteReferenceFromSelection({
      messageId: "entry-break",
      revisionId: "rev-break",
      content,
      selectedText: "第一行第二行",
      occurrence: 0,
      renderedText,
      renderedStart: 0,
    });

    expect(quote?.target).toMatchObject({ selected_text: "第一行  \n第二行" });
  });

  it("maps a selection inside an ordered list item without the list number", () => {
    const content = "1. 第一项\n2. 第二项";
    const renderedText = "第一项第二项";
    const quote = quoteReferenceFromSelection({
      messageId: "entry-list",
      revisionId: "rev-list",
      content,
      selectedText: "第一项",
      occurrence: 0,
      renderedText,
      renderedStart: 0,
    });

    expect(quote?.target).toMatchObject({
      selected_text: "第一项",
      range: { start: 3, end: 6 },
    });
  });

  it("maps a selection inside a rendered recommendation paragraph with bold titles", () => {
    const content = [
      "**1. 夏目友人帐（2008，13 话，8.1 / 排名 200）**",
      "温柔治愈的妖怪故事。",
      "",
      "**3. 水星领航员 ARIA The ANIMATION（2005，13 话，8.2 / 排名 140）**",
      '治愈系里的"祖师爷"级作品，水都新威尼斯、贡多拉领航员的四季故事。系列第三季 ORIGINATION 高达 8.7 分、全站排名第 20，属于越看越好的类型。',
    ].join("\n");
    const selected =
      "系列第三季 ORIGINATION 高达 8.7 分、全站排名第 20，属于越看越好的类型。";
    // 渲染后的每个 Markdown 块之间没有换行，原文则含空行。
    const renderedText =
      "1. 夏目友人帐（2008，13 话，8.1 / 排名 200）温柔治愈的妖怪故事。" +
      "3. 水星领航员 ARIA The ANIMATION（2005，13 话，8.2 / 排名 140）" +
      '治愈系里的"祖师爷"级作品，水都新威尼斯、贡多拉领航员的四季故事。' +
      selected;
    const quote = quoteReferenceFromSelection({
      messageId: "entry-rec",
      revisionId: "rev-rec",
      content,
      selectedText: selected,
      occurrence: 0,
      renderedText,
      renderedStart: renderedText.length - selected.length,
    });

    const expectedStart = Array.from(
      content.slice(0, content.indexOf(selected)),
    ).length;

    expect(quote?.target).toMatchObject({
      selected_text: selected,
      range: {
        start: expectedStart,
        end: expectedStart + Array.from(selected).length,
      },
    });
  });

  it("maps a rendered selection with surrounding whitespace to the raw slice", () => {
    const content = "1. 第一项\n2. 第二项 第二项说明";
    const renderedText = "第一项第二项 第二项说明";
    const quote = quoteReferenceFromSelection({
      messageId: "entry-pad",
      revisionId: "rev-pad",
      content,
      selectedText: "  第二项 第二项说明\n",
      occurrence: 0,
      renderedText,
      renderedStart: renderedText.indexOf("第二项 第二项说明"),
    });

    const expectedStart = Array.from(
      content.slice(0, content.indexOf("第二项 第二项说明")),
    ).length;

    expect(quote?.target).toMatchObject({
      selected_text: "第二项 第二项说明",
      range: {
        start: expectedStart,
        end: expectedStart + Array.from("第二项 第二项说明").length,
      },
    });
  });

  it("still refuses rendered selections that have no source counterpart", () => {
    const quote = quoteReferenceFromSelection({
      messageId: "entry-miss",
      revisionId: "rev-miss",
      content: "正文内容",
      selectedText: "渲染后才有的文字",
      occurrence: 0,
      renderedText: "正文内容",
      renderedStart: 0,
    });

    expect(quote).toBeNull();
  });
});
