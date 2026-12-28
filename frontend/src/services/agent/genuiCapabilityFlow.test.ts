import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { agentClient } from "./client";
import {
  invalidateGenuiSupport,
  isGenuiCapabilityChangeError,
  resetGenuiSupport,
  resolveGenuiSupport,
} from "./genuiCapability";

const modelCredential = "synthetic-model-credential";
const model = { name: "deepseek-chat", endpoint: "https://api.deepseek.com" };

beforeEach(() => {
  resetGenuiSupport();
  vi.stubGlobal("location", { protocol: "https:" });
});

afterEach(() => {
  vi.unstubAllGlobals();
  resetGenuiSupport();
});

describe("GenUI capability cache invalidation through the real HTTP client", () => {
  it("invalidates cached v2 after a normal send returns genui_unavailable and renegotiates", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ schema_version: "1.0", genui: { spec_versions: [1, 2] } }),
      )
      .mockResolvedValueOnce(
        Response.json({ error: { code: "genui_unavailable" } }, { status: 400 }),
      )
      .mockResolvedValueOnce(Response.json({ schema_version: "1.0" }));
    vi.stubGlobal("fetch", fetchMock);

    const support = await resolveGenuiSupport(model);
    expect(support.specVersion).toBe(2);

    let caught: unknown;
    try {
      await agentClient.acceptRun("session-1", "hello", "client-request-normal", {
        modelCredential,
        model,
        genuiSpecVersion: support.specVersion ?? undefined,
      });
    } catch (error) {
      caught = error;
    }
    expect(caught).toMatchObject({ status: 400, code: "genui_unavailable" });
    expect(isGenuiCapabilityChangeError(caught)).toBe(true);

    // ChatPage's catch handler performs exactly these two steps; the next
    // send renegotiates instead of reusing the stale v2 cache.
    invalidateGenuiSupport(model);
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: false,
      specVersion: null,
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).toEqual([
      "/api/v2/agent/models/capabilities",
      "/api/v2/agent/sessions/session-1/runs",
      "/api/v2/agent/models/capabilities",
    ]);
  });

  it("keeps the retry acceptRun error distinguishable and invalidates the same cache", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ schema_version: "1.0", genui: { spec_versions: [1, 2] } }),
      )
      .mockResolvedValueOnce(
        Response.json({ error: { code: "genui_unavailable" } }, { status: 400 }),
      )
      .mockResolvedValueOnce(
        Response.json({ schema_version: "1.0", genui: { spec_versions: [1] } }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const support = await resolveGenuiSupport(model);

    let caught: unknown;
    try {
      await agentClient.acceptRun("session-1", "hello", "client-request-retry", {
        modelCredential,
        model,
        genuiSpecVersion: support.specVersion ?? undefined,
        retryOfRunId: "run-failed-1",
      });
    } catch (error) {
      caught = error;
    }
    expect(caught).toMatchObject({ status: 400, code: "genui_unavailable" });
    expect(isGenuiCapabilityChangeError(caught)).toBe(true);
    const [, retryInit] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(JSON.parse(String(retryInit.body))).toMatchObject({
      retry_of_run_id: "run-failed-1",
      genui: { spec_version: 2 },
    });

    invalidateGenuiSupport(model);
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: true,
      specVersion: 1,
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("does not treat the attachment reference_type_unavailable code as a GenUI capability change", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json({ error: { code: "reference_type_unavailable" } }, { status: 400 }),
      ),
    );
    let caught: unknown;
    try {
      await agentClient.acceptRun("session-1", "hello", "client-request-attach", {
        modelCredential,
        model,
      });
    } catch (error) {
      caught = error;
    }
    expect(caught).toMatchObject({ status: 400, code: "reference_type_unavailable" });
    expect(isGenuiCapabilityChangeError(caught)).toBe(false);
  });

  it("selects v3 when advertised, never silently retries with v2 on genui_unavailable, and renegotiates to v2 on next send", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ schema_version: "1.0", genui: { spec_versions: [1, 2, 3] } }),
      )
      .mockResolvedValueOnce(
        Response.json({ error: { code: "genui_unavailable" } }, { status: 400 }),
      )
      .mockResolvedValueOnce(
        Response.json({ schema_version: "1.0", genui: { spec_versions: [1, 2] } }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const support = await resolveGenuiSupport(model);
    expect(support.specVersion).toBe(3);

    let caught: unknown;
    try {
      await agentClient.acceptRun("session-1", "hello v3", "client-request-v3", {
        modelCredential,
        model,
        genuiSpecVersion: support.specVersion ?? undefined,
      });
    } catch (error) {
      caught = error;
    }

    // Must throw immediately and NEVER silently retry with spec_version: 2.
    expect(caught).toMatchObject({ status: 400, code: "genui_unavailable" });
    expect(isGenuiCapabilityChangeError(caught)).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [, runInit] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(JSON.parse(String(runInit.body))).toMatchObject({
      genui: { spec_version: 3 },
    });

    // Only after explicit cache invalidation does the next send renegotiate to v2.
    invalidateGenuiSupport(model);
    await expect(resolveGenuiSupport(model)).resolves.toMatchObject({
      supported: true,
      specVersion: 2,
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
