import React from "react";
import { App } from "antd";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  inferMediaTranslation: vi.fn(),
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
      inferMediaTranslation: mocks.inferMediaTranslation,
    },
  };
});

import {
  MediaDescriptionTranslation,
  looksLikeChineseText,
} from "./MediaDescriptionTranslation";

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

const ENGLISH = "A wandering swordsman protects a village.";
const CHINESE = "一名流浪剑客守护着这个村庄。";

function renderTranslation(text: string) {
  return render(
    <App>
      <MediaDescriptionTranslation mediaId="media-1" text={text} />
    </App>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("looksLikeChineseText", () => {
  it("treats Chinese as already localized", () => {
    expect(looksLikeChineseText(CHINESE)).toBe(true);
    expect(looksLikeChineseText("")).toBe(true);
  });

  it("keeps English and Japanese translatable", () => {
    expect(looksLikeChineseText(ENGLISH)).toBe(false);
    expect(looksLikeChineseText("これは日本語の説明です。")).toBe(false);
  });
});

describe("MediaDescriptionTranslation", () => {
  it("translates inline once and toggles cached text without re-calling", async () => {
    mocks.inferMediaTranslation.mockResolvedValueOnce({
      schema_version: "1.0",
      invocation_id: "inv-tr",
      output: { translation: "一名流浪剑客守护着村庄。" },
    });
    renderTranslation(ENGLISH);

    fireEvent.click(screen.getByRole("button", { name: /翻译为中文/ }));
    expect(mocks.inferMediaTranslation).toHaveBeenCalledWith(
      "media-1",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    await waitFor(() =>
      expect(screen.getByText("一名流浪剑客守护着村庄。")).toBeTruthy(),
    );
    expect(screen.queryByText(ENGLISH)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "显示原文" }));
    expect(screen.getByText(ENGLISH)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "显示译文" }));
    expect(screen.getByText("一名流浪剑客守护着村庄。")).toBeTruthy();
    expect(mocks.inferMediaTranslation).toHaveBeenCalledTimes(1);
  });

  it("labels a truncated translation", async () => {
    mocks.inferMediaTranslation.mockResolvedValueOnce({
      schema_version: "1.0",
      invocation_id: "inv-tr",
      output: { translation: "节选译文", truncated: true },
    });
    renderTranslation(ENGLISH);

    fireEvent.click(screen.getByRole("button", { name: /翻译为中文/ }));

    await waitFor(() => expect(screen.getByText(/译文为节选/)).toBeTruthy());
  });

  it("hides the action when the description is already Chinese", () => {
    renderTranslation(CHINESE);

    expect(screen.getByText(CHINESE)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /翻译为中文/ })).toBeNull();
  });
});
