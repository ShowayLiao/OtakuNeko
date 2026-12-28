import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  settingsGet: vi.fn(),
  settingsUpdate: vi.fn(),
  issueGrant: vi.fn(),
  revokeGrant: vi.fn(),
  checkModelConnection: vi.fn(),
  trialStatus: vi.fn(),
  trialRedeem: vi.fn(),
  getWebRetrievalConfig: vi.fn(),
  updateWebRetrievalConfig: vi.fn(),
  providerGet: vi.fn(),
  bangumiAccountStatus: vi.fn(),
  tmdbStatus: vi.fn(),
  httpRequest: vi.fn(),
  setAppearance: vi.fn(),
  setPrimaryColor: vi.fn(),
  setPreviewOverride: vi.fn(),
  clearPreviewOverride: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: {
    get: mocks.settingsGet,
    update: mocks.settingsUpdate,
    issueGrant: mocks.issueGrant,
    revokeGrant: mocks.revokeGrant,
  },
}));

vi.mock("@/services/agent/modelCheck", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/services/agent/modelCheck")>();
  return {
    ...actual,
    checkModelConnection: mocks.checkModelConnection,
  };
});

vi.mock("@/services/v2/trial", () => ({
  trialService: {
    status: mocks.trialStatus,
    redeem: mocks.trialRedeem,
  },
}));

vi.mock("@/services/agent/client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/services/agent/client")>();
  return {
    ...actual,
    agentClient: {
      ...actual.agentClient,
      getWebRetrievalConfig: mocks.getWebRetrievalConfig,
      updateWebRetrievalConfig: mocks.updateWebRetrievalConfig,
    },
  };
});

vi.mock("@/services/v2/providers", () => ({
  providerService: {
    get: mocks.providerGet,
    list: vi.fn().mockResolvedValue([]),
  },
}));

vi.mock("@/services/v2/bangumiAccount", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/services/v2/bangumiAccount")>();
  return {
    ...actual,
    bangumiAccountService: {
      get: mocks.bangumiAccountStatus,
      connect: vi.fn(),
      disconnect: vi.fn(),
      test: vi.fn(),
      startAuthorization: vi.fn(),
    },
  };
});

vi.mock("@/services/v2/http", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/http")>();
  return {
    ...actual,
    request: mocks.httpRequest,
  };
});

