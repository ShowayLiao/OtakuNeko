import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ list: vi.fn() }));

vi.mock("@/services/v2/features", () => ({
  featureService: { list: mocks.list },
}));

import type {
  FeatureAccess,
  FeatureListResponse,
} from "@/services/v2/features";
import { useFeatureStore } from "./useFeatureStore";

const listOf = (
  features: Array<{ id: string; access?: FeatureAccess }>,
): FeatureListResponse => ({
  features: features.map(({ id, access = "available" }) => ({
    id,
    version: 1,
    access,
  })),
});

beforeEach(() => {
  mocks.list.mockReset();
  useFeatureStore.getState().reset();
});

describe("useFeatureStore", () => {
  it("exposes features and access from a successful snapshot", async () => {
    mocks.list.mockResolvedValue(listOf([{ id: "data_sources" }]));

    await useFeatureStore.getState().load();

    const state = useFeatureStore.getState();
    expect(state.status).toBe("ready");
    expect(state.error).toBeNull();
    expect(state.hasFeature("data_sources")).toBe(true);
    expect(state.hasFeature("unknown_feature")).toBe(false);
    expect(state.getFeatureAccess("data_sources")).toBe("available");
    expect(state.getFeatureAccess("unknown_feature")).toBeNull();
    expect(state.canAccessFeature("data_sources")).toBe(true);
    expect(state.snapshot?.backendKey).toBe(window.location.origin);
  });

  it("treats an empty list as a real empty capability state", async () => {
    mocks.list.mockResolvedValue(listOf([]));

    await useFeatureStore.getState().load();

    const state = useFeatureStore.getState();
    expect(state.status).toBe("ready");
    expect(state.snapshot).not.toBeNull();
    expect(state.snapshot?.entries).toEqual([]);
    expect(state.hasFeature("data_sources")).toBe(false);
  });

  it("does not turn a failure into an empty capability list", async () => {
    mocks.list.mockRejectedValue(new Error("offline"));

    await useFeatureStore.getState().load();

    const state = useFeatureStore.getState();
    expect(state.status).toBe("error");
    expect(state.error).toBe("offline");
    expect(state.snapshot).toBeNull();
    expect(state.hasFeature("data_sources")).toBe(false);
  });

  it("keeps the last trusted snapshot when a refresh fails", async () => {
    mocks.list.mockResolvedValueOnce(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().load();

    mocks.list.mockRejectedValueOnce(new Error("offline"));
    await useFeatureStore.getState().load();

    const state = useFeatureStore.getState();
    expect(state.status).toBe("error");
    expect(state.hasFeature("data_sources")).toBe(true);
    expect(state.getFeatureAccess("data_sources")).toBe("available");
    expect(state.snapshot?.entries.map((feature) => feature.id)).toEqual([
      "data_sources",
    ]);
  });

  it("marks a snapshot stale on disconnect so it stops authorizing access", async () => {
    mocks.list.mockResolvedValue(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().load();
    expect(useFeatureStore.getState().canAccessFeature("data_sources")).toBe(true);

    useFeatureStore.getState().markStale();

    const state = useFeatureStore.getState();
    expect(state.snapshot?.stale).toBe(true);
    expect(state.hasFeature("data_sources")).toBe(true);
    expect(state.getFeatureAccess("data_sources")).toBe("available");
    expect(state.canAccessFeature("data_sources")).toBe(false);
  });

  it("exposes authentication_required and forbidden access without conflating them", async () => {
    mocks.list.mockResolvedValue(
      listOf([
        { id: "data_sources", access: "authentication_required" },
        { id: "admin_tools", access: "forbidden" },
      ]),
    );

    await useFeatureStore.getState().load();

    const state = useFeatureStore.getState();
    expect(state.hasFeature("admin_tools")).toBe(true);
    expect(state.getFeatureAccess("data_sources")).toBe("authentication_required");
    expect(state.canAccessFeature("data_sources")).toBe(false);
    expect(state.getFeatureAccess("admin_tools")).toBe("forbidden");
    expect(state.canAccessFeature("admin_tools")).toBe(false);
  });

  it("clears the snapshot on reset", async () => {
    mocks.list.mockResolvedValue(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().load();

    useFeatureStore.getState().reset();

    const state = useFeatureStore.getState();
    expect(state.status).toBe("idle");
    expect(state.snapshot).toBeNull();
    expect(state.hasFeature("data_sources")).toBe(false);
  });

  it("deduplicates concurrent load calls", async () => {
    mocks.list.mockResolvedValue(listOf([]));

    const first = useFeatureStore.getState().load();
    const second = useFeatureStore.getState().load();

    expect(mocks.list).toHaveBeenCalledTimes(1);
    await Promise.all([first, second]);
    expect(useFeatureStore.getState().status).toBe("ready");
  });

  it("refreshes after the first load", async () => {
    mocks.list.mockResolvedValueOnce(listOf([]));
    await useFeatureStore.getState().load();

    mocks.list.mockResolvedValueOnce(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().refresh();

    expect(mocks.list).toHaveBeenCalledTimes(2);
    expect(useFeatureStore.getState().hasFeature("data_sources")).toBe(true);
  });

  it("ignores an in-flight result that belongs to a reset identity", async () => {
    let resolveList!: (value: FeatureListResponse) => void;
    mocks.list.mockReturnValue(
      new Promise<FeatureListResponse>((resolve) => {
        resolveList = resolve;
      }),
    );

    const pending = useFeatureStore.getState().load();
    expect(useFeatureStore.getState().status).toBe("loading");

    useFeatureStore.getState().reset();
    resolveList(listOf([{ id: "data_sources" }]));
    await pending;

    const state = useFeatureStore.getState();
    expect(state.status).toBe("idle");
    expect(state.snapshot).toBeNull();
    expect(state.hasFeature("data_sources")).toBe(false);
  });

  it("drops a snapshot that belongs to another backend", async () => {
    useFeatureStore.setState({
      status: "ready",
      error: null,
      snapshot: {
        entries: [{ id: "data_sources", version: 1, access: "available" }],
        byId: new Map([
          [
            "data_sources",
            {
              id: "data_sources",
              version: 1,
              access: "available" as FeatureAccess,
            },
          ],
        ]),
        backendKey: "http://other-backend",
        capabilities: null,
        instanceId: null,
        identityEpoch: 0,
        stale: false,
      },
    });

    let resolveList!: (value: FeatureListResponse) => void;
    mocks.list.mockReturnValue(
      new Promise<FeatureListResponse>((resolve) => {
        resolveList = resolve;
      }),
    );
    const pending = useFeatureStore.getState().load();

    // 旧后端的快照在加载新后端能力时立即失效。
    expect(useFeatureStore.getState().snapshot).toBeNull();

    resolveList(listOf([]));
    await pending;
    expect(useFeatureStore.getState().hasFeature("data_sources")).toBe(false);
  });

  it("drops a snapshot that belongs to another backend instance", async () => {
    mocks.list.mockResolvedValueOnce(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().load();

    const { useConnectionStore } = await import("./useConnectionStore");
    useConnectionStore.setState({
      snapshot: {
        origin: window.location.origin,
        instanceId: "restarted-instance",
        state: "connected",
        generation: 1,
        lastSuccessfulCheckAt: Date.now(),
      },
    });

    mocks.list.mockResolvedValueOnce(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().refresh();

    // 快照被重新建立为当前实例，而不是沿用旧实例的键。
    expect(useFeatureStore.getState().snapshot?.instanceId).toBe(
      "restarted-instance",
    );
    useConnectionStore.setState({
      snapshot: {
        origin: window.location.origin,
        instanceId: null,
        state: "unknown",
        generation: 0,
        lastSuccessfulCheckAt: null,
      },
    });
  });

  it("parses deployment capabilities from /api/v2/features and clears on reset", async () => {
    mocks.list.mockResolvedValue({
      features: [{ id: "data_sources", version: 1, access: "available" }],
      deployment_mode: "server_multi_user",
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    await useFeatureStore.getState().load();

    expect(useFeatureStore.getState().getCapabilities()).toEqual({
      deployment_mode: "server_multi_user",
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    useFeatureStore.getState().reset();
    expect(useFeatureStore.getState().getCapabilities()).toBeNull();
  });

  it("keeps capabilities null when server omits deployment_mode", async () => {
    mocks.list.mockResolvedValue(listOf([{ id: "data_sources" }]));
    await useFeatureStore.getState().load();
    expect(useFeatureStore.getState().getCapabilities()).toBeNull();
  });
});
