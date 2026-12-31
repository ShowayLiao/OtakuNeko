import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  redeem: vi.fn(),
}));

vi.mock("@/services/v2/trial", () => ({
  trialService: {
    status: mocks.status,
    redeem: mocks.redeem,
  },
}));

import type { DeploymentCapabilities } from "@/services/v2/features";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { useAuthStore } from "./useAuthStore";
import { useFeatureStore } from "./useFeatureStore";
import {
  formatMicroCny,
  formatTrialReasoningLabel,
  trialRemainingPercent,
  useTrialStore,
} from "./useTrialStore";

const CLOUD_CAPS: DeploymentCapabilities = {
  deployment_mode: "server_multi_user",
  trial_model: { available: true, paused: false },
  bangumi_sync: { available: true },
  personal_background_learning: { available: false },
  mcp_dynamic_registration: { available: false },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 14,
};

const ACTIVE_TRIAL: TrialStatusResponse = {
  service_enabled: true,
  paused: false,
  bound: true,
  profile: "deepseek_chat",
  display_name: "Trial DeepSeek",
  model_name: "deepseek-chat",
  granted_micro: 5_000_000,
  spent_micro: 460_000,
  reserved_micro: 10_000,
  available_micro: 4_530_000,
  status: "active",
  redeemed_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T01:00:00Z",
};

function setCaps(capabilities: DeploymentCapabilities | null) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities,
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useTrialStore.getState().reset();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
});

describe("useTrialStore", () => {
  it("formats micro-units in CNY with floor precision and computes percentage", () => {
    expect(formatMicroCny(5_000_000)).toBe("¥5.00");
    expect(formatMicroCny(4_549_999)).toBe("¥4.54");
    expect(formatMicroCny(10_000)).toBe("¥0.01");
    expect(formatMicroCny(0)).toBe("¥0.00");
    expect(trialRemainingPercent(ACTIVE_TRIAL)).toBe(91);
    expect(trialRemainingPercent(null)).toBe(0);
  });

  it("skips network fetch when trial capability is unavailable", async () => {
    setCaps({ ...CLOUD_CAPS, trial_model: { available: false, paused: false } });
    const result = await useTrialStore.getState().load();
    expect(result).toBeNull();
    expect(mocks.status).not.toHaveBeenCalled();
  });

  it("loads, caches by identityEpoch, redeems, and resets cleanly", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status.mockResolvedValueOnce(ACTIVE_TRIAL);

    await useTrialStore.getState().load();
    expect(useTrialStore.getState().data).toEqual(ACTIVE_TRIAL);

    // Cached for same identityEpoch.
    await useTrialStore.getState().load();
    expect(mocks.status).toHaveBeenCalledTimes(1);

    // Redeem updates store immediately.
    const redeemed = { ...ACTIVE_TRIAL, available_micro: 5_000_000, spent_micro: 0 };
    mocks.redeem.mockResolvedValueOnce(redeemed);
    await useTrialStore.getState().redeem("otk1.code");
    expect(useTrialStore.getState().data?.available_micro).toBe(5_000_000);

    useTrialStore.getState().reset();
    expect(useTrialStore.getState().data).toBeNull();
    expect(useTrialStore.getState().status).toBe("idle");
  });

  it("formats trial reasoning policy labels cleanly", () => {
    expect(formatTrialReasoningLabel("off")).toBe("无思考");
    expect(formatTrialReasoningLabel("low")).toBe("低思考");
    expect(formatTrialReasoningLabel("high")).toBe("高思考");
    expect(formatTrialReasoningLabel("max")).toBe("最高思考");
    expect(formatTrialReasoningLabel(null)).toBeNull();
    expect(formatTrialReasoningLabel(undefined)).toBeNull();
  });
});
