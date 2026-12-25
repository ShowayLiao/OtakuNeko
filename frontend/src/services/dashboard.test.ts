import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@/stores/useAuthStore";
import { dashboardService } from "./dashboard";
import { LIBRARY_CONTENT_CHANGED_EVENT } from "./v2/library";

function statsResponse() {
  return new Response(
    JSON.stringify({
      total: 12,
      by_media_type: {
        anime: 4,
        book: 2,
        music: 1,
        game: 1,
        movie: 3,
        tv: 1,
        other: 0,
      },
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  dashboardService.invalidateStats();
  useAuthStore.setState({ identityEpoch: 3 });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("dashboardService aggregate stats", () => {
  it("uses the lightweight stats endpoint, maps media types, and caches per identity", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(statsResponse()));
    vi.stubGlobal("fetch", fetchMock);

    const first = await dashboardService.getStats();
    expect(first).toEqual({ anime: 4, books: 2, music: 1, games: 1, real: 4, total: 12 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/library/stats");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("same-origin");

    expect(await dashboardService.getStats()).toEqual(first);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    window.dispatchEvent(new Event(LIBRARY_CONTENT_CHANGED_EVENT));
    await dashboardService.getStats();
    expect(fetchMock).toHaveBeenCalledTimes(2);

    useAuthStore.setState({ identityEpoch: 4 });
    await dashboardService.getStats();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("deduplicates concurrent stats reads for the same identity", async () => {
    let resolve: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Promise<Response>((done) => {
          resolve = done;
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const first = dashboardService.getStats();
    const second = dashboardService.getStats();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    resolve?.(statsResponse());
    expect(await first).toEqual(await second);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does not let a response started before invalidation repopulate the cache", async () => {
    let resolveOld: ((response: Response) => void) | undefined;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise<Response>((done) => {
            resolveOld = done;
          }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ total: 2, by_media_type: { anime: 2 } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const notified = vi.fn();
    const unsubscribe = dashboardService.subscribe(notified);

    const oldVersion = dashboardService.version();
    const oldRequest = dashboardService.getStats();
    window.dispatchEvent(new Event(LIBRARY_CONTENT_CHANGED_EVENT));
    expect(dashboardService.version()).toBe(oldVersion + 1);
    expect(notified).toHaveBeenCalledOnce();
    const fresh = await dashboardService.getStats();
    expect(fresh).toEqual({ anime: 2, books: 0, music: 0, games: 0, real: 0, total: 2 });

    resolveOld?.(statsResponse());
    await oldRequest;
    expect(dashboardService.version()).toBe(oldVersion + 1);
    expect(await dashboardService.getStats()).toEqual(fresh);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    unsubscribe();
    window.dispatchEvent(new Event(LIBRARY_CONTENT_CHANGED_EVENT));
    expect(notified).toHaveBeenCalledOnce();
  });

  it("drops an in-flight result from a previous identity", async () => {
    let resolveFirst: ((response: Response) => void) | undefined;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise<Response>((done) => {
            resolveFirst = done;
          }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ total: 1, by_media_type: { anime: 1 } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const oldRequest = dashboardService.getStats();
    useAuthStore.setState({ identityEpoch: 5 });
    const newResult = await dashboardService.getStats();
    expect(newResult).toEqual({ anime: 1, books: 0, music: 0, games: 0, real: 0, total: 1 });
    resolveFirst?.(statsResponse());
    await oldRequest;
    expect(await dashboardService.getStats()).toEqual(newResult);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
