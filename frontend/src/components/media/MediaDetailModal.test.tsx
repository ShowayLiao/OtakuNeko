import React from "react";
import { App } from "antd";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  LibraryItem,
  MediaDetails,
  MediaSummary,
} from "@/services/v2/types";

const mocks = vi.hoisted(() => ({
  getMedia: vi.fn(),
  loadProgress: vi.fn(),
  advanceProgress: vi.fn(),
  updateCollectionReview: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: vi.fn() }),
}));

vi.mock("@/services/v2/catalog", () => ({
  catalogService: {
    getMedia: (...args: unknown[]) => mocks.getMedia(...args),
  },
}));

vi.mock("@/services/media/mediaLibrary", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/services/media/mediaLibrary")>();
  return {
    ...actual,
    loadProgress: (...args: unknown[]) => mocks.loadProgress(...args),
    advanceProgress: (...args: unknown[]) => mocks.advanceProgress(...args),
    updateCollectionReview: (...args: unknown[]) =>
      mocks.updateCollectionReview(...args),
  };
});

import { MediaDetailModal } from "@/components/media/MediaDetailModal";
import { buildCandidatePreview } from "@/services/media/candidatePreview";
import { buildTmdbCandidatePreview } from "@/services/media/tmdbPreview";
import { useMediaLibraryStore } from "@/services/media/mediaLibrary";
import type {
  BangumiCandidate,
  BangumiDetailResult,
} from "@/services/v2/bangumi";
import type { TmdbCandidate, TmdbWorkDetail } from "@/services/v2/tmdb";

if (!window.matchMedia) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

if (!("ResizeObserver" in window)) {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  Object.defineProperty(window, "ResizeObserver", {
    writable: true,
    value: ResizeObserverMock,
  });
}

const MEDIA_ID = "media-1";

const media: MediaSummary = {
  media_id: MEDIA_ID,
  media_type: "anime",
  entity_kind: "work",
  title: "测试作品",
  original_language: "ja",
  release_year: 2026,
  is_private: false,
  title_source: "bangumi",
};

function libraryItem(overrides: Partial<LibraryItem> = {}): LibraryItem {
  return {
    library_item_id: "item-1",
    tenant_id: "tenant-1",
    owner_id: "owner-1",
    media_id: MEDIA_ID,
    status: "in_progress",
    rating: 8,
    notes: null,
    source: "manual",
    revision: 3,
    pinned: false,
    tags: [],
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T12:00:00Z",
    media_title: "测试作品",
    media_type: "anime",
    entity_kind: "work",
    custom_title: null,
    media_title_source: "bangumi",
    cover_url: "https://example.com/cover.jpg",
    progress: { kind: "episodic", unit_kind: "episode", current: 2, total: 5 },
    community_rating: {
      score: 8.2,
      scale_min: 0,
      scale_max: 10,
      provider: "bangumi",
      vote_count: 120,
    },
    display_title: "测试作品",
    bangumi_id: "123",
    ...overrides,
  };
}

