import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const modalMock = vi.hoisted(() => ({ renders: 0 }));

vi.mock("@/components/media/MediaDetailModal", () => ({
  MediaDetailModal: (props: {
    mediaId: string | null;
    preview: unknown;
    onClose: () => void;
  }) => {
    modalMock.renders += 1;
    return (
      <div data-testid="media-detail-modal" data-media-id={props.mediaId ?? ""}>
        <button type="button" onClick={props.onClose}>
          关闭
        </button>
      </div>
    );
  },
}));

import { openMediaDetail, useMediaDetailStore } from "@/services/media/detailController";

import { MediaDetailHost } from "./MediaDetailHost";

function resetDetail(): void {
  useMediaDetailStore.setState({ mediaId: null, preview: null });
}

describe("MediaDetailHost lazy media detail", () => {
  afterEach(() => {
    act(() => {
      resetDetail();
    });
    modalMock.renders = 0;
  });

  it("mounts nothing until a work or preview is opened", () => {
    render(<MediaDetailHost />);

    expect(screen.queryByTestId("media-detail-modal")).toBeNull();
  });

  it("mounts the modal when the global detail store opens a work", async () => {
    render(<MediaDetailHost />);

    await act(async () => {
      openMediaDetail("media-1");
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    await waitFor(() => {
      expect(screen.getByTestId("media-detail-modal").dataset.mediaId).toBe(
        "media-1",
      );
    });
  });

  it("keeps the modal mounted after closing so its state survives", async () => {
    render(<MediaDetailHost />);

    await act(async () => {
      openMediaDetail("media-1");
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    await waitFor(() => {
      expect(screen.queryByTestId("media-detail-modal")).toBeTruthy();
    });
    const rendersAfterOpen = modalMock.renders;

    act(() => {
      useMediaDetailStore.getState().closeDetail();
    });

    expect(screen.getByTestId("media-detail-modal").dataset.mediaId).toBe("");
    expect(modalMock.renders).toBeGreaterThan(rendersAfterOpen);
  });
});
