import { createElement } from "react";
import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MediaExternalLinks } from "@/components/media/MediaExternalLinks";
import type { MediaDisplayModel } from "@/services/media/displayModel";
import {
  DEFAULT_EXTERNAL_LINKS,
  EXTERNAL_LINKS_SCHEMA_VERSION,
  EXTERNAL_LINKS_STORAGE_KEY,
  EXTERNAL_LINK_PREVIEW_CONTEXT,
  createDefaultExternalLinks,
  createDefaultExternalLinksState,
  normalizeExternalLinksState,
  previewExternalLink,
  readExternalLinks,
  resolveExternalLinks,
  useExternalLinks,
  validateExternalLinkTemplate,
  writeExternalLinks,
} from "@/services/media/externalLinks";
import type {
  ExternalLinkContext,
  ExternalLinkDefinition,
} from "@/services/media/externalLinkTypes";

/* ------------------------------------------------------------------ */
/* Fixtures                                                            */
/* ------------------------------------------------------------------ */

function context(overrides: Partial<ExternalLinkContext> = {}): ExternalLinkContext {
  return {
    mediaId: "media-1",
    mediaType: "anime",
    title: "孤独摇滚！",
    titleOriginal: "ぼっち・ざ・ろっく！",
    titleLocalized: "孤独摇滚！",
    titleEnglish: "Bocchi the Rock!",
    year: 2022,
    externalIds: { bangumi: "401942", tmdb: "12345" },
    ...overrides,
  };
}

function definition(
  overrides: Partial<ExternalLinkDefinition> = {},
): ExternalLinkDefinition {
  return {
    id: "test:link",
    name: "测试平台",
    mediaTypes: [],
    enabled: true,
    pinned: false,
    order: 10,
    urlTemplate: "https://example.com/search?q={title}",
    mode: "search",
    ...overrides,
  };
}

