import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const chunkError = vi.hoisted(() => ({ attempts: 0 }));

vi.mock("@/components/media/MediaDetailModal", () => {
  chunkError.attempts += 1;
  throw new Error("模拟 chunk 加载失败");
});

import { openMediaDetail, useMediaDetailStore } from "@/services/media/detailController";

import { MediaDetailHost } from "./MediaDetailHost";

describe("MediaDetailHost chunk failure", () => {
  afterEach(() => {
    act(() => {
      useMediaDetailStore.setState({ mediaId: null, preview: null });
    });
  });

  it("degrades to a closeable, retryable fallback instead of breaking chat", async () => {
    render(<MediaDetailHost />);

    act(() => {
      openMediaDetail("media-1");
    });

    expect(await screen.findByText("媒体详情加载失败")).toBeTruthy();
    expect(screen.getByTestId("media-detail-loading").dataset.state).toBe(
      "error",
    );

    // 关闭不影响聊天主流程；再次打开会重新尝试加载并保留重试入口。
    act(() => {
      screen.getByRole("button", { name: "关闭" }).click();
    });
    expect(useMediaDetailStore.getState().mediaId).toBeNull();
    expect(screen.queryByTestId("media-detail-loading")).toBeNull();

    act(() => {
      openMediaDetail("media-2");
    });
    const retry = await screen.findByRole("button", { name: "重试" });
    expect(chunkError.attempts).toBeGreaterThanOrEqual(2);
    act(() => {
      retry.click();
    });
    await waitFor(() => {
      expect(screen.getByTestId("media-detail-loading").dataset.state).toBe(
        "error",
      );
    });
  });
});
