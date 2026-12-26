import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentModelTarget } from "./modelCheck";
import {
  invalidateGenuiSupport,
  isGenuiCapabilityChangeError,
  resetGenuiSupport,
  resolveGenuiSupport,
} from "./genuiCapability";

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }));

vi.mock("@/services/v2/http", () => ({
  request: requestMock,
}));

const model: AgentModelTarget = {
  name: "chat-model",
  endpoint: "https://api.example.test/v1",
};

const otherModel: AgentModelTarget = {
  name: "other-model",
  endpoint: "https://api.example.test/v1",
};

beforeEach(() => {
  resetGenuiSupport();
  requestMock.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("resolveGenuiSupport", () => {
  it("negotiates HTML only with matching GenUI, Artifact and Kit versions", async () => {
    for (const [version, artifact, kit, supported] of [
      [2, 1, "1.0", true], [1, 1, "1.0", false], [2, 2, "1.0", false],
      [2, 1, "2.0", false], [2, "1", "1.0", false],
    ] as const) {
      requestMock.mockResolvedValueOnce({
        genui: { spec_versions: [version] },
        html_artifact: { spec_versions: [artifact], kit_version: kit },
      });
      const result = await resolveGenuiSupport(model, { force: true });
      expect(result.htmlArtifact).toEqual(supported ? { spec_version: 1, kit_version: "1.0" } : undefined);
    }
  });

  it("asks the existing model capabilities endpoint and parses top-level genui", async () => {
    requestMock.mockResolvedValueOnce({ genui: { spec_versions: [1] } });

    const support = await resolveGenuiSupport(model);

    expect(support).toEqual({ supported: true, specVersions: [1], specVersion: 1 });
    expect(requestMock).toHaveBeenCalledWith("/agent/models/capabilities", {
      method: "POST",
      body: { schema_version: "1.0", model },
      redirect: "error",
      signal: expect.any(AbortSignal),
    });
  });

  it("negotiates the highest shared version when the server offers v1 and v2", async () => {
    requestMock.mockResolvedValueOnce({ genui: { spec_versions: [1, 2] } });

    await expect(resolveGenuiSupport(model)).resolves.toEqual({
      supported: true,
      specVersions: [1, 2],
      specVersion: 2,
    });
  });

  it("still accepts v2 when the server dropped v1", async () => {
    requestMock.mockResolvedValueOnce({ genui: { spec_versions: [2] } });

    await expect(resolveGenuiSupport(model)).resolves.toEqual({
      supported: true,
      specVersions: [2],
      specVersion: 2,
    });
  });

  it("stays unsupported when the endpoint reports no shared spec version", async () => {
    requestMock.mockResolvedValueOnce({ genui: { spec_versions: [3, 4] } });

    await expect(resolveGenuiSupport(model)).resolves.toEqual({
      supported: false,
      specVersions: [3, 4],
      specVersion: null,
    });
  });

  it("caches per model so switching models does not reuse the previous answer", async () => {
    requestMock
      .mockResolvedValueOnce({ genui: { spec_versions: [1] } })
      .mockResolvedValueOnce({ reasoning: { supported: false } });

    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: true,
    });
    await expect(resolveGenuiSupport(otherModel)).resolves.toEqual({
      supported: false,
      specVersions: [],
      specVersion: null,
    });
    expect(requestMock).toHaveBeenCalledTimes(2);

    // 同模型命中缓存，不再请求。
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: true,
    });
    expect(requestMock).toHaveBeenCalledTimes(2);
  });

  it("backs off after a failure instead of failing on every message", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
    requestMock.mockRejectedValueOnce(new Error("offline"));

    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: false,
    });
    expect(requestMock).toHaveBeenCalledTimes(1);

    vi.setSystemTime(new Date("2026-01-01T00:00:01Z"));
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: false,
    });
    expect(requestMock).toHaveBeenCalledTimes(1);

    requestMock.mockResolvedValueOnce({ genui: { spec_versions: [1] } });
    vi.setSystemTime(new Date("2026-01-01T00:01:00Z"));
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: true,
    });
    expect(requestMock).toHaveBeenCalledTimes(2);
  });

  it("force revalidates cached success and observes a deployment switch-off", async () => {
    requestMock
      .mockResolvedValueOnce({ genui: { spec_versions: [1, 2] } })
      .mockResolvedValueOnce({ schema_version: "1.0" })
      .mockResolvedValueOnce({ genui: { spec_versions: [1] } });

    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: true,
      specVersion: 2,
    });
    await expect(resolveGenuiSupport(model, { force: true })).resolves.toEqual({
      supported: false,
      specVersions: [],
      specVersion: null,
    });
    await expect(resolveGenuiSupport(model, { force: true })).resolves.toMatchObject({
      supported: true,
      specVersion: 1,
    });
    expect(requestMock).toHaveBeenCalledTimes(3);
  });

  it("drops a stale cached success when forced revalidation fails, then backs off", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
    requestMock
      .mockResolvedValueOnce({ genui: { spec_versions: [1, 2] } })
      .mockRejectedValueOnce(new Error("offline"));

    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({ supported: true });
    await expect(resolveGenuiSupport(model, { force: true })).resolves.toMatchObject({
      supported: false,
    });
    // Old "supported: true" cache is gone: non-forced resolve during backoff is unavailable.
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({ supported: false });
    expect(requestMock).toHaveBeenCalledTimes(2);
  });

  it("invalidateGenuiSupport drops cached answers for the selected model", async () => {
    requestMock.mockResolvedValueOnce({ genui: { spec_versions: [1] } });
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({ supported: true });

    invalidateGenuiSupport(model);
    requestMock.mockResolvedValueOnce({ schema_version: "1.0" });
    await expect(resolveGenuiSupport(model)).resolves.toEqual({
      supported: false,
      specVersions: [],
      specVersion: null,
    });
    expect(requestMock).toHaveBeenCalledTimes(2);
  });
});

describe("isGenuiCapabilityChangeError", () => {
  it("recognizes only capability-change responses, not generic request failures", () => {
    expect(isGenuiCapabilityChangeError({ code: "genui_unavailable", status: 400 })).toBe(true);
    // Generic attachment-reference unavailability is not a GenUI capability change.
    expect(
      isGenuiCapabilityChangeError({ code: "reference_type_unavailable", status: 400 }),
    ).toBe(false);
    expect(
      isGenuiCapabilityChangeError({
        code: "reference_invalid",
        details: { reason: "reference_type_unavailable" },
      }),
    ).toBe(true);
    expect(
      isGenuiCapabilityChangeError({
        code: "reference_invalid",
        details: { reason: "reference_ui_invalid" },
      }),
    ).toBe(false);
    expect(isGenuiCapabilityChangeError({ code: "invalid_request", status: 400 })).toBe(false);
    expect(isGenuiCapabilityChangeError(new Error("offline"))).toBe(false);
    expect(isGenuiCapabilityChangeError(null)).toBe(false);
  });
});
