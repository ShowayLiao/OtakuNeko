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
});
