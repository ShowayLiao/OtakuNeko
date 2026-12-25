import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  settingsGet: vi.fn(),
  settingsUpdate: vi.fn(),
  libraryListItems: vi.fn(),
  planList: vi.fn(),
  progressGet: vi.fn(),
  trialStatus: vi.fn(),
  httpRequest: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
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

vi.mock("@/services/v2/http", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/http")>();
  return {
    ...actual,
    request: mocks.httpRequest,
  };
});

import type { DeploymentCapabilities } from "@/services/v2/features";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";
import {
  OnboardingChecklist,
  openOnboardingChecklist,
} from "./OnboardingChecklist";
import { OnboardingContextBanner } from "./OnboardingContextBanner";
import { useOnboardingStore } from "./useOnboardingStore";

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
      identityEpoch: 1,
      stale: false,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useOnboardingStore.getState().resetForEpoch(0);
  useTrialStore.getState().reset();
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
  mocks.httpRequest.mockResolvedValue({ configured: false });
});

describe("Onboarding redesign", () => {
  it("shows roadmap welcome modal, TMDB tutorial, and keeps Bangumi subflow alive", async () => {
    setCapabilities({
      deployment_mode: "server_multi_user",
      personal_tmdb: true,
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    render(
      <>
        <OnboardingChecklist />
        <OnboardingContextBanner slot="collections" />
      </>,
    );

    await waitFor(() =>
      expect(screen.getByTestId("onboarding-checklist")).toBeTruthy(),
    );
    expect(screen.getByText(/可选：配置 TMDB 电影\/剧集检索/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /开始引导/ }));
    expect(mocks.push).toHaveBeenCalledWith("/collections");

    // Dock pill appears after starting.
    const pill = screen.getByTestId("onboarding-dock-pill");
    expect(pill.textContent).toContain("0/3");

    // Collections banner shows Bangumi option and does NOT dismiss onboarding.
    fireEvent.click(screen.getByRole("button", { name: "授权 Bangumi 预览导入" }));
    expect(mocks.push).toHaveBeenCalledWith("/console/settings/data-sources");
    expect(useOnboardingStore.getState().activeSubflow).toBe("bangumi");
    expect(useOnboardingStore.getState().onboarding.dismissed).toBe(false);

    // Expanding Dock reveals both Bangumi & TMDB 3-step setup tutorials.
    fireEvent.click(pill);
    expect(screen.getByTestId("bangumi-setup-tutorial")).toBeTruthy();
    expect(screen.getByTestId("tmdb-setup-tutorial")).toBeTruthy();
    const expandButtons = screen.getAllByRole("button", { name: "展开 3 步教程" });
    fireEvent.click(expandButtons[0]);
    expect(screen.getByText(/next\.bgm\.tv\/demo\/access-token/)).toBeTruthy();
    fireEvent.click(expandButtons[1]);
    expect(screen.getByText(/API Read Access Token/)).toBeTruthy();

    // Completing steps updates progress badge to 2/3.
    act(() => {
      window.dispatchEvent(
        new CustomEvent("guide:collected", { detail: { title: "葬送的芙莉莲" } }),
      );
      window.dispatchEvent(new Event("guide:planned"));
    });
    expect(pill.textContent).toContain("2/3");

    fireEvent.click(screen.getByRole("button", { name: /个人 TMDB 电影\/剧集检索/ }));
    expect(mocks.push).toHaveBeenCalledWith(
      "/console/integrations/mcp/server/otakuneko-tmdb",
    );
  });

  it("routes the optional TMDB welcome entry to the TMDB tool detail", async () => {
    setCapabilities({
      deployment_mode: "server_multi_user",
      personal_tmdb: true,
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });
    render(<OnboardingChecklist />);

    const row = await screen.findByRole("button", {
      name: /可选：配置 TMDB 电影\/剧集检索/,
    });
    fireEvent.click(row);
    expect(mocks.push).toHaveBeenCalledWith(
      "/console/integrations/mcp/server/otakuneko-tmdb",
    );
  });

  it("hides trial/Bangumi in local mode, persists skip/dismiss, and reopens dock", async () => {
    setCapabilities({
      deployment_mode: "local_single_user",
      personal_tmdb: false,
      trial_model: { available: false, paused: false },
      bangumi_sync: { available: false },
      personal_background_learning: { available: true },
      mcp_dynamic_registration: { available: true },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 0,
    });

    render(
      <>
        <OnboardingChecklist />
        <OnboardingContextBanner slot="collections" />
      </>,
    );

    await waitFor(() =>
      expect(screen.getByTestId("onboarding-checklist")).toBeTruthy(),
    );
    expect(screen.queryByText(/可选：配置 TMDB/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /开始引导/ }));
    expect(
      screen.queryByRole("button", { name: "授权 Bangumi 预览导入" }),
    ).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "跳过" }));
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

    fireEvent.click(screen.getByTestId("onboarding-dock-pill"));
    fireEvent.click(screen.getByRole("button", { name: "关闭新手引导" }));
    await waitFor(() =>
      expect(screen.queryByTestId("onboarding-checklist")).toBeNull(),
    );

    act(() => openOnboardingChecklist());
    await waitFor(() =>
      expect(screen.getByTestId("onboarding-checklist")).toBeTruthy(),
    );
  });

  it("derives TMDB configured status from server on reload", async () => {
    mocks.httpRequest.mockResolvedValue({ configured: true });
    setCapabilities({
      deployment_mode: "server_multi_user",
      personal_tmdb: true,
      trial_model: { available: false, paused: false },
      bangumi_sync: { available: false },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    render(<OnboardingChecklist />);

    await waitFor(() =>
      expect(screen.getByTestId("onboarding-checklist")).toBeTruthy(),
    );
    expect(mocks.httpRequest).toHaveBeenCalledWith("/tmdb/credential");
    expect(screen.getByText("已配置 →")).toBeTruthy();
  });

  it.each([
    { label: "dismissed", dismissed: true, completed_at: null },
    { label: "completed", dismissed: false, completed_at: "2026-12-20T00:00:00Z" },
  ])("short-circuits derived requests when onboarding is $label", async ({ dismissed, completed_at }) => {
    mocks.settingsGet.mockResolvedValue({
      settings: {
        onboarding: {
          dismissed,
          completed_at,
          skipped_steps: [],
          chat_disclosure_ack_version: null,
        },
      },
      revisions: {},
    });
    setCapabilities({
      deployment_mode: "server_multi_user",
      personal_tmdb: true,
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    render(<OnboardingChecklist />);

    await waitFor(() => expect(useOnboardingStore.getState().loaded).toBe(true));
    expect(mocks.settingsGet).toHaveBeenCalledTimes(1);
    expect(mocks.libraryListItems).not.toHaveBeenCalled();
    expect(mocks.planList).not.toHaveBeenCalled();
    expect(mocks.trialStatus).not.toHaveBeenCalled();
    expect(mocks.httpRequest).not.toHaveBeenCalled();
    expect(mocks.progressGet).not.toHaveBeenCalled();
    expect(useOnboardingStore.getState().welcomeOpen).toBe(false);
  });

  it("does not repeat derived requests when the capability snapshot is republished unchanged", async () => {
    const cloud = {
      deployment_mode: "server_multi_user" as const,
      personal_tmdb: true,
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" as const },
      conversation_retention_days: 14,
    };
    setCapabilities(cloud);
    render(<OnboardingChecklist />);

    await waitFor(() => expect(useOnboardingStore.getState().loaded).toBe(true));
    expect(mocks.settingsGet).toHaveBeenCalledTimes(1);
    expect(mocks.libraryListItems).toHaveBeenCalledTimes(1);
    expect(mocks.planList).toHaveBeenCalledTimes(1);
    expect(mocks.trialStatus).toHaveBeenCalledTimes(1);
    expect(mocks.httpRequest).toHaveBeenCalledTimes(1);

    await act(async () => {
      setCapabilities({ ...cloud });
      await Promise.resolve();
    });
    expect(mocks.settingsGet).toHaveBeenCalledTimes(1);
    expect(mocks.libraryListItems).toHaveBeenCalledTimes(1);
    expect(mocks.planList).toHaveBeenCalledTimes(1);
    expect(mocks.trialStatus).toHaveBeenCalledTimes(1);
    expect(mocks.httpRequest).toHaveBeenCalledTimes(1);
  });

  it("shares one trial status request with the trial store during initialization", async () => {
    mocks.trialStatus.mockResolvedValue({
      bound: true,
      status: "active",
      granted_micro: 5_000_000,
      available_micro: 4_000_000,
    });
    setCapabilities({
      deployment_mode: "server_multi_user",
      personal_tmdb: false,
      personal_bangumi: false,
      trial_model: { available: true, paused: false },
      bangumi_sync: { available: false },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    render(<OnboardingChecklist />);
    const shared = await useTrialStore.getState().load();

    await waitFor(() => expect(useOnboardingStore.getState().loaded).toBe(true));
    expect(shared?.bound).toBe(true);
    expect(useOnboardingStore.getState().completion.hasModelConfigured).toBe(true);
    expect(useTrialStore.getState().data?.available_micro).toBe(4_000_000);
    expect(mocks.trialStatus).toHaveBeenCalledTimes(1);
  });

  it("re-runs derived checks when forceDerived is requested during an in-flight dismissed load", async () => {
    let finishSettings: ((value: unknown) => void) | undefined;
    mocks.settingsGet.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishSettings = resolve;
        }),
    );
    setCapabilities({
      deployment_mode: "server_multi_user",
      personal_tmdb: false,
      personal_bangumi: false,
      trial_model: { available: false, paused: false },
      bangumi_sync: { available: false },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" },
      conversation_retention_days: 14,
    });

    const first = useOnboardingStore.getState().refresh({ epoch: 1 });
    const forced = useOnboardingStore
      .getState()
      .refresh({ epoch: 1, forceDerived: true });

    await act(async () => {
      finishSettings?.({
        settings: {
          onboarding: {
            dismissed: true,
            completed_at: null,
            skipped_steps: [],
            chat_disclosure_ack_version: null,
          },
        },
        revisions: {},
      });
      await first;
      await Promise.resolve();
    });
    // The second call must still execute derived reads after the dismissed short-circuit.
    await act(async () => {
      finishSettings?.({
        settings: {
          onboarding: {
            dismissed: true,
            completed_at: null,
            skipped_steps: [],
            chat_disclosure_ack_version: null,
          },
        },
        revisions: {},
      });
      await forced;
    });

    expect(mocks.settingsGet).toHaveBeenCalledTimes(2);
    expect(mocks.libraryListItems).toHaveBeenCalledTimes(1);
    expect(mocks.planList).toHaveBeenCalledTimes(1);
  });
});
