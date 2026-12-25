import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { bangumiAccountService, type PersonalBangumiAccount } from "./bangumiAccount";

function account(): PersonalBangumiAccount {
  return {
    provider: "bangumi",
    source_id: "bangumi.account",
    source_enabled: true,
    oauth_available: false,
    oauth_hint: "尚未配置 OAuth 应用",
    auth: {
      required: true,
      status: "disconnected",
      methods: ["oauth", "access_token"],
      oauth_available: false,
      oauth_hint: "尚未配置 OAuth 应用",
      binding_id: null,
      identity: null,
      method: null,
      credential_status: "missing",
      credential_expires_at: null,
      last_checked_at: null,
      capabilities: [],
    },
    last_test: {
      state: "untested",
      ok: null,
      error_code: null,
      message: null,
      checked_at: null,
    },
  } as PersonalBangumiAccount;
}

function okResponse() {
  return new Response(JSON.stringify(account()), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function fetchMock() {
  return fetch as unknown as ReturnType<typeof vi.fn>;
}

describe("bangumiAccountService", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal("crypto", { randomUUID: () => "test-idempotency-key" });
    vi.stubGlobal("fetch", vi.fn().mockImplementation(() => Promise.resolve(okResponse())));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("reads only the caller-scoped self-service path with credentials and no-store", async () => {
    const result = await bangumiAccountService.get();
    expect(result.provider).toBe("bangumi");
    const [url, init] = fetchMock().mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/bangumi/account");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("same-origin");
    expect(init.cache).toBe("no-store");
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it("sends the Access Token only in the transient header with idempotency and JSON body", async () => {
    const token = "synthetic-personal-bangumi-token";
    await bangumiAccountService.connect("  " + token + "  ");
    const [url, init] = fetchMock().mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/bangumi/account/connect");
    expect(url).not.toContain(token);
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("same-origin");
    const headers = init.headers as Record<string, string>;
    expect(headers["x-provider-credential"]).toBe(token);
    expect(headers["Idempotency-Key"]).toBe("test-idempotency-key");
    expect(init.body).toBe("{}");
  });

  it("uses POST actions for connection test and disconnect without credentials", async () => {
    await bangumiAccountService.test();
    await bangumiAccountService.disconnect();
    const calls = fetchMock().mock.calls as [string, RequestInit][];
    expect(calls.map(([url, init]) => [url, init.method, init.body])).toEqual([
      ["/api/v2/bangumi/account/test", "POST", "{}"],
      ["/api/v2/bangumi/account/disconnect", "POST", "{}"],
    ]);
    for (const [, init] of calls) {
      const headers = init.headers as Record<string, string>;
      expect(headers["x-provider-credential"]).toBeUndefined();
      expect(headers["Idempotency-Key"]).toBe("test-idempotency-key");
    }
  });

  it("starts OAuth through the per-user auth route without custom credentials", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ authorize_url: "https://bgm.tv/oauth/authorize?state=synthetic" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    const result = await bangumiAccountService.startAuthorization();
    expect(result.authorize_url).toContain("https://bgm.tv/oauth/authorize");
    const [url, init] = fetchMock().mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/auth/bangumi/start");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["x-provider-credential"]).toBeUndefined();
  });

  it("forwards the caller's stable operation key for connect and disconnect retries", async () => {
    const token = "synthetic-explicit-key-token";
    await bangumiAccountService.connect(token, { idempotencyKey: "stable-connect-key" });
    await bangumiAccountService.disconnect({ idempotencyKey: "stable-disconnect-key" });
    const calls = fetchMock().mock.calls as [string, RequestInit][];
    expect((calls[0][1].headers as Record<string, string>)["Idempotency-Key"]).toBe(
      "stable-connect-key",
    );
    expect((calls[1][1].headers as Record<string, string>)["Idempotency-Key"]).toBe(
      "stable-disconnect-key",
    );
  });
});
