import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  redeem: vi.fn(),
  checkModelConnection: vi.fn(),
}));

vi.mock("@/services/v2/trial", () => ({
  trialService: {
    status: mocks.status,
    redeem: mocks.redeem,
  },
}));

vi.mock("@/services/agent/modelCheck", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/modelCheck")>();
  return {
    ...actual,
    checkModelConnection: mocks.checkModelConnection,
  };
});

vi.mock("@lobehub/icons", () => {
  const createIcon = () => ({ Avatar: () => null });
  return {
    Anthropic: createIcon(),
    Azure: createIcon(),
    DeepSeek: createIcon(),
    Google: createIcon(),
    Groq: createIcon(),
    Minimax: createIcon(),
    Mistral: createIcon(),
    Moonshot: createIcon(),
    Ollama: createIcon(),
    OpenAI: createIcon(),
    Perplexity: createIcon(),
    Qwen: createIcon(),
    Stepfun: createIcon(),
    Yi: createIcon(),
    Zhipu: createIcon(),
  };
});

import type { DeploymentCapabilities } from "@/services/v2/features";
import { ApiError } from "@/services/v2/http";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { DEFAULT_PROVIDER_CONFIG, useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";
import { ModelSettingsCard } from "./ModelSettingsCard";

const CLOUD_CAPS: DeploymentCapabilities = {
  deployment_mode: "server_multi_user",
  trial_model: { available: true, paused: false },
  bangumi_sync: { available: false },
  personal_background_learning: { available: false },
  mcp_dynamic_registration: { available: false },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 14,
};

const LOCAL_CAPS: DeploymentCapabilities = {
  ...CLOUD_CAPS,
  deployment_mode: "local_single_user",
  trial_model: { available: false, paused: false },
};

const UNBOUND_TRIAL: TrialStatusResponse = {
  service_enabled: true,
  paused: false,
  bound: false,
  profile: null,
  display_name: null,
  model_name: null,
  granted_micro: 0,
  spent_micro: 0,
  reserved_micro: 0,
  available_micro: 0,
  status: "unbound",
  redeemed_at: null,
  updated_at: null,
};

const BOUND_TRIAL: TrialStatusResponse = {
  service_enabled: true,
  paused: false,
  bound: true,
  profile: "deepseek_chat",
  display_name: "Trial DeepSeek",
  model_name: "deepseek-chat",
  granted_micro: 5_000_000,
  spent_micro: 100_000,
  reserved_micro: 0,
  available_micro: 4_900_000,
  status: "active",
  redeemed_at: "2026-12-26T00:00:00Z",
  updated_at: "2026-12-26T00:00:00Z",
};

function setCaps(capabilities: DeploymentCapabilities) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities,
      backendKey: "https://app.example.com",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
}

function resetProviders() {
  const empty = JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)) as typeof DEFAULT_PROVIDER_CONFIG;
  for (const key of Object.keys(empty) as Array<keyof typeof empty>) {
    empty[key].enabled = false;
    empty[key].apiKey = "";
  }
  useApiStore.setState({ config: empty });
}

