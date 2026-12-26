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

describe("settingsService grants and optimistic concurrency", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    resetSettingsRequestCache();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("forwards expected_revisions and grant_id on PATCH when supplied", async () => {
    const fetchMock = vi.fn().mockResolvedValue(envelope());
    vi.stubGlobal("fetch", fetchMock);

    await settingsService.update(
      { theme: "dark", primary_color: "purple" },
      {
        idempotencyKey: "key-1",
        expectedRevisions: { theme: "2026-12-25T00:00:00Z", primary_color: null },
        grantId: "grant-123",
      },
    );

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/settings");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({
      settings: { theme: "dark", primary_color: "purple" },
      expected_revisions: { theme: "2026-12-25T00:00:00Z", primary_color: null },
      grant_id: "grant-123",
    });
    expect(init.headers).toMatchObject({ "Idempotency-Key": "key-1" });
  });

  it("issues, queries, and revokes SettingsEditGrant through agreed endpoints", async () => {
    const grantPayload = {
      grant: {
        grant_id: "grant-1",
        session_id: "sess-1",
        card_id: "card-1",
        draft_id: "draft-1",
        target_id: "general.appearance",
        allowed_fields: ["appearance", "primaryColor"],
        base_revision: null,
        issued_at: "2026-12-26T00:00:00Z",
        expires_at: "2026-12-26T00:15:00Z",
        revoked_at: null,
        consumed_at: null,
      },
    };
    const fetchMock = vi
      .fn()
      .mockImplementation(() =>
        Promise.resolve(
          new Response(JSON.stringify(grantPayload), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    await settingsService.issueGrant({
      session_id: "sess-1",
      card_id: "card-1",
      draft_id: "draft-1",
      target_id: "general.appearance",
      allowed_fields: ["appearance", "primaryColor"],
    });
    await settingsService.getActiveGrant("sess-1", "card-1");
    await settingsService.revokeGrant("grant-1");

    expect((fetchMock.mock.calls[0] as [string, RequestInit])[0]).toBe("/api/v2/settings/grants");
    expect((fetchMock.mock.calls[0] as [string, RequestInit])[1].method).toBe("POST");
    expect((fetchMock.mock.calls[1] as [string, RequestInit])[0]).toBe(
      "/api/v2/settings/grants/active?session_id=sess-1&card_id=card-1",
    );
    expect((fetchMock.mock.calls[2] as [string, RequestInit])[0]).toBe(
      "/api/v2/settings/grants/grant-1/revoke",
    );
    expect((fetchMock.mock.calls[2] as [string, RequestInit])[1].method).toBe("POST");
  });
});
