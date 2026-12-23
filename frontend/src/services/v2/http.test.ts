import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, request } from "./http";

afterEach(() => vi.unstubAllGlobals());

function errorResponse(body: unknown, status = 400): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("v2 http transport error envelope", () => {
  it("keeps the canonical object error code and revision", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        errorResponse(
          { error: { code: "revision_mismatch", current_revision: 3 } },
          409,
        ),
      ),
    );

    const error = await request("/settings").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("revision_mismatch");
    expect((error as ApiError).currentRevision).toBe(3);
  });

  it("accepts legacy string error bodies instead of degrading to http_error", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(errorResponse({ error: "resource_not_declared" }, 404)),
    );

    const error = await request("/mcp/servers/otakuneko-media/resources").catch(
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("resource_not_declared");
  });

  it("falls back to http_error for unknown bodies", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(errorResponse({ detail: "nope" }, 502)));

    const error = await request("/mcp/servers/x/resources").catch(
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("http_error");
  });

  it("preserves the canonical rate-limit code and numeric Retry-After seconds", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: "rate_limited" } }), {
          status: 429,
          headers: { "Content-Type": "application/json", "Retry-After": "17" },
        }),
      ),
    );

    const error = await request("/auth/login", { method: "POST", body: {} }).catch(
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(429);
    expect((error as ApiError).code).toBe("rate_limited");
    expect((error as ApiError).retryAfterSeconds).toBe(17);
  });

  it("keeps auth 401 errors silent and emits UNAUTHORIZED_EVENT for business 401s", async () => {
    const listener = vi.fn();
    const { UNAUTHORIZED_EVENT } = await import("./http");
    window.addEventListener(UNAUTHORIZED_EVENT, listener);
    try {
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValue(errorResponse({ error: { code: "invalid_credentials" } }, 401)),
      );
      await request("/auth/login", { method: "POST", body: {} }).catch(() => undefined);
      expect(listener).not.toHaveBeenCalled();

      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValue(errorResponse({ error: { code: "authentication_required" } }, 401)),
      );
      await request("/agent/sessions").catch(() => undefined);
      expect(listener).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(UNAUTHORIZED_EVENT, listener);
    }
  });
});
