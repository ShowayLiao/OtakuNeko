import { afterEach, describe, expect, it, vi } from "vitest";

import { HEALTH_PATH, HealthCheckError, checkHealth } from "./health";

const jsonResponse = (payload: unknown) => ({
  ok: true,
  status: 200,
  json: async () => payload,
});

describe("checkHealth", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("accepts the backend contract and returns the instance id", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok", instance_id: "run-1" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(checkHealth()).resolves.toEqual({ instanceId: "run-1" });
    expect(fetchMock).toHaveBeenCalledWith(
      HEALTH_PATH,
      expect.objectContaining({ cache: "no-store", credentials: "same-origin" }),
    );
  });

  it("rejects HTTP errors instead of treating them as our backend", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, status: 502, json: async () => ({}) }),
    );

    await expect(checkHealth()).rejects.toBeInstanceOf(HealthCheckError);
  });

  it("rejects a proxy/gateway non-JSON page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => {
          throw new SyntaxError("unexpected token <");
        },
      }),
    );

    await expect(checkHealth()).rejects.toBeInstanceOf(HealthCheckError);
  });

  it("rejects payloads that do not match the contract", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ status: "ok" })));

    await expect(checkHealth()).rejects.toBeInstanceOf(HealthCheckError);
  });

  it("aborts a hanging check after the timeout", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((_path: string, init: RequestInit) => {
        return new Promise((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        });
      }),
    );

    const pending = checkHealth({ timeoutMs: 50 });
    const assertion = expect(pending).rejects.toBeInstanceOf(HealthCheckError);
    await vi.advanceTimersByTimeAsync(60);
    await assertion;
  });
});