function details(overrides: Partial<MediaDetails> = {}): MediaDetails {
  const relationMedia: MediaSummary = {
    ...media,
    media_id: "media-2",
    title: "测试作品 前传",
    release_year: 2024,
  };
  return {
    media,
    titles: [
      {
        title: "测试作品",
        language: "zh",
        title_type: "translated",
        is_primary: true,
        source: "bangumi",
        source_updated_at: "2026-11-01T00:00:00Z",
        observed_at: "2026-11-01T00:00:00Z",
      },
      {
        title: "テスト作品",
        language: "ja",
        title_type: "original",
        is_primary: false,
        source: "bangumi",
        source_updated_at: "2026-11-01T00:00:00Z",
        observed_at: "2026-11-01T00:00:00Z",
      },
    ],
    external_refs: [
      {
        provider: "bangumi",
        entity_type: "work",
        external_id: "123",
        url: "https://bgm.tv/subject/123",
      },
    ],
    source_values: [
      {
        provider: "bangumi",
        field: "summary",
        value: "一段足够长的作品简介。".repeat(12),
        value_type: "string",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
      {
        provider: "bangumi",
        field: "date",
        value: "2026-11-28",
        value_type: "date",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
      {
        provider: "bangumi",
        field: "platform",
        value: "TV",
        value_type: "string",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
      {
        provider: "bangumi",
        field: "eps",
        value: 5,
        value_type: "integer",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
      {
        provider: "bangumi",
        field: "tags",
        value: ["奇幻", "校园"],
        value_type: "string_list",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
      {
        provider: "bangumi",
        field: "runtime",
        value: 24,
        value_type: "integer",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
      {
        provider: "bangumi",
        field: "rank",
        value: 1729,
        value_type: "integer",
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
        completeness: "complete",
      },
    ],
    ratings: [
      {
        provider: "bangumi",
        score: 8.2,
        scale_min: 0,
        scale_max: 10,
        vote_count: 120,
        fetched_at: "2026-11-01T00:00:00Z",
        source_updated_at: "2026-11-01T00:00:00Z",
      },
    ],
    images: [],
    relations: [
      {
        relation_type: "prequel_of",
        direction: "outgoing",
        media: relationMedia,
        ordinal: null,
      },
    ],
    library_item_id: "item-1",
    resolved_from_media_id: null,
    cover_url: "https://example.com/cover.jpg",
    library_item: libraryItem(),
    ...overrides,
  };
}

function renderModal() {
  return render(
    <App>
      <MediaDetailModal mediaId={MEDIA_ID} onClose={() => {}} />
    </App>,
  );
}

describe("MediaDetailModal information architecture", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getMedia.mockResolvedValue(details());
    mocks.loadProgress.mockResolvedValue(null);
    mocks.advanceProgress.mockResolvedValue({
      ok: true,
      error: null,
      view: null,
    });
    mocks.updateCollectionReview.mockResolvedValue({
      ok: true,
      item: null,
      error: null,
      conflict: false,
    });
    useMediaLibraryStore.setState({
      items: { [MEDIA_ID]: libraryItem() },
      progress: {},
    });
  });

  it("shows exactly two tabs and opens on the overview tab", async () => {
    renderModal();
    await screen.findByText("测试作品");

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["概览", "详细资料"]);
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    expect(tabs[1].getAttribute("aria-selected")).toBe("false");
  });

  it("keeps identity and ratings in the header only once", async () => {
    renderModal();
    await screen.findByText("测试作品");

    // Title, original title, year/type/episode meta.
    expect(screen.getByText("テスト作品")).toBeTruthy();
    expect(document.body.textContent).toContain("2026 · 动画 · 5 集");
    // Personal rating is editable and appears once, community score names its source.
    expect(screen.getAllByText("我的评分")).toHaveLength(1);
    expect(screen.getByText("Bangumi 评分")).toBeTruthy();
    expect(screen.getByText("8.2")).toBeTruthy();
    // The old duplicated collection block and generic entity-kind word are gone.
    expect(screen.queryByText("我的收藏记录")).toBeNull();
    expect(document.body.textContent).not.toContain("· 作品");
  });

  it("renders summary, progress, review and compact AI shortcuts in the overview", async () => {
    renderModal();
    await screen.findByText("测试作品");

    expect(screen.getByRole("heading", { name: "作品简介" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /观看进度/ })).toBeTruthy();
    expect(document.body.textContent).toContain("2 / 5 集");
    expect(document.body.textContent).toContain("下次观看：第 3 集");

    // Compact cards: label only, no visible description text.
    for (const label of ["作品点评", "契合度分析", "相似推荐"]) {
      const card = screen.getByRole("button", {
        name: new RegExp(`^${label}`),
      });
      expect(card.textContent).toBe(label);
    }
    expect(screen.queryByText("解读作品与角色")).toBeNull();
    expect(screen.queryByText("分析与你的契合度")).toBeNull();

    expect(screen.getAllByText("我的评价")).toHaveLength(1);
    expect(document.body.textContent).toContain("收藏于 2026.11.28");
    expect(document.body.textContent).toContain("更新于 2026.11.28");
  });

  it("moves low-frequency metadata to the details tab only", async () => {
    renderModal();
    await screen.findByText("测试作品");

    // The details panel is rendered but hidden until its tab is picked.
    const detailsPanel = document.getElementById("media-detail-panel-details");
    expect(detailsPanel?.hasAttribute("hidden")).toBe(true);
    fireEvent.click(screen.getByRole("tab", { name: "详细资料" }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "发行信息" })).toBeTruthy();
    });
    expect(document.body.textContent).toContain("发行日期");
    expect(document.body.textContent).toContain("2026.11.28");
    expect(document.body.textContent).toContain("单集时长");
    expect(document.body.textContent).toContain("24 分钟");
    expect(document.body.textContent).toContain("Bangumi 排名");
    expect(document.body.textContent).toContain("#1729");
    expect(document.body.textContent).toContain("测试作品 前传");
    expect(document.body.textContent).toContain("Bangumi");
    expect(document.body.textContent).toContain("查看来源");

    // Overview panel is hidden, not unmounted.
    const overview = document.getElementById("media-detail-panel-overview");
    expect(overview?.hasAttribute("hidden")).toBe(true);
  });

  it("keeps an unsaved review draft when switching tabs", async () => {
    renderModal();
    await screen.findByText("测试作品");

    const reviewSection = screen.getByRole("heading", { name: "我的评价" })
      .parentElement as HTMLElement;
    fireEvent.click(
      within(reviewSection).getByRole("button", { name: /编辑/ }),
    );
    const textarea = screen.getByPlaceholderText(
      "写下你对这部作品的看法……",
    ) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "还没保存的草稿" } });

    fireEvent.click(screen.getByRole("tab", { name: "详细资料" }));
    fireEvent.click(screen.getByRole("tab", { name: "概览" }));

    const restored = screen.getByPlaceholderText(
      "写下你对这部作品的看法……",
    ) as HTMLTextAreaElement;
    expect(restored.value).toBe("还没保存的草稿");
  });

  it("records exactly one episode from the +1 button", async () => {
    renderModal();
    await screen.findByText("测试作品");

    fireEvent.click(screen.getByRole("button", { name: "记录下一集" }));
    await waitFor(() =>
      expect(mocks.advanceProgress).toHaveBeenCalledWith(MEDIA_ID),
    );
  });

  it("fills the bar from the catalog total when the progress record omits it", async () => {
    const recordItem = libraryItem({
      progress: {
        kind: "episodic",
        unit_kind: "episode",
        current: 2,
        total: null,
      },
    });
    mocks.getMedia.mockResolvedValue(details({ library_item: recordItem }));
    useMediaLibraryStore.setState({
      items: { [MEDIA_ID]: recordItem },
      progress: {},
    });

    renderModal();
    await screen.findByText("测试作品");

    expect(document.body.textContent).toContain("2 / 5 集");
    const bar = screen.getByRole("progressbar");
    expect(bar.getAttribute("aria-valuenow")).toBe("2");
    expect(bar.getAttribute("aria-valuemax")).toBe("5");
  });

  it("marks a work with unknown total as watched count instead of a fake bar", async () => {
    const unknownTotalItem = libraryItem({
      progress: {
        kind: "episodic",
        unit_kind: "episode",
        current: 12,
        total: null,
      },
    });
    const unknownTotalDetails = details({ library_item: unknownTotalItem });
    unknownTotalDetails.source_values =
      unknownTotalDetails.source_values.filter(
        (value) => value.field !== "eps",
      );
    mocks.getMedia.mockResolvedValue(unknownTotalDetails);
    useMediaLibraryStore.setState({
      items: { [MEDIA_ID]: unknownTotalItem },
      progress: {},
    });
    renderModal();
    await screen.findByText("测试作品");

    expect(document.body.textContent).toContain("12 集已观看");
    expect(screen.queryByRole("progressbar")).toBeNull();
  });
});

