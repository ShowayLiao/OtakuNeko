import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const gate = vi.hoisted(() => {
  let release!: () => void;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release, renders: 0 };
});

vi.mock("@/components/media/MediaDetailModal", async () => {
  await gate.promise;
  return {
    MediaDetailModal: (props: {
      mediaId: string | null;
      preview: unknown;
      onClose: () => void;
    }) => {
      gate.renders += 1;
      return (
        <div
          data-testid="media-detail-modal"
          data-media-id={props.mediaId ?? ""}
        />
      );
    },
  };
});

import { openMediaDetail, useMediaDetailStore } from "@/services/media/detailController";

import { MediaDetailHost } from "./MediaDetailHost";

describe("MediaDetailHost slow chunk", () => {
  afterEach(() => {
    act(() => {
      useMediaDetailStore.setState({ mediaId: null, preview: null });
    });
  });

  it("shows a loading fallback while the chunk is pending, then the modal", async () => {
    render(<MediaDetailHost />);

    act(() => {
      openMediaDetail("media-1");
    });

    expect(await screen.findByTestId("media-detail-loading")).toBeTruthy();
    expect(
      screen.getByTestId("media-detail-loading-text").textContent,
    ).toContain("正在加载");

    act(() => {
      gate.release();
    });

    await waitFor(() => {
      expect(screen.getByTestId("media-detail-modal").dataset.mediaId).toBe(
        "media-1",
      );
    });
    expect(screen.queryByTestId("media-detail-loading")).toBeNull();
  });
});
