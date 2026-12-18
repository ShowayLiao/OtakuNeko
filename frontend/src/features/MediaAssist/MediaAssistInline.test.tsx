import React from "react";
import { App } from "antd";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { MediaDisplayModel } from "@/services/media/displayModel";

const mocks = vi.hoisted(() => ({
  inferMediaReview: vi.fn(),
  analyzeMediaPreference: vi.fn(),
  queueMediaChatPrompt: vi.fn(),
  queueMediaChatReference: vi.fn(),
  queueNewChatIntent: vi.fn(),
  closeMediaDetail: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: vi.fn() }),
}));

vi.mock("@/services/agent/assist", () => {
  class AgentInferenceInProgressError extends Error {
    readonly code = "idempotency_in_progress";
    readonly status = 409;
    readonly invocationId: string | null = null;
  }
  return {
    AgentInferenceInProgressError,
    mediaAssistClient: {
      inferMediaReview: mocks.inferMediaReview,
      analyzeMediaPreference: mocks.analyzeMediaPreference,
    },
  };
});

vi.mock("./chatReference", () => ({
  queueMediaChatPrompt: mocks.queueMediaChatPrompt,
  queueMediaChatReference: mocks.queueMediaChatReference,
  queueNewChatIntent: mocks.queueNewChatIntent,
}));

vi.mock("@/services/media/detailController", () => ({
  closeMediaDetail: mocks.closeMediaDetail,
}));

import { MediaAssistShortcuts } from "@/features/MediaAssist";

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

function makeMedia(overrides: Partial<MediaDisplayModel> = {}): MediaDisplayModel {
  const base: MediaDisplayModel = {
    mediaId: "media-1",
    mediaType: "anime",
    entityKind: "work",
    title: {
      display: "测试作品",
      original: null,
      localized: null,
      english: null,
    },
    coverUrl: null,
    releaseYear: 2026,
    externalIds: {},
    communityRating: {
      score: 8.6,
      scaleMin: 0,
      scaleMax: 10,
      provider: "bangumi",
      voteCount: 1200,
    },
    collection: null,
    metadata: {
      summary: "一段简介",
      genres: ["悬疑", "剧情"],
      platforms: [],
      episodeCount: null,
      volumeCount: null,
      releaseDate: null,
      runtimeMinutes: null,
      rank: null,
    },
    detailLoaded: true,
  };
  return { ...base, ...overrides };
}

function inference(output: Record<string, unknown>) {
  return {
    schema_version: "1.0",
    invocation_id: "inv-1",
    output,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function renderShortcuts(
  media: MediaDisplayModel,
  onFillReview = vi.fn(),
) {
  const view = render(
    <App>
      <MediaAssistShortcuts media={media} onFillReview={onFillReview} />
    </App>,
  );
  return {
    onFillReview,
    rerender: (next: MediaDisplayModel) =>
      view.rerender(
        <App>
          <MediaAssistShortcuts media={next} onFillReview={onFillReview} />
        </App>,
      ),
  };
}

function featureButton(label: string): HTMLElement {
  return screen.getByRole("button", { name: new RegExp(`^${label}：`) });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("MediaAssistShortcuts inline AI", () => {
  it("runs 作品点评 inline and only fills the review draft on demand", async () => {
    mocks.inferMediaReview.mockResolvedValueOnce(
      inference({ review: "精彩点评" }),
    );
    const { onFillReview } = renderShortcuts(makeMedia());

    fireEvent.click(featureButton("作品点评"));

    expect(screen.getByRole("status").textContent).toContain("正在生成");
    expect(mocks.inferMediaReview).toHaveBeenCalledTimes(1);
    expect(mocks.inferMediaReview).toHaveBeenCalledWith(
      "media-1",
      undefined,
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    await waitFor(() => expect(screen.getByText("精彩点评")).toBeTruthy());
    expect(onFillReview).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "填入我的评价" }));
    expect(onFillReview).toHaveBeenCalledWith("精彩点评");
    expect(mocks.inferMediaReview).toHaveBeenCalledTimes(1);
  });

  it("renders the structured 契合度分析 report and caches it while toggling", async () => {
    mocks.analyzeMediaPreference.mockResolvedValueOnce(
      inference({
        summary: "整体很契合。",
        match_level: "high",
        matched_preferences: ["喜欢悬疑"],
        potential_mismatches: ["节奏偏慢"],
        evidence_sufficiency: "sufficient",
      }),
    );
    renderShortcuts(makeMedia());

    fireEvent.click(featureButton("契合度分析"));
    await waitFor(() => expect(screen.getByText("整体很契合。")).toBeTruthy());
    expect(screen.getByText("高度契合")).toBeTruthy();
    expect(screen.getByText("喜欢悬疑")).toBeTruthy();
    expect(screen.getByText("节奏偏慢")).toBeTruthy();
    expect(screen.getByText("基于足够的收藏与评价证据")).toBeTruthy();

    // Closing and reopening shows the kept result without another model call.
    fireEvent.click(featureButton("契合度分析"));
    expect(screen.queryByRole("region", { name: "契合度分析" })).toBeNull();
    fireEvent.click(featureButton("契合度分析"));
    expect(screen.getByText("整体很契合。")).toBeTruthy();
    expect(mocks.analyzeMediaPreference).toHaveBeenCalledTimes(1);
  });

  it("aborts and discards a previous work's result on media change", async () => {
    const pending = deferred<ReturnType<typeof inference>>();
    mocks.inferMediaReview.mockReturnValueOnce(pending.promise);
    const { rerender } = renderShortcuts(makeMedia());

    fireEvent.click(featureButton("作品点评"));
    const signal = mocks.inferMediaReview.mock.calls[0][2].signal as AbortSignal;
    expect(signal.aborted).toBe(false);

    rerender(makeMedia({ mediaId: "media-2", title: { display: "另一部", original: null, localized: null, english: null } }));
    expect(signal.aborted).toBe(true);
    expect(screen.queryByRole("region", { name: "作品点评" })).toBeNull();

    pending.resolve(inference({ review: "旧作品的点评" }));
    await Promise.resolve();
    expect(screen.queryByText("旧作品的点评")).toBeNull();
  });

  it("keeps 相似推荐 in the chat queue with a real structured reference", () => {
    renderShortcuts(makeMedia());

    fireEvent.click(featureButton("相似推荐"));

    expect(mocks.queueMediaChatReference).toHaveBeenCalledWith(
      expect.objectContaining({
        id: "media-1",
        score: 8.6,
        tags: ["悬疑", "剧情"],
      }),
    );
    expect(mocks.queueMediaChatPrompt).toHaveBeenCalledWith(
      expect.stringContaining("测试作品"),
    );
    expect(mocks.inferMediaReview).not.toHaveBeenCalled();
    expect(mocks.analyzeMediaPreference).not.toHaveBeenCalled();
  });

  it("shows an error and retries the same feature", async () => {
    mocks.inferMediaReview
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce(inference({ review: "重试成功" }));
    renderShortcuts(makeMedia());

    fireEvent.click(featureButton("作品点评"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByRole("alert").textContent).toContain("AI 请求失败");

    fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));
    await waitFor(() => expect(screen.getByText("重试成功")).toBeTruthy());
    expect(mocks.inferMediaReview).toHaveBeenCalledTimes(2);
  });
});