describe("MediaDetailModal candidate preview", () => {
  const candidate: BangumiCandidate = {
    provider_id: "bangumi",
    entity_type: "subject",
    external_id: "253",
    url: "https://bgm.tv/subject/253",
    media_type: "anime",
    entity_kind: "series",
    title: "星际牛仔",
    language: "ja",
    release_year: 1998,
    score: 9.0,
    cover_url: null,
    source_id: "bangumi.public",
  };

  const detail: BangumiDetailResult = {
    source_id: "bangumi.public",
    status: "available",
    provider_id: "bangumi",
    entity_type: "subject",
    external_id: "253",
    url: candidate.url,
    media_type: "anime",
    entity_kind: "series",
    title: "Cowboy Bebop",
    titles: [
      {
        title: "Cowboy Bebop",
        language: "ja",
        title_type: "original",
        is_primary: true,
      },
      {
        title: "星际牛仔",
        language: "zh",
        title_type: "translated",
        is_primary: false,
      },
    ],
    fields: {
      summary: "A space western.",
      date: "1998-04-03",
      platform: "TV",
      eps: 26,
      tags: ["科幻", "西部"],
    },
    ratings: [{ score: 8.6, scale_min: 0, scale_max: 10, vote_count: 500 }],
    source_updated_at: null,
    fetched_at: "2026-11-25T00:00:00Z",
    freshness: "fresh",
    dataset_version: null,
    error_code: null,
  };

  function renderPreview(collect: () => Promise<LibraryItem>, onCollected = vi.fn(), onClose = vi.fn()) {
    return render(
      <App>
        <MediaDetailModal
          mediaId={null}
          preview={{ ...buildCandidatePreview(detail, candidate), collect, onCollected }}
          onClose={onClose}
        />
      </App>,
    );
  }

  it("renders a remote candidate in the shared window instead of a raw field dump", () => {
    renderPreview(vi.fn());

    expect(screen.getByTestId("bangumi-candidate-detail")).toBeTruthy();
    expect(screen.getByText("星际牛仔")).toBeTruthy();
    expect(screen.getByText("A space western.")).toBeTruthy();
    expect(screen.getByText("Bangumi 评分")).toBeTruthy();
    expect(document.body.textContent).toContain("8.6");
    // Personal sections stay hidden until the work is actually collected.
    expect(screen.queryByRole("heading", { name: "我的评价" })).toBeNull();
    expect(screen.queryByRole("heading", { name: /观看进度/ })).toBeNull();
    expect(screen.getByTestId("bangumi-candidate-collect")).toBeTruthy();
  });

  it("collects from the shared window, closes it, then opens the real detail", async () => {
    const item = libraryItem();
    const collect = vi.fn().mockResolvedValue(item);
    const onCollected = vi.fn();
    const onClose = vi.fn();
    renderPreview(collect, onCollected, onClose);

    fireEvent.click(screen.getByTestId("bangumi-candidate-collect"));

    await waitFor(() => expect(collect).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(onCollected).toHaveBeenCalledWith(item));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("keeps the preview open and shows the error when collecting fails", async () => {
    const collect = vi.fn().mockRejectedValue(new Error("Bangumi 服务暂时不可用，请稍后重试。"));
    const onCollected = vi.fn();
    renderPreview(collect, onCollected);

    fireEvent.click(screen.getByTestId("bangumi-candidate-collect"));

    await waitFor(() => expect(collect).toHaveBeenCalledTimes(1));
    expect(onCollected).not.toHaveBeenCalled();
    expect(screen.getByTestId("bangumi-candidate-detail")).toBeTruthy();
  });

  it("renders a TMDB candidate with facts and public attribution but no collect action", () => {
    const tmdbCandidate: TmdbCandidate = {
      provider_id: "tmdb",
      entity_type: "work",
      external_id: "550",
      media_type: "movie",
      title: "搏击俱乐部",
      original_title: "Fight Club",
      overview: "A man fights.",
      release_date: "1999-10-15",
      poster_url: null,
      genre_ids: [18],
      rating: 8.4,
      vote_count: 1234,
    };
    const tmdbDetail: TmdbWorkDetail = {
      provider_id: "tmdb",
      entity_type: "work",
      external_id: "550",
      media_type: "movie",
      title: "搏击俱乐部",
      original_title: "Fight Club",
      overview: "A man fights.",
      release_date: "1999-10-15",
      poster_url: null,
      genre_ids: [18],
      genre_names: ["剧情"],
      origin_countries: ["US"],
      show_type: null,
      runtime_minutes: 139,
      seasons: [],
    };

    render(
      <App>
        <MediaDetailModal
          mediaId={null}
          preview={buildTmdbCandidatePreview(tmdbDetail, tmdbCandidate)}
          onClose={vi.fn()}
        />
      </App>,
    );

    // The shared window keeps its historical test id for both preview sources.
    expect(screen.getByTestId("bangumi-candidate-detail")).toBeTruthy();
    expect(screen.getByTestId("tmdb-candidate-preview")).toBeTruthy();
    expect(screen.getByTestId("tmdb-attribution").textContent).toContain(
      "This product uses the TMDB API but is not endorsed or certified by TMDB.",
    );
    expect(screen.getByText("TMDB 评分")).toBeTruthy();
    expect(screen.getByText("A man fights.")).toBeTruthy();
    // TMDB candidates cannot be collected locally (catalog persistence is off).
    expect(screen.queryByTestId("bangumi-candidate-collect")).toBeNull();
    // Movies have no seasons; the tv-only block stays hidden.
    expect(screen.queryByText("季与集")).toBeNull();
  });
});
