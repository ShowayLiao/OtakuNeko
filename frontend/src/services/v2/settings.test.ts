import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@/stores/useAuthStore";
import { resetSettingsRequestCache, settingsService } from "./settings";

function envelope() {
  return new Response(JSON.stringify({ settings: { theme: "light" }, revisions: {} }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

describe("settingsService request deduplication", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    resetSettingsRequestCache();
    useAuthStore.setState({ identityEpoch: 1 });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shares one in-flight GET for concurrent consumers of the same identity", async () => {
    let resolve: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn().mockImplementation(
      () => new Promise<Response>((done) => { resolve = done; }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const first = settingsService.get();
    const second = settingsService.get();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    resolve?.(envelope());
    const [a, b] = await Promise.all([first, second]);
    expect(a).toEqual(b);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/settings");
    expect(init.cache).toBe("no-store");
  });

  it("does not return an old identity request and does not permanently cache reads", async () => {
    let resolveOld: ((response: Response) => void) | undefined;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(
        () => new Promise<Response>((done) => { resolveOld = done; }),
      )
      .mockImplementation(() => Promise.resolve(envelope()));
    vi.stubGlobal("fetch", fetchMock);
    const oldRead = settingsService.get();
    useAuthStore.setState({ identityEpoch: 2 });
    await settingsService.get();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    resolveOld?.(new Response(JSON.stringify({ settings: { theme: "dark" }, revisions: {} }), { status: 200, headers: { "Content-Type": "application/json" } }));
    await oldRead;
    await settingsService.get();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
