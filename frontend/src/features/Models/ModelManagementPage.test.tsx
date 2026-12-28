import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  status: vi.fn(),
  redeem: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("@/services/v2/trial", () => ({
  trialService: {
    status: mocks.status,
    redeem: mocks.redeem,
  },
}));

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
import { DEFAULT_PROVIDER_CONFIG, useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";
import { ModelManagementPage } from "./ModelManagementPage";

const LOCAL_CAPS: DeploymentCapabilities = {
  deployment_mode: "local_single_user",
  trial_model: { available: false, paused: false },
  bangumi_sync: { available: true },
  personal_background_learning: { available: true },
  mcp_dynamic_registration: { available: true },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 14,
};

const CLOUD_CAPS: DeploymentCapabilities = {
  ...LOCAL_CAPS,
  deployment_mode: "server_multi_user",
  trial_model: { available: true, paused: false },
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

describe("ModelManagementPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetProviders();
    useTrialStore.getState().reset();
    useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    useChatModelStore.setState({ selection: null });
    vi.stubGlobal(
      "ResizeObserver",
      class ResizeObserverMock {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });

  it("renders cleanly when no official trial and no personal providers exist", () => {
    setCaps(LOCAL_CAPS);
    render(<ModelManagementPage />);

    expect(screen.queryByTestId("trial-model-section")).toBeNull();
    expect(screen.getByTestId("empty-providers-state")).toBeTruthy();
    expect(screen.getByTestId("add-provider-button")).toBeTruthy();
  });

  it("renders starry trial card and responsive two-column grid when multiple personal providers exist", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status.mockResolvedValueOnce({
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
    });
    useApiStore.setState((state) => ({
      config: {
        ...state.config,
        openai: { ...state.config.openai, enabled: true, apiKey: "placeholder" },
        deepseek: { ...state.config.deepseek, enabled: false, apiKey: "dummy" },
      },
    }));
    useChatModelStore.getState().setSelection("gpt-4o", "openai");

    render(<ModelManagementPage />);

    expect(screen.getByTestId("trial-starry-card")).toBeTruthy();
    const grid = screen.getByTestId("added-providers-grid");
    expect(grid.className).toContain("grid-cols-1");
    expect(grid.className).toContain("md:grid-cols-2");
    expect(screen.getByTestId("provider-row-openai").textContent).toContain("当前使用");
    expect(screen.getByTestId("provider-row-openai").textContent).toContain("已启用");
    expect(screen.getByTestId("provider-row-deepseek").textContent).toContain("未启用");
    await waitFor(() => expect(mocks.status).toHaveBeenCalledOnce());
  });

  it("opens 2-step modal, transitions to inline provider form without route jump, protects dirty drafts, and shows newly added provider after save", async () => {
    setCaps(LOCAL_CAPS);
    render(<ModelManagementPage />);

    fireEvent.click(screen.getByTestId("add-provider-button"));
    expect(await screen.findByTestId("add-provider-modal")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("搜索服务商"), {
      target: { value: "deepseek" },
    });

    expect(screen.getByTestId("provider-catalog-deepseek")).toBeTruthy();
    expect(screen.queryByTestId("provider-catalog-openai")).toBeNull();

    // Step 1 -> Step 2 inside the SAME modal (no navigation).
    fireEvent.click(screen.getByTestId("provider-catalog-deepseek"));
    expect(mocks.push).not.toHaveBeenCalled();
    expect(await screen.findByTestId("add-provider-modal-config")).toBeTruthy();
    expect(screen.getByTestId("provider-modal-back")).toBeTruthy();
    expect(screen.getByTestId("provider-settings-form-deepseek")).toBeTruthy();

    // Clean Step 2 -> back immediately returns to Step 1.
    fireEvent.click(screen.getByTestId("provider-modal-back"));
    expect(await screen.findByTestId("add-provider-modal")).toBeTruthy();

    // Enter Step 2 again, edit draft, verify dirty guard on back.
    fireEvent.click(screen.getByTestId("provider-catalog-deepseek"));
    const keyInput = await screen.findByPlaceholderText("输入 API Key");
    fireEvent.change(keyInput, { target: { value: "your-api-key" } });

    fireEvent.click(screen.getByTestId("provider-modal-back"));
    expect(
      await screen.findByTestId("provider-modal-discard-confirm"),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
    expect(screen.queryByTestId("provider-modal-discard-confirm")).toBeNull();

    // Save inside Step 2 -> modal closes cleanly and provider appears in list.
    fireEvent.click(screen.getByTestId("provider-save-draft"));

    await waitFor(() =>
      expect(screen.queryByTestId("add-provider-modal-config")).toBeNull(),
    );
    expect(screen.getByTestId("provider-row-deepseek")).toBeTruthy();
    expect(mocks.push).not.toHaveBeenCalled();

    // Clicking an already-added provider card STILL navigates to detail page.
    fireEvent.click(screen.getByRole("button", { name: "管理配置" }));
    expect(mocks.push).toHaveBeenCalledWith("/console/models/deepseek");
  });
});
