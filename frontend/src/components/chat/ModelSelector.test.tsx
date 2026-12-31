import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DeploymentCapabilities } from "@/services/v2/features";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { MANAGED_TRIAL_PROVIDER, useTrialStore } from "@/stores/useTrialStore";
import { ModelSelector } from "./ModelSelector";
import { ReasoningSelector } from "./ReasoningSelector";

const CLOUD_CAPS: DeploymentCapabilities = {
  deployment_mode: "server_multi_user",
  trial_model: { available: true, paused: false },
  bangumi_sync: { available: false },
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
  reasoning_policy: "high",
  granted_micro: 5_000_000,
  spent_micro: 460_000,
  reserved_micro: 0,
  available_micro: 4_540_000,
  status: "active",
  redeemed_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T01:00:00Z",
};

function clearByok() {
  const emptyConfig = Object.fromEntries(
    Object.entries(useApiStore.getState().config).map(([k, v]) => [
      k,
      { ...v, enabled: false, apiKey: "" },
    ]),
  ) as ReturnType<typeof useApiStore.getState>["config"];
  useApiStore.setState({ config: emptyConfig });
}

beforeEach(() => {
  clearByok();
  useTrialStore.getState().reset();
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities: CLOUD_CAPS,
      backendKey: "https://app.example.com",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
  useChatModelStore.setState({
    selection: { modelId: "deepseek-chat", provider: MANAGED_TRIAL_PROVIDER },
    reasoning: "auto",
    reasoningSelections: ["off", "auto", "high"],
    reasoningStatus: "ready",
  });
});

describe("ModelSelector & ReasoningSelector managed_trial locking", () => {
  it("renders a locked non-switchable button when only managed_trial is bound and hides ReasoningSelector", () => {
    useTrialStore.setState({ status: "ready", identityEpoch: 1, data: ACTIVE_TRIAL, error: null });
    const onChange = vi.fn();
    const onOpenSettings = vi.fn();

    render(
      <>
        <ModelSelector
          value="deepseek-chat"
          selectedProvider={MANAGED_TRIAL_PROVIDER}
          onChange={onChange}
          onOpenSettings={onOpenSettings}
        />
        <ReasoningSelector />
      </>,
    );

    const locked = screen.getByTestId("locked-trial-model");
    expect(locked.textContent).toContain("Trial DeepSeek（高思考）");
    expect(locked.getAttribute("aria-haspopup")).toBeNull();
    expect(screen.queryByRole("button", { name: /思考/ })).toBeNull();
    expect(onChange).not.toHaveBeenCalled();
  });

  it.each([
    ["off", "Trial DeepSeek（无思考）"],
    ["low", "Trial DeepSeek（低思考）"],
    ["high", "Trial DeepSeek（高思考）"],
    ["max", "Trial DeepSeek（最高思考）"],
    [null, "Trial DeepSeek"],
  ] as const)("renders reasoning label accurately for %s", (policy, expected) => {
    useTrialStore.setState({
      status: "ready",
      identityEpoch: 1,
      data: { ...ACTIVE_TRIAL, reasoning_policy: policy },
      error: null,
    });

    render(
      <ModelSelector
        value="deepseek-chat"
        selectedProvider={MANAGED_TRIAL_PROVIDER}
        onChange={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );

    const locked = screen.getByTestId("locked-trial-model");
    expect(locked.textContent).toBe(expected);
    if (policy === null) {
      expect(locked.textContent).not.toContain("无思考");
    }
  });

  it("never auto-switches from exhausted managed_trial to configured BYOK", () => {
    useTrialStore.setState({
      status: "ready",
      identityEpoch: 1,
      data: { ...ACTIVE_TRIAL, status: "exhausted", available_micro: 0 },
      error: null,
    });
    const config = useApiStore.getState().config;
    useApiStore.setState({
      config: {
        ...config,
        openai: { ...config.openai, enabled: true, apiKey: "sk-byok-key" },
      },
    });
    const onChange = vi.fn();

    render(
      <ModelSelector
        value="deepseek-chat"
        selectedProvider={MANAGED_TRIAL_PROVIDER}
        onChange={onChange}
        onOpenSettings={vi.fn()}
      />,
    );

    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "聊天模型" }).textContent).toContain(
      "Trial DeepSeek（高思考）",
    );
  });
});