describe("ModelSettingsCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetProviders();
    useTrialStore.getState().reset();
    useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    useChatModelStore.setState({ selection: null });
    vi.stubGlobal("location", { protocol: "https:" });
    vi.stubGlobal(
      "ResizeObserver",
      class ResizeObserverMock {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders non-blocking card with user-only credential boundary and no AI edit trigger", () => {
    setCaps(LOCAL_CAPS);
    render(
      <ModelSettingsCard
        sessionId="sess-1"
        cardId="card-1"
        mode="onboarding"
      />,
    );

    const card = screen.getByTestId("model-settings-card");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
    expect(screen.getByTestId("model-card-user-only-notice").textContent).toContain(
      "不支持 AI 代填凭据",
    );
    expect(screen.getByTestId("model-card-cost-hint").textContent).toContain(
      "费用与额度提示",
    );
    expect(screen.getByTestId("model-card-trial-unavailable-hint")).toBeTruthy();
  });

  it("saves personal model draft, verifies connectivity, and emits saved step outcome", async () => {
    setCaps(LOCAL_CAPS);
    mocks.checkModelConnection.mockResolvedValueOnce({
      schema_version: "1.0",
      status: "ok",
    });

    const onStepOutcome = vi.fn();
    render(
      <ModelSettingsCard
        sessionId="sess-1"
        cardId="card-byok"
        mode="onboarding"
        defaultProvider="deepseek"
        onStepOutcome={onStepOutcome}
      />,
    );

    fireEvent.click(screen.getByRole("switch", { name: "启用 DeepSeek" }));
    fireEvent.change(screen.getByPlaceholderText("输入 API Key"), {
      target: { value: "sk-user-only-key" },
    });

    // Draft edits never touch store before explicit save.
    expect(useApiStore.getState().config.deepseek.apiKey).toBe("");

    fireEvent.click(screen.getByTestId("provider-save-draft"));

    await waitFor(() =>
      expect(onStepOutcome).toHaveBeenCalledWith("saved", {
        channel: "byok",
        provider: "deepseek",
        modelName: "deepseek-flash",
      }),
    );
    expect(useApiStore.getState().config.deepseek.apiKey).toBe("sk-user-only-key");
    expect(document.body.textContent).not.toContain("sk-user-only-key");
  });

  it("switches to trial invite tab, emits unverified on step-2 failure, then saved on retest", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status
      .mockResolvedValueOnce(UNBOUND_TRIAL)
      .mockResolvedValueOnce(BOUND_TRIAL)
      .mockResolvedValueOnce(BOUND_TRIAL);
    mocks.redeem.mockResolvedValueOnce(BOUND_TRIAL);
    mocks.checkModelConnection
      .mockRejectedValueOnce(new ApiError(502, "provider_network_failed", "check"))
      .mockResolvedValueOnce({ schema_version: "1.0", status: "ok" });

    const onStepOutcome = vi.fn();
    render(
      <ModelSettingsCard
        sessionId="sess-2"
        cardId="card-trial"
        mode="onboarding"
        defaultTab="byok"
        onStepOutcome={onStepOutcome}
      />,
    );

    fireEvent.click(
      within(screen.getByTestId("model-card-tab-switcher")).getByText(
        "体验邀请码",
      ),
    );
    await waitFor(() =>
      expect(
        screen.getByPlaceholderText("输入体验邀请码（NEKO-XXXX-XXXX）"),
      ).toBeTruthy(),
    );

    fireEvent.change(
      screen.getByPlaceholderText("输入体验邀请码（NEKO-XXXX-XXXX）"),
      {
        target: { value: "NEKO-2345-6789" },
      },
    );
    fireEvent.click(screen.getByRole("button", { name: "兑换体验额度" }));

    await waitFor(() =>
      expect(onStepOutcome).toHaveBeenCalledWith("unverified", {
        channel: "trial",
        profile: "deepseek_chat",
        modelName: "deepseek-chat",
      }),
    );

    // Retest succeeds without re-redeeming.
    fireEvent.click(screen.getByTestId("trial-retest-connection"));
    await waitFor(() =>
      expect(onStepOutcome).toHaveBeenCalledWith("saved", {
        channel: "trial",
        profile: "deepseek_chat",
        modelName: "deepseek-chat",
      }),
    );
    expect(mocks.redeem).toHaveBeenCalledTimes(1);
  });

  it("supports explicit skip to manual mode and read-only historical replay", () => {
    setCaps(LOCAL_CAPS);
    const onStepOutcome = vi.fn();
    const { rerender } = render(
      <ModelSettingsCard
        sessionId="sess-3"
        cardId="card-skip"
        mode="onboarding"
        onStepOutcome={onStepOutcome}
      />,
    );

    fireEvent.click(screen.getByTestId("model-card-skip"));
    expect(onStepOutcome).toHaveBeenCalledWith("skipped", {
      channel: "none",
      modelName: null,
    });

    rerender(
      <ModelSettingsCard
        sessionId="sess-3"
        cardId="card-skip"
        readOnly
        readOnlySummary="已完成模型接入（DeepSeek）。"
      />,
    );
    expect(screen.getByText("已完成模型接入（DeepSeek）。")).toBeTruthy();
    expect(screen.queryByTestId("model-card-skip")).toBeNull();
    expect(screen.queryByTestId("provider-save-draft")).toBeNull();
  });
});
