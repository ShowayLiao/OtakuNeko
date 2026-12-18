import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TmdbCandidatePreview } from "@/components/media/TmdbCandidatePreview";
import { ApiError } from "@/services/v2/http";
import type {
  TmdbEpisode,
  TmdbSeason,
  TmdbSeasonSummary,
  TmdbWorkDetail,
} from "@/services/v2/tmdb";

const services = vi.hoisted(() => ({ getSeason: vi.fn() }));

vi.mock("@/services/v2/tmdb", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/tmdb")>();
  return {
    ...actual,
    tmdbService: { ...actual.tmdbService, getSeason: services.getSeason },
  };
});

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

function workDetail(
  seasons: TmdbSeasonSummary[],
  overrides: Partial<TmdbWorkDetail> = {},
): TmdbWorkDetail {
  return {
    provider_id: "tmdb",
    entity_type: "work",
    external_id: "1399",
    media_type: "tv",
    title: "权力的游戏",
    original_title: "Game of Thrones",
    overview: null,
    release_date: "2011-04-17",
    poster_url: null,
    genre_ids: [],
    genre_names: [],
    origin_countries: ["US"],
    show_type: "Scripted",
    runtime_minutes: null,
    seasons,
    ...overrides,
  };
}

function seasonSummary(seasonNumber: number): TmdbSeasonSummary {
  return {
    external_id: `${seasonNumber}`,
    season_number: seasonNumber,
    name: null,
    overview: null,
    air_date: null,
    episode_count: null,
    poster_url: null,
  };
}

function episode(seasonNumber: number, episodeNumber: number): TmdbEpisode {
  return {
    provider_id: "tmdb",
    entity_type: "episode",
    external_id: `${seasonNumber}-${episodeNumber}`,
    parent_external_id: "1399",
    season_number: seasonNumber,
    episode_number: episodeNumber,
    name: `第 ${episodeNumber} 集`,
    overview: null,
    air_date: null,
    runtime_minutes: null,
    still_url: null,
    rating: null,
    vote_count: null,
  };
}

function season(seasonNumber: number, episodes: TmdbEpisode[]): TmdbSeason {
  return {
    provider_id: "tmdb",
    entity_type: "season",
    external_id: `${seasonNumber}`,
    parent_external_id: "1399",
    season_number: seasonNumber,
    name: null,
    overview: null,
    air_date: null,
    poster_url: null,
    episodes,
  };
}

describe("TmdbCandidatePreview", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    services.getSeason.mockReset();
  });

  afterEach(() => cleanup());

  it("defaults to season 1 and lists its episodes with attribution", async () => {
    services.getSeason.mockResolvedValue(season(1, [episode(1, 2), episode(1, 1)]));

    render(<TmdbCandidatePreview detail={workDetail([seasonSummary(2), seasonSummary(1)])} />);

    await screen.findByTestId("tmdb-episode-list");
    expect(services.getSeason).toHaveBeenCalledWith({
      external_id: "1399",
      season_number: 1,
    });
    expect(screen.getByTestId("tmdb-episode-1")).toBeTruthy();
    expect(screen.getByTestId("tmdb-episode-2")).toBeTruthy();

    const attribution = screen.getByTestId("tmdb-attribution");
    expect(attribution.textContent).toContain(
      "This product uses the TMDB API but is not endorsed or certified by TMDB.",
    );
    expect(screen.getByAltText("TMDB")).toBeTruthy();
  });

  it("falls back to the specials season when TMDB only exposes season 0", async () => {
    services.getSeason.mockResolvedValue(season(0, [episode(0, 1)]));

    render(<TmdbCandidatePreview detail={workDetail([seasonSummary(0)])} />);

    await screen.findByTestId("tmdb-episode-list");
    expect(services.getSeason).toHaveBeenCalledWith({
      external_id: "1399",
      season_number: 0,
    });
    expect(screen.getAllByText("特别篇（第 0 季）").length).toBeGreaterThan(0);
  });

  it("reports missing season data without calling the season endpoint", async () => {
    render(<TmdbCandidatePreview detail={workDetail([])} />);

    expect(await screen.findByText("TMDB 未提供季信息。")).toBeTruthy();
    expect(services.getSeason).not.toHaveBeenCalled();
    expect(screen.getByTestId("tmdb-attribution")).toBeTruthy();
  });

  it("surfaces rate-limit guidance and retries the season request", async () => {
    services.getSeason
      .mockRejectedValueOnce(new ApiError(429, "rate_limited", "season"))
      .mockResolvedValueOnce(season(1, [episode(1, 1)]));

    render(<TmdbCandidatePreview detail={workDetail([seasonSummary(1)])} />);

    const alert = await screen.findByTestId("tmdb-season-error");
    expect(alert.textContent).toContain("TMDB 请求过于频繁，请稍后重试。");

    fireEvent.click(screen.getByRole("button", { name: /重\s?试/ }));
    await screen.findByTestId("tmdb-episode-list");
    expect(services.getSeason).toHaveBeenCalledTimes(2);
  });

  it("reports a season without episodes instead of rendering an empty list", async () => {
    services.getSeason.mockResolvedValue(season(1, []));

    render(<TmdbCandidatePreview detail={workDetail([seasonSummary(1)])} />);

    expect(await screen.findByText("该季暂无剧集数据。")).toBeTruthy();
    expect(screen.queryByTestId("tmdb-episode-list")).toBeNull();
  });
});