function mediaModel(overrides: Partial<MediaDisplayModel> = {}): MediaDisplayModel {
  return {
    mediaId: "media-1",
    mediaType: "anime",
    entityKind: "work",
    title: {
      display: "孤独摇滚！",
      original: "ぼっち・ざ・ろっく！",
      localized: "孤独摇滚！",
      english: "Bocchi the Rock!",
    },
    coverUrl: null,
    releaseYear: 2022,
    externalIds: { bangumi: "401942" },
    communityRating: null,
    collection: null,
    metadata: {
      summary: null,
      genres: [],
      platforms: [],
      episodeCount: null,
      volumeCount: null,
      releaseDate: null,
      runtimeMinutes: null,
      rank: null,
    },
    detailLoaded: false,
    ...overrides,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

/* ------------------------------------------------------------------ */
/* Built-in registry                                                   */
/* ------------------------------------------------------------------ */

describe("DEFAULT_EXTERNAL_LINKS", () => {
  it("只默认启用哔哩哔哩与 Bangumi，其余平台默认禁用", () => {
    const enabled = DEFAULT_EXTERNAL_LINKS.filter((link) => link.enabled);
    expect(enabled.map((link) => link.id)).toEqual([
      "builtin:bilibili",
      "builtin:bangumi",
    ]);
    expect(DEFAULT_EXTERNAL_LINKS).toHaveLength(10);
  });

  it("只有哔哩哔哩默认置顶（海报悬浮层）", () => {
    const pinned = DEFAULT_EXTERNAL_LINKS.filter((link) => link.pinned);
    expect(pinned.map((link) => link.id)).toEqual(["builtin:bilibili"]);
  });

  it("内置平台 id 唯一、order 递增、模板全部通过校验", () => {
    const ids = DEFAULT_EXTERNAL_LINKS.map((link) => link.id);
    expect(new Set(ids).size).toBe(ids.length);
    const orders = DEFAULT_EXTERNAL_LINKS.map((link) => link.order);
    expect(orders).toEqual([...orders].sort((a, b) => a - b));
    for (const link of DEFAULT_EXTERNAL_LINKS) {
      expect(validateExternalLinkTemplate(link.urlTemplate)).toEqual({
        ok: true,
        error: null,
      });
      if (link.searchUrlTemplate) {
        expect(validateExternalLinkTemplate(link.searchUrlTemplate).ok).toBe(true);
      }
    }
  });

  it("工厂函数每次返回独立数组，修改默认列表不会污染内置定义", () => {
    const first = createDefaultExternalLinks();
    first[0].enabled = false;
    expect(createDefaultExternalLinks()[0].enabled).toBe(true);
  });
});

/* ------------------------------------------------------------------ */
/* Template validation                                                 */
/* ------------------------------------------------------------------ */

describe("validateExternalLinkTemplate", () => {
  it("接受 https 模板与白名单变量", () => {
    expect(
      validateExternalLinkTemplate("https://bgm.tv/subject/{bangumi_id}").ok,
    ).toBe(true);
    expect(
      validateExternalLinkTemplate("https://example.com/?q={title}&y={year}").ok,
    ).toBe(true);
  });

  it("拒绝 http 以及非 http(s) 协议", () => {
    for (const template of [
      "http://example.com/?q={title}",
      "javascript:alert(1)",
      "data:text/html,{title}",
      "ftp://example.com/{title}",
      "//example.com/?q={title}",
      "/search?q={title}",
    ]) {
      const result = validateExternalLinkTemplate(template);
      expect(result.ok, template).toBe(false);
      expect(result.error).toBeTruthy();
    }
  });

  it("拒绝非白名单变量", () => {
    const result = validateExternalLinkTemplate("https://example.com/{unknown_var}");
    expect(result.ok).toBe(false);
    expect(result.error).toContain("unknown_var");
  });

  it("拒绝出现在主机部分的变量（防止改变域名）", () => {
    expect(validateExternalLinkTemplate("https://{title}.evil.example/").ok).toBe(false);
    expect(validateExternalLinkTemplate("https://evil.example@{title}.example/").ok).toBe(
      false,
    );
  });

  it("拒绝带凭据的 URL", () => {
    expect(
      validateExternalLinkTemplate("https://user:pass@example.com/{title}").ok,
    ).toBe(false);
  });

  it("拒绝空白、控制字符与未闭合占位符", () => {
    expect(validateExternalLinkTemplate("https://example.com/ {title}").ok).toBe(false);
    expect(validateExternalLinkTemplate("https://example.com/{title").ok).toBe(false);
    expect(validateExternalLinkTemplate("https://example.com/}}").ok).toBe(false);
    expect(validateExternalLinkTemplate("   ").ok).toBe(false);
  });

  it("拒绝把 {website} 与其他内容拼接", () => {
    expect(validateExternalLinkTemplate("{website}").ok).toBe(true);
    expect(validateExternalLinkTemplate("{website}/path").ok).toBe(false);
    expect(validateExternalLinkTemplate("https://example.com/{website}").ok).toBe(false);
  });
});

/* ------------------------------------------------------------------ */
/* Resolution                                                          */
/* ------------------------------------------------------------------ */

describe("resolveExternalLinks", () => {
  it("按 enabled → mediaTypes → order 过滤并保持稳定顺序", () => {
    const links = resolveExternalLinks(context(), [
      definition({ id: "a", order: 30, urlTemplate: "https://a.example/{title}" }),
      definition({ id: "b", order: 10, urlTemplate: "https://b.example/{title}" }),
      definition({
        id: "disabled",
        order: 5,
        enabled: false,
        urlTemplate: "https://disabled.example/{title}",
      }),
      definition({
        id: "wrong-type",
        order: 7,
        mediaTypes: ["game"],
        urlTemplate: "https://game.example/{title}",
      }),
      definition({ id: "c", order: 20, urlTemplate: "https://c.example/{title}" }),
    ]);

    expect(links.map((link) => link.id)).toEqual(["b", "c", "a"]);
  });

  it("空 mediaTypes 表示适用于全部类型", () => {
    const links = resolveExternalLinks(context({ mediaType: "music" }), [
      definition({ id: "all", mediaTypes: [] }),
    ]);
    expect(links).toHaveLength(1);
  });

  it("对标题做 URL 编码，斜杠和 & 不会破坏链接结构", () => {
    const links = resolveExternalLinks(
      context({ title: "A&B / 孤独 摇滚" }),
      [definition({ urlTemplate: "https://example.com/search?q={title}" })],
    );
    expect(links).toHaveLength(1);
    expect(links[0].href).toBe(
      "https://example.com/search?q=A%26B%20%2F%20%E5%AD%A4%E7%8B%AC%20%E6%91%87%E6%BB%9A",
    );
  });

  it("标题无法改变协议或主机（变量值始终被编码）", () => {
    const links = resolveExternalLinks(
      context({ title: "https://evil.example/steal" }),
      [definition({ urlTemplate: "https://good.example/?q={title}" })],
    );
    expect(links).toHaveLength(1);
    const url = new URL(links[0].href);
    expect(url.origin).toBe("https://good.example");
    expect(url.searchParams.get("q")).toBe("https://evil.example/steal");
  });

  it("缺少必需变量时不生成链接", () => {
    const links = resolveExternalLinks(
      context({ title: "", titleOriginal: null, titleLocalized: null, titleEnglish: null }),
      [definition({ urlTemplate: "https://example.com/?q={title}" })],
    );
    expect(links).toEqual([]);
  });

  it("存储了非法模板的条目在解析阶段被跳过", () => {
    const links = resolveExternalLinks(context(), [
      definition({ id: "http", urlTemplate: "http://evil.example/?q={title}" }),
      definition({ id: "js", urlTemplate: "javascript:alert({title})" }),
      definition({ id: "unknown", urlTemplate: "https://evil.example/{nope}" }),
      definition({ id: "ok", urlTemplate: "https://example.com/?q={title}" }),
    ]);
    expect(links.map((link) => link.id)).toEqual(["ok"]);
  });

  it("内部 id 变量使用 externalIds 的原值", () => {
    const links = resolveExternalLinks(context(), [
      definition({
        id: "tmdb",
        mode: "direct",
        urlTemplate: "https://www.themoviedb.org/movie/{tmdb_id}",
      }),
      definition({
        id: "bgm",
        mode: "direct",
        urlTemplate: "https://bgm.tv/subject/{bangumi_id}",
      }),
    ]);
    expect(links.find((link) => link.id === "tmdb")?.href).toBe(
      "https://www.themoviedb.org/movie/12345",
    );
    expect(links.find((link) => link.id === "bgm")?.href).toBe(
      "https://bgm.tv/subject/401942",
    );
  });
});

describe("Bangumi 直达与降级", () => {
  const bangumiDefinition = DEFAULT_EXTERNAL_LINKS.find(
    (link) => link.id === "builtin:bangumi",
  )!;

  it("有 bangumi_id 时生成直达作品页", () => {
    const links = resolveExternalLinks(context(), [bangumiDefinition]);
    expect(links).toHaveLength(1);
    expect(links[0].mode).toBe("direct");
    expect(links[0].href).toBe("https://bgm.tv/subject/401942");
  });

  it("缺少 bangumi_id 时降级为明确的搜索链接，而不是伪造直达", () => {
    const links = resolveExternalLinks(
      context({ externalIds: {} }),
      [bangumiDefinition],
    );
    expect(links).toHaveLength(1);
    expect(links[0].mode).toBe("search");
    expect(links[0].href).toBe(
      "https://bgm.tv/subject_search/%E5%AD%A4%E7%8B%AC%E6%91%87%E6%BB%9A%EF%BC%81",
    );
    expect(links[0].href).not.toContain("/subject/undefined");
  });

  it("既无 bangumi_id 也无标题时不生成链接", () => {
    const links = resolveExternalLinks(
      context({
        title: "",
        titleOriginal: null,
        titleLocalized: null,
        titleEnglish: null,
        externalIds: {},
      }),
      [bangumiDefinition],
    );
    expect(links).toEqual([]);
  });
});

describe("官方网站变量 {website}", () => {
  // 内置官网链接默认禁用（是否可用取决于作品是否带官网地址），测试中显式启用。
  const official: ExternalLinkDefinition = {
    ...DEFAULT_EXTERNAL_LINKS.find((link) => link.id === "builtin:official")!,
    enabled: true,
  };

  it("只接受无凭据的 https 官网地址", () => {
    expect(
      resolveExternalLinks(
        context({ externalIds: { website: "https://bocchi.rocks/" } }),
        [official],
      )[0]?.href,
    ).toBe("https://bocchi.rocks/");
    expect(
      resolveExternalLinks(
        context({ externalIds: { website: "http://insecure.example/" } }),
        [official],
      ),
    ).toEqual([]);
    expect(
      resolveExternalLinks(
        context({ externalIds: { website: "javascript:alert(1)" } }),
        [official],
      ),
    ).toEqual([]);
  });

  it("缺少官网地址时不生成链接", () => {
    expect(resolveExternalLinks(context(), [official])).toEqual([]);
  });
});

describe("previewExternalLink", () => {
  it("忽略 enabled 与 mediaTypes，仅校验模板与变量", () => {
    const preview = previewExternalLink(
      definition({ enabled: false, mediaTypes: ["game"] }),
      EXTERNAL_LINK_PREVIEW_CONTEXT,
    );
    expect(preview?.href).toContain("https://example.com/search?q=");
  });

  it("模板非法或缺变量时返回 null", () => {
    expect(previewExternalLink(definition({ urlTemplate: "http://evil" }), context())).toBeNull();
    expect(
      previewExternalLink(
        definition({ urlTemplate: "https://example.com/{tmdb_id}" }),
        context({ externalIds: {} }),
      ),
    ).toBeNull();
  });
});

/* ------------------------------------------------------------------ */
/* Persistence                                                         */
/* ------------------------------------------------------------------ */

describe("localStorage 持久化", () => {
  it("无存储值或 JSON 损坏时回退默认配置", () => {
    expect(readExternalLinks().state.links).toHaveLength(10);

    window.localStorage.setItem(EXTERNAL_LINKS_STORAGE_KEY, "{not-json");
    const corrupt = readExternalLinks();
    expect(corrupt.state.links).toHaveLength(10);
    expect(corrupt.error).toBeTruthy();
  });

  it("版本不匹配的存储值回退默认配置", () => {
    window.localStorage.setItem(
      EXTERNAL_LINKS_STORAGE_KEY,
      JSON.stringify({ schemaVersion: 999, links: [] }),
    );
    expect(readExternalLinks().state.links).toHaveLength(10);
  });

  it("写入后可原样读回，并使用版本化 key", () => {
    const state = createDefaultExternalLinksState();
    state.links = [{ ...definition({ id: "custom:1", name: "自定义" }) }];

    expect(writeExternalLinks(state).ok).toBe(true);
    expect(EXTERNAL_LINKS_STORAGE_KEY).toBe("otakuneko.external-links.v1");

    const stored = JSON.parse(window.localStorage.getItem(EXTERNAL_LINKS_STORAGE_KEY)!);
    expect(stored.schemaVersion).toBe(EXTERNAL_LINKS_SCHEMA_VERSION);
    expect(stored.links).toHaveLength(1);

    const read = readExternalLinks();
    expect(read.error).toBeNull();
    expect(read.state.links[0].id).toBe("custom:1");
  });

  it("空数组是有效状态（用户删除了全部链接）", () => {
    writeExternalLinks({ schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION, links: [] });
    expect(readExternalLinks().state.links).toEqual([]);
  });

  it("normalize 丢弃非法条目、去重 id 并过滤未知媒体类型", () => {
    const state = normalizeExternalLinksState({
      schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION,
      links: [
        { id: "custom:1", name: "A", mediaTypes: ["anime", "unknown"], enabled: true },
        { id: "custom:1", name: "重复", mediaTypes: [], enabled: true },
        { id: "", name: "无 id" },
        { name: "无 id 2" },
      ],
    });
    expect(state.links).toHaveLength(1);
    expect(state.links[0].mediaTypes).toEqual(["anime"]);
    expect(state.links[0].enabled).toBe(true);
  });
});

/* ------------------------------------------------------------------ */
/* Hook                                                                */
/* ------------------------------------------------------------------ */

describe("useExternalLinks", () => {
  it("默认读取内置配置，并能切换启用状态并持久化", () => {
    const { result } = renderHook(() => useExternalLinks());
    expect(result.current.links).toHaveLength(10);
    expect(
      result.current.links.find((link) => link.id === "builtin:bilibili")?.enabled,
    ).toBe(true);

    act(() => {
      result.current.toggle("builtin:bilibili", false);
    });

    expect(
      result.current.links.find((link) => link.id === "builtin:bilibili")?.enabled,
    ).toBe(false);
    const stored = JSON.parse(window.localStorage.getItem(EXTERNAL_LINKS_STORAGE_KEY)!);
    expect(
      stored.links.find((link: ExternalLinkDefinition) => link.id === "builtin:bilibili")
        .enabled,
    ).toBe(false);
  });

  it("新增自定义平台会追加到最后并持久化", () => {
    const { result } = renderHook(() => useExternalLinks());

    let mutation = { ok: false, error: null as string | null };
    act(() => {
      mutation = result.current.add({
        name: "自定义搜索",
        mediaTypes: ["anime"],
        mode: "search",
        urlTemplate: "https://example.org/?q={title}",
      });
    });

    expect(mutation.ok).toBe(true);
    expect(result.current.links).toHaveLength(11);
    const added = result.current.links.at(-1)!;
    expect(added.name).toBe("自定义搜索");
    expect(added.enabled).toBe(true);
    expect(added.order).toBeGreaterThan(
      Math.max(...DEFAULT_EXTERNAL_LINKS.map((link) => link.order)),
    );
  });

  it("非法模板会被拒绝且不写入存储", () => {
    const { result } = renderHook(() => useExternalLinks());

    let mutation = { ok: false, error: null as string | null };
    act(() => {
      mutation = result.current.add({
        name: "危险平台",
        mediaTypes: [],
        mode: "search",
        urlTemplate: "http://evil.example/{title}",
      });
    });

    expect(mutation.ok).toBe(false);
    expect(mutation.error).toBeTruthy();
    expect(result.current.links).toHaveLength(10);
    expect(window.localStorage.getItem(EXTERNAL_LINKS_STORAGE_KEY)).toBeNull();
  });

  it("编辑模板、删除自定义平台与恢复默认", () => {
    const { result } = renderHook(() => useExternalLinks());

    act(() => {
      result.current.add({
        name: "自定义搜索",
        mediaTypes: [],
        mode: "search",
        urlTemplate: "https://example.org/?q={title}",
      });
    });
    const customId = result.current.links.at(-1)!.id;

    act(() => {
      result.current.update(customId, {
        name: "改名平台",
        urlTemplate: "https://example.org/find?query={title}",
      });
    });
    const updated = result.current.links.find((link) => link.id === customId)!;
    expect(updated.name).toBe("改名平台");
    expect(updated.urlTemplate).toBe("https://example.org/find?query={title}");

    act(() => {
      result.current.remove(customId);
    });
    expect(result.current.links).toHaveLength(10);

    act(() => {
      result.current.toggle("builtin:anilist", true);
    });
    expect(
      result.current.links.find((link) => link.id === "builtin:anilist")?.enabled,
    ).toBe(true);

    act(() => {
      result.current.resetDefaults();
    });
    expect(result.current.links).toHaveLength(10);
    expect(
      result.current.links.find((link) => link.id === "builtin:anilist")?.enabled,
    ).toBe(false);
    expect(window.localStorage.getItem(EXTERNAL_LINKS_STORAGE_KEY)).toBeNull();
  });

  it("reorder 按给定 id 顺序重排 order", () => {
    const { result } = renderHook(() => useExternalLinks());

    act(() => {
      result.current.reorder(["builtin:bangumi", "builtin:bilibili"]);
    });

    const sorted = [...result.current.links].sort((a, b) => a.order - b.order);
    expect(sorted.slice(0, 2).map((link) => link.id)).toEqual([
      "builtin:bangumi",
      "builtin:bilibili",
    ]);
    expect(sorted[0].order).toBe(10);
    expect(sorted[1].order).toBe(20);
  });

  it("resolved() 使用当前配置解析作品链接", () => {
    const { result } = renderHook(() => useExternalLinks());

    const links = result.current.resolved(context());
    expect(links.map((link) => link.id)).toEqual([
      "builtin:bilibili",
      "builtin:bangumi",
    ]);

    act(() => {
      result.current.toggle("builtin:bilibili", false);
    });
    expect(result.current.resolved(context()).map((link) => link.id)).toEqual([
      "builtin:bangumi",
    ]);
  });
});

/* ------------------------------------------------------------------ */
/* Component                                                           */
/* ------------------------------------------------------------------ */

describe("MediaExternalLinks", () => {
  it("渲染默认启用的链接并在新标签页打开", () => {
    render(createElement(MediaExternalLinks, { media: mediaModel() }));

    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link.getAttribute("target")).toBe("_blank");
      expect(link.getAttribute("rel")).toBe("noopener noreferrer");
      expect(link.getAttribute("href")?.startsWith("https://")).toBe(true);
    }
  });

  it("limit 限制渲染数量", () => {
    render(createElement(MediaExternalLinks, { media: mediaModel(), limit: 1 }));
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("无可用链接时渲染 null", () => {
    const disabled = createDefaultExternalLinks().map((link) => ({
      ...link,
      enabled: false,
    }));
    writeExternalLinks({
      schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION,
      links: disabled,
    });

    const { container } = render(
      createElement(MediaExternalLinks, { media: mediaModel() }),
    );
    expect(container.querySelector("[data-testid='media-external-links']")).toBeNull();
  });

  it("点击链接不会冒泡到作品卡片", () => {
    const onCardClick = vi.fn();
    const preventNavigation = (event: Event) => event.preventDefault();
    window.addEventListener("click", preventNavigation, true);

    render(
      createElement(
        "div",
        { onClick: onCardClick },
        createElement(MediaExternalLinks, { media: mediaModel() }),
      ),
    );
    fireEvent.click(screen.getAllByRole("link")[0]);
    window.removeEventListener("click", preventNavigation, true);

    expect(onCardClick).not.toHaveBeenCalled();
  });

  it("compact 模式显示短标签", () => {
    render(
      createElement(MediaExternalLinks, { media: mediaModel(), compact: true }),
    );
    expect(screen.getByTestId("media-external-link-builtin:bilibili").textContent).toBe("B站");
  });
});
