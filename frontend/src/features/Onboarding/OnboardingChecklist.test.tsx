import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  settingsGet: vi.fn(),
  settingsUpdate: vi.fn(),
  libraryListItems: vi.fn(),
  planList: vi.fn(),
  progressGet: vi.fn(),
  trialStatus: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: {
    get: mocks.settingsGet,
    update: mocks.settingsUpdate,
  },
}));

vi.mock("@/services/v2/library", () => ({
  libraryService: { listItems: mocks.libraryListItems },
}));

vi.mock("@/services/v2/plans", () => ({
  planService: { list: mocks.planList },
}));

vi.mock("@/services/v2/progress", () => ({
  progressService: { get: mocks.progressGet },
}));

vi.mock("@/services/v2/trial", () => ({
  trialService: { status: mocks.trialStatus },
}));

import type { DeploymentCapabilities } from "@/services/v2/features";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { OnboardingChecklist, openOnboardingChecklist } from "./OnboardingChecklist";

function setCapabilities(capabilities: DeploymentCapabilities | null) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities,
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 0,
      stale: false,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  mocks.settingsGet.mockResolvedValue({
    settings: {
      onboarding: {
        dismissed: false,
        completed_at: null,
        skipped_steps: [],
        chat_disclosure_ack_version: null,
      },
    },
    revisions: {},
  });
  mocks.settingsUpdate.mockResolvedValue({});
  mocks.libraryListItems.mockResolvedValue({ items: [], next_cursor: null });
  mocks.planList.mockResolvedValue([]);
  mocks.trialStatus.mockResolvedValue({ bound: false, status: "unbound" });
});

describe("OnboardingChecklist", () => {
  it("shows trial invite and Bangumi actions only when server capabilities enable them", async () => {
    setCapabilities({
      deployment_mode: "server_multi_user",
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    render(<OnboardingChecklist />);

    await waitFor(() => expect(screen.getByTestId("onboarding-checklist")).toBeTruthy());
    expect(screen.getByText("1. 云账户已登录")).toBeTruthy();
    expect(screen.getByRole("button", { name: "授权 Bangumi 预览导入" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "输入体验邀请码" })).toBeTruthy();
  });

  it("hides trial and Bangumi actions in local mode and persists skip/dismiss/reopen", async () => {
    setCapabilities({
      deployment_mode: "local_single_user",
      trial_model: { available: false, paused: false },
      bangumi_sync: { available: false },
      personal_background_learning: { available: true },
      mcp_dynamic_registration: { available: true },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 0,
    });

    render(<OnboardingChecklist />);

    await waitFor(() => expect(screen.getByTestId("onboarding-checklist")).toBeTruthy());
    expect(screen.getByText("1. 本机账户已就绪")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "授权 Bangumi 预览导入" })).toBeNull();
    expect(screen.queryByRole("button", { name: "输入体验邀请码" })).toBeNull();

    const skipButtons = screen.getAllByRole("button", { name: "跳过" });
    fireEvent.click(skipButtons[0]);
    await waitFor(() =>
      expect(mocks.settingsUpdate).toHaveBeenCalledWith({
        onboarding: {
          dismissed: false,
          completed_at: null,
          skipped_steps: ["library"],
          chat_disclosure_ack_version: null,
        },
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "稍后再说" }));
    await waitFor(() => expect(screen.queryByTestId("onboarding-checklist")).toBeNull());

    act(() => openOnboardingChecklist());
    await waitFor(() => expect(screen.getByTestId("onboarding-checklist")).toBeTruthy());
  });
});