vi.mock("@/components/providers/LobeProvider", () => ({
  useAppTheme: () => ({
    appearance: "light",
    primaryColor: "#2c70ff",
    savedAppearance: "light",
    savedPrimaryColor: "#2c70ff",
    setAppearance: mocks.setAppearance,
    setPrimaryColor: mocks.setPrimaryColor,
    setPreviewOverride: mocks.setPreviewOverride,
    clearPreviewOverride: mocks.clearPreviewOverride,
  }),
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
import { ApiError } from "@/services/v2/http";
import type { OnboardingV2StepId } from "@/services/v2/types";
import { DEFAULT_PROVIDER_CONFIG, useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";
import {
  ConversationalOnboarding,
  ONBOARDING_EXPLORE_CARDS,
} from "./ConversationalOnboarding";
import { useOnboardingStore } from "./useOnboardingStore";

const CLOUD_ALL_AVAILABLE: DeploymentCapabilities = {
  deployment_mode: "server_multi_user",
  personal_tmdb: true,
  personal_bangumi: true,
  trial_model: { available: true, paused: false },
  bangumi_sync: { available: true },
  personal_background_learning: { available: false },
  mcp_dynamic_registration: { available: false },
  web_retrieval: { available: true, billing_mode: "user_self_billed" },
  conversation_retention_days: 14,
};

function setFeatureSnapshot(
  capabilities: DeploymentCapabilities | null,
  options?: { stale?: boolean; identityEpoch?: number },
) {
  useFeatureStore.setState({
    status: capabilities ? "ready" : "error",
    error: capabilities ? null : "failed",
    snapshot: capabilities
      ? {
          entries: [],
          byId: new Map([["data_sources", { access: "available" }]]) as never,
          capabilities,
          backendKey: "https://app.example.com",
          instanceId: null,
          identityEpoch: options?.identityEpoch ?? 1,
          stale: options?.stale ?? false,
        }
      : null,
  });
}

function resetProviders() {
  const empty = JSON.parse(
    JSON.stringify(DEFAULT_PROVIDER_CONFIG),
  ) as typeof DEFAULT_PROVIDER_CONFIG;
  for (const key of Object.keys(empty) as Array<keyof typeof empty>) {
    empty[key].enabled = false;
    empty[key].apiKey = "";
  }
  useApiStore.setState({ config: empty });
}

function expectNoCredentialsInOnboardingPayload(payload: unknown) {
  const serialized = JSON.stringify(payload).toLowerCase();
  expect(serialized).not.toContain("apikey");
  expect(serialized).not.toContain("api_key");
  expect(serialized).not.toContain("sk-");
  expect(serialized).not.toContain("token");
  expect(serialized).not.toContain("password");
  expect(serialized).not.toContain("invite_code");
  expect(serialized).not.toContain("neko-");
}

function makeWebRetrievalConfig() {
  return {
    deployment: {
      owner_managed: true,
      feature_enabled: true,
      configured: false,
      paused: false,
      revision: 1,
      billed_principal: "user",
      parameters: {
        max_calls_per_run: 5,
        default_search_results: 5,
      },
      parameter_limits: {
        max_calls_per_run: { min: 1, max: 8 },
        default_search_results: { min: 1, max: 10 },
      },
    },
  } as never;
}

beforeEach(() => {
  vi.clearAllMocks();
  resetProviders();
  useOnboardingStore.getState().resetForEpoch(1);
  useTrialStore.getState().reset();
  useChatModelStore.setState({ selection: null });
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  setFeatureSnapshot(CLOUD_ALL_AVAILABLE);

  mocks.settingsGet.mockResolvedValue({
    settings: {
      privacy: { memory: false, activity: false, analytics: false },
      web_retrieval: { allow_paid_calls: false, confirm_each_call: true },
      onboarding: {
        dismissed: false,
        completed_at: null,
        skipped_steps: [],
        chat_disclosure_ack_version: null,
      },
    },
    revisions: {},
  });
  mocks.settingsUpdate.mockResolvedValue({
    settings: {
      theme: "light",
      primary_color: "#2c70ff",
      privacy: { memory: false, activity: false, analytics: false },
      web_retrieval: { allow_paid_calls: false, confirm_each_call: true },
    },
    revisions: {},
  });
  mocks.trialStatus.mockResolvedValue({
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
  mocks.getWebRetrievalConfig.mockResolvedValue(makeWebRetrievalConfig());
  mocks.bangumiAccountStatus.mockResolvedValue({
    provider: "bangumi",
    source_id: "bangumi.account",
    source_enabled: true,
    oauth_available: false,
    oauth_hint: "尚未配置 OAuth 应用",
    auth: {
      required: true,
      status: "disconnected",
      methods: ["access_token"],
      oauth_available: false,
      oauth_hint: "尚未配置 OAuth 应用",
      binding_id: null,
      identity: null,
      method: null,
      last_checked_at: null,
      last_check_status: null,
      last_error_code: null,
    },
  });
  mocks.httpRequest.mockResolvedValue({ configured: false });
  vi.stubGlobal(
    "ResizeObserver",
    class ResizeObserverMock {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("ConversationalOnboarding (P4 #58 A1–A15)", () => {
  it("A1: renders Act 1 centered welcome and allows deferring AI without marking completed or probing", async () => {
    const onPause = vi.fn();
    render(
      <ConversationalOnboarding
        sessionId="s1"
        onPrefillPrompt={vi.fn()}
        onPause={onPause}
      />,
    );

    const root = screen.getByTestId("conversational-onboarding");
    expect(root.getAttribute("data-onboarding-act")).toBe("welcome");
    expect(screen.getByTestId("model-settings-card")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /开始引导|开始/ })).toBeNull();
    expect(
      screen
        .getByTestId("onboarding-act-welcome")
        .querySelector("[data-mascot-position='center']"),
    ).toBeTruthy();

    fireEvent.click(screen.getByTestId("onboarding-defer-model"));

    await waitFor(() =>
      expect(mocks.settingsUpdate).toHaveBeenCalledTimes(1),
    );
    const payload = mocks.settingsUpdate.mock.calls[0][0];
    expect(payload.onboarding.schema_version).toBe(2);
    expect(payload.onboarding.phase).toBe("paused");
    expect(payload.onboarding.completed_at).toBeNull();
    expect(mocks.checkModelConnection).not.toHaveBeenCalled();
    expect(onPause).toHaveBeenCalledTimes(1);
    expectNoCredentialsInOnboardingPayload(payload);
  });

  it("A2–A5: keeps unverified/probing/failed in Act 1 and auto-transitions to Act 2 only when ready", async () => {
    setFeatureSnapshot({
      ...CLOUD_ALL_AVAILABLE,
      trial_model: { available: false, paused: false },
    });

    const { rerender } = render(
      <ConversationalOnboarding
        sessionId="s2"
        onPrefillPrompt={vi.fn()}
      />,
    );

    for (const [readiness, testId] of [
      ["saved_unverified", "onboarding-model-saved-unverified"],
      ["trial_bound_unverified", "onboarding-model-trial-unverified"],
      ["probing", "onboarding-model-probing"],
      ["failed", "onboarding-model-failed"],
    ] as const) {
      act(() => {
        useOnboardingStore.getState().setModelReadiness(readiness);
      });
      rerender(
        <ConversationalOnboarding
          sessionId="s2"
          onPrefillPrompt={vi.fn()}
        />,
      );
      expect(
        screen.getByTestId("conversational-onboarding").getAttribute("data-onboarding-act"),
      ).toBe("welcome");
      expect(screen.getByTestId(testId)).toBeTruthy();
    }

    // Complete real BYOK probe via ModelSettingsCard -> auto-transitions to Act 2 with NO start button.
    mocks.checkModelConnection.mockResolvedValueOnce({
      schema_version: "1.0",
      status: "ok",
    });

    fireEvent.click(screen.getByRole("switch", { name: "启用 DeepSeek" }));
    fireEvent.change(screen.getByPlaceholderText("输入 API Key"), {
      target: { value: "sk-probe-verified-key" },
    });
    fireEvent.click(screen.getByTestId("provider-save-draft"));

    await waitFor(() =>
      expect(
        screen
          .getByTestId("conversational-onboarding")
          .getAttribute("data-onboarding-act"),
      ).toBe("steps"),
    );
    expect(useOnboardingStore.getState().modelReadiness).toBe("ready");
    expect(screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step")).toBe(
      "appearance",
    );
  });

  it("A6 & A10: auto-greets, follows fixed 5-step order with one card at a time, and exposes zero AI edit/save tools", async () => {
    useOnboardingStore.getState().setModelReadiness("ready");
    render(
      <ConversationalOnboarding
        sessionId="s3"
        onPrefillPrompt={vi.fn()}
        initialWebRetrievalConfig={makeWebRetrievalConfig()}
        initialWebRetrievalPreferences={{
          allow_paid_calls: false,
          confirm_each_call: true,
        }}
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
      />,
    );

    expect(
      screen
        .getByTestId("onboarding-act-steps")
        .querySelector("[data-mascot-position='avatar']"),
    ).toBeTruthy();
    expect(screen.getByTestId("onboarding-step-greeting").textContent?.length).toBeGreaterThan(0);

    const chips = Array.from(
      screen.getByTestId("onboarding-step-track").querySelectorAll("li"),
    ).map((el) => el.getAttribute("data-step-id"));
    expect(chips).toEqual([
      "appearance",
      "bangumi",
      "tmdb",
      "web_search",
      "memory",
    ]);

    // Only appearance card is mounted on step 1; zero AI edit triggers.
    expect(screen.getByTestId("appearance-settings-card")).toBeTruthy();
    expect(screen.queryByTestId("data-source-settings-card-bangumi")).toBeNull();
    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
    expect(
      screen.getByTestId("appearance-settings-card").getAttribute("data-blocks-composer"),
    ).toBe("false");
  });

  it("A7: follow-up Q&A is non-blocking, keeps form draft intact, does not advance step, and drops late replies after step change", async () => {
    let resolveLateReply: ((text: string) => void) | undefined;
    const onSendFollowUp = vi.fn().mockImplementation(
      () =>
        new Promise<string>((resolve) => {
          resolveLateReply = resolve;
        }),
    );

    useOnboardingStore.getState().setModelReadiness("ready");
    render(
      <ConversationalOnboarding
        sessionId="s4"
        onPrefillPrompt={vi.fn()}
        onSendFollowUp={onSendFollowUp}
      />,
    );

    // Toggle appearance draft without applying.
    const darkOption = screen.getByText("深色");
    fireEvent.click(darkOption);
    expect(screen.getByTestId("appearance-diff-mode")).toBeTruthy();

    // Ask follow-up question while card is open.
    fireEvent.change(screen.getByTestId("onboarding-followup-input"), {
      target: { value: "这步会收费吗？" },
    });
    fireEvent.click(screen.getByTestId("onboarding-followup-send"));

    // Immediate local help answer appears from shared helpContent.ts.
    await waitFor(() =>
      expect(screen.getByTestId("onboarding-followup-reply")).toBeTruthy(),
    );
    expect(screen.getByTestId("onboarding-followup-reply").textContent).toContain("免费");

    // Draft diff preserved, step NOT advanced, zero settingsService.update calls.
    expect(screen.getByTestId("appearance-diff-mode")).toBeTruthy();
    expect(
      screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
    ).toBe("appearance");
    expect(mocks.settingsUpdate).not.toHaveBeenCalled();

    // Now advance to bangumi BEFORE the remote follow-up reply resolves.
    fireEvent.click(screen.getByTestId("appearance-onboarding-skip"));
    await waitFor(() =>
      expect(
        screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
      ).toBe("bangumi"),
    );

    // Late reply from step 1 resolves — MUST be discarded and not shown on step 2.
    await act(async () => {
      resolveLateReply?.("来自外观步骤的迟到回复");
      await Promise.resolve();
    });
    expect(screen.queryByTestId("onboarding-followup-reply")).toBeNull();
    expect(screen.queryByText("来自外观步骤的迟到回复")).toBeNull();
  });

  it("A8: pauses/resumes exact step, distinguishes server-confirmed unavailable from load failure, and resets on account switch", async () => {
    useOnboardingStore.getState().setModelReadiness("ready");
    const { rerender } = render(
      <ConversationalOnboarding
        sessionId="s5"
        onPrefillPrompt={vi.fn()}
      />,
    );

    // Skip appearance -> on bangumi.
    fireEvent.click(screen.getByTestId("appearance-onboarding-skip"));
    await waitFor(() =>
      expect(
        screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
      ).toBe("bangumi"),
    );

    // Pause -> preserves bangumi.
    fireEvent.click(screen.getByTestId("onboarding-pause"));
    await waitFor(() =>
      expect(screen.getByTestId("onboarding-paused-bar")).toBeTruthy(),
    );
    expect(useOnboardingStore.getState().v2CurrentStep).toBe("bangumi");
    expect(useOnboardingStore.getState().v2Phase).toBe("paused");

    // Resume -> restores bangumi.
    fireEvent.click(screen.getByTestId("onboarding-resume"));
    await waitFor(() =>
      expect(
        screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
      ).toBe("bangumi"),
    );

    // Load failure (stale snapshot) MUST NOT auto-mark unavailable or complete!
    act(() => {
      setFeatureSnapshot(
        {
          ...CLOUD_ALL_AVAILABLE,
          personal_bangumi: false,
          personal_tmdb: false,
        },
        { stale: true },
      );
    });
    rerender(
      <ConversationalOnboarding
        sessionId="s5"
        onPrefillPrompt={vi.fn()}
      />,
    );
    expect(
      screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
    ).toBe("bangumi");
    expect(useOnboardingStore.getState().v2Steps.bangumi?.status).not.toBe(
      "unavailable",
    );

    // Fresh snapshot confirming unavailable -> auto-records unavailable (source="server") and skips bangumi + tmdb.
    act(() => {
      setFeatureSnapshot(
        {
          ...CLOUD_ALL_AVAILABLE,
          personal_bangumi: false,
          personal_tmdb: false,
        },
        { stale: false },
      );
    });
    await waitFor(() =>
      expect(
        screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
      ).toBe("web_search"),
    );
    expect(useOnboardingStore.getState().v2Steps.bangumi?.status).toBe("unavailable");
    expect(useOnboardingStore.getState().v2Steps.bangumi?.source).toBe("server");
    expect(useOnboardingStore.getState().v2Steps.tmdb?.status).toBe("unavailable");
    expect(useOnboardingStore.getState().v2Steps.tmdb?.source).toBe("server");
    expect(screen.getByTestId("onboarding-unavailable-notices")).toBeTruthy();

    // Account switch resets store and local transient state cleanly.
    act(() => {
      useAuthStore.setState({ identityEpoch: 2 });
      useOnboardingStore.getState().resetForEpoch(2);
    });
    rerender(
      <ConversationalOnboarding
        sessionId="s5"
        onPrefillPrompt={vi.fn()}
      />,
    );
    expect(
      screen.getByTestId("conversational-onboarding").getAttribute("data-onboarding-act"),
    ).toBe("welcome");
    expect(useOnboardingStore.getState().v2Steps).toEqual({});
    expect(useOnboardingStore.getState().modelReadiness).toBe("none");
  });

  it("A9: blocks completion on failed/unverified/dismissed and ignores library/message events", async () => {
    const store = useOnboardingStore.getState();
    store.setModelReadiness("ready");

    // Business actions alone never advance v2 steps.
    act(() => {
      store.markCollected("葬送的芙莉莲");
      store.markPlanned();
      store.markFirstMessageSent();
      store.markTmdbConfigured(true);
    });
    expect(useOnboardingStore.getState().v2Steps).toEqual({});
    expect(useOnboardingStore.getState().isV2Complete()).toBe(false);

    // Terminal statuses advance first 4 steps; failed/unverified on step 5 blocks completion.
    await act(async () => {
      await useOnboardingStore.getState().recordStepOutcome("appearance", "kept_current", "user");
      await useOnboardingStore.getState().recordStepOutcome("bangumi", "skipped", "user");
      await useOnboardingStore.getState().recordStepOutcome("tmdb", "unavailable", "server");
      await useOnboardingStore.getState().recordStepOutcome("web_search", "saved", "user");
      await useOnboardingStore.getState().recordStepOutcome("memory", "failed", "user");
    });
    expect(useOnboardingStore.getState().isV2Complete()).toBe(false);
    expect(useOnboardingStore.getState().v2CurrentStep).toBe("memory");
    expect(useOnboardingStore.getState().v2Phase).toBe("in_progress");

    await act(async () => {
      await useOnboardingStore.getState().recordStepOutcome("memory", "unverified", "user");
    });
    expect(useOnboardingStore.getState().isV2Complete()).toBe(false);
    expect(useOnboardingStore.getState().v2CurrentStep).toBe("memory");

    await act(async () => {
      await useOnboardingStore.getState().recordStepOutcome("memory", "dismissed", "user");
    });
    expect(useOnboardingStore.getState().isV2Complete()).toBe(false);
    expect(useOnboardingStore.getState().v2Phase).toBe("paused");
  });

  it("A12–A15: reaches Act 3 only after all 5 steps skipped, prefills draft with replace confirm, respects legacy v1 and reduced motion", async () => {
    const onPrefillPrompt = vi.fn();
    useOnboardingStore.getState().setModelReadiness("ready");

    const { rerender } = render(
      <ConversationalOnboarding
        sessionId="s6"
        currentDraft=""
        onPrefillPrompt={onPrefillPrompt}
        initialWebRetrievalConfig={makeWebRetrievalConfig()}
        initialWebRetrievalPreferences={{
          allow_paid_calls: false,
          confirm_each_call: true,
        }}
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
        reducedMotion
      />,
    );

    const root = screen.getByTestId("conversational-onboarding");
    expect(root.getAttribute("data-reduced-motion")).toBe("true");
    expect(
      root.querySelector("[data-neko-play='still']"),
    ).toBeTruthy();

    // Skip all 5 steps sequentially: appearance -> bangumi -> tmdb -> web_search -> memory.
    const skipButtons = [
      "appearance-onboarding-skip",
      "data-source-onboarding-skip",
      "data-source-onboarding-skip",
      "web-retrieval-onboarding-skip",
      "memory-onboarding-skip",
    ] as const;

    const expectedOrder: OnboardingV2StepId[] = [
      "appearance",
      "bangumi",
      "tmdb",
      "web_search",
      "memory",
    ];

    for (let i = 0; i < skipButtons.length; i++) {
      expect(
        screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
      ).toBe(expectedOrder[i]);
      expect(screen.queryByTestId("onboarding-act-explore")).toBeNull();
      fireEvent.click(screen.getByTestId(skipButtons[i]));
      if (i < skipButtons.length - 1) {
        await waitFor(() =>
          expect(
            screen.getByTestId("onboarding-act-steps").getAttribute("data-active-step"),
          ).toBe(expectedOrder[i + 1]),
        );
      }
    }

    // All 5 terminal -> Act 3 exploration cards appear with mascot back to center.
    await waitFor(() =>
      expect(screen.getByTestId("onboarding-act-explore")).toBeTruthy(),
    );
    expect(
      screen
        .getByTestId("onboarding-act-explore")
        .querySelector("[data-mascot-position='center']"),
    ).toBeTruthy();
    expect(ONBOARDING_EXPLORE_CARDS).toHaveLength(4);
    expect(screen.getByText("搜索作品")).toBeTruthy();
    expect(screen.getByText("分析我的喜好")).toBeTruthy();
    expect(screen.getByText("添加作品到收藏")).toBeTruthy();
    expect(screen.getByText("加入时间表")).toBeTruthy();

    // Verify zero credentials ever persisted across all onboarding PATCH calls.
    for (const call of mocks.settingsUpdate.mock.calls) {
      expectNoCredentialsInOnboardingPayload(call[0]);
    }

    // Empty draft -> clicking card calls onPrefillPrompt directly.
    fireEvent.click(screen.getByTestId("explore-card-search"));
    expect(onPrefillPrompt).toHaveBeenCalledTimes(1);
    expect(onPrefillPrompt).toHaveBeenCalledWith(ONBOARDING_EXPLORE_CARDS[0].prompt);

    // Non-empty draft -> shows inline replace confirm first.
    rerender(
      <ConversationalOnboarding
        sessionId="s6"
        currentDraft="我还没发出的问题草稿"
        onPrefillPrompt={onPrefillPrompt}
        reducedMotion
      />,
    );
    fireEvent.click(screen.getByTestId("explore-card-taste"));
    expect(screen.getByTestId("explore-draft-replace-confirm")).toBeTruthy();
    expect(onPrefillPrompt).toHaveBeenCalledTimes(1);

    // Keep draft cancels replacement.
    fireEvent.click(screen.getByTestId("explore-keep-draft"));
    expect(screen.queryByTestId("explore-draft-replace-confirm")).toBeNull();
    expect(onPrefillPrompt).toHaveBeenCalledTimes(1);

    // Confirm replace invokes onPrefillPrompt.
    fireEvent.click(screen.getByTestId("explore-card-taste"));
    fireEvent.click(screen.getByTestId("explore-confirm-replace"));
    expect(onPrefillPrompt).toHaveBeenCalledTimes(2);
    expect(onPrefillPrompt).toHaveBeenLastCalledWith(ONBOARDING_EXPLORE_CARDS[1].prompt);

    // Legacy v1 suppressed user does not get force-reopened unless forceOpen is true.
    useOnboardingStore.getState().resetForEpoch(3);
    useOnboardingStore.setState({
      onboarding: {
        dismissed: false,
        completed_at: "2026-12-01T00:00:00Z",
        skipped_steps: [],
        chat_disclosure_ack_version: null,
      },
    });
    rerender(
      <ConversationalOnboarding
        sessionId="s6"
        onPrefillPrompt={onPrefillPrompt}
      />,
    );
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();

    rerender(
      <ConversationalOnboarding
        sessionId="s6"
        forceOpen
        onPrefillPrompt={onPrefillPrompt}
      />,
    );
    expect(screen.getByTestId("conversational-onboarding")).toBeTruthy();
  });

  it("A4: trial probe failure after redeem emits unverified and keeps user in Act 1", async () => {
    mocks.trialStatus.mockResolvedValue({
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
    mocks.trialRedeem.mockResolvedValueOnce({
      service_enabled: true,
      paused: false,
      bound: true,
      profile: "deepseek_chat",
      display_name: "Trial DeepSeek",
      model_name: "deepseek-chat",
      granted_micro: 5_000_000,
      spent_micro: 0,
      reserved_micro: 0,
      available_micro: 5_000_000,
      status: "active",
      redeemed_at: "2026-12-26T00:00:00Z",
      updated_at: "2026-12-26T00:00:00Z",
    });
    mocks.checkModelConnection.mockRejectedValueOnce(
      new ApiError(502, "provider_network_failed", "check"),
    );

    render(
      <ConversationalOnboarding
        sessionId="s7"
        onPrefillPrompt={vi.fn()}
      />,
    );

    await waitFor(() =>
      expect(
        screen.getByPlaceholderText("输入体验邀请码（NEKO-XXXX-XXXX）"),
      ).toBeTruthy(),
    );
    fireEvent.change(
      screen.getByPlaceholderText("输入体验邀请码（NEKO-XXXX-XXXX）"),
      { target: { value: "NEKO-2345-6789" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "兑换体验额度" }));

    await waitFor(() =>
      expect(useOnboardingStore.getState().modelReadiness).toBe(
        "trial_bound_unverified",
      ),
    );
    expect(
      screen
        .getByTestId("conversational-onboarding")
        .getAttribute("data-onboarding-act"),
    ).toBe("welcome");
    expect(screen.getByTestId("onboarding-model-trial-unverified")).toBeTruthy();
  });
});
