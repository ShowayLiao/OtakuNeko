import { App } from "antd";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CHAT_SETTINGS_CARD_BLOCKS_COMPOSER } from "@/components/chat/ChatSettingsCard";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import type { PersonalBangumiAccount as BangumiAccountView } from "@/services/v2/bangumiAccount";
import type { DeploymentCapabilities, FeatureAccess } from "@/services/v2/features";
import type { ProviderView } from "@/services/v2/providers";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

import { DataSourceSettingsCard } from "./DataSourceSettingsCard";
import { TMDB_FALLBACK_ATTRIBUTION } from "./mcpDetailText";

const mocks = vi.hoisted(() => ({
  bangumiGet: vi.fn(),
  bangumiConnect: vi.fn(),
  bangumiDisconnect: vi.fn(),
  bangumiTest: vi.fn(),
  bangumiStartAuth: vi.fn(),
  httpRequest: vi.fn(),
  providerGet: vi.fn(),
  providerAuthenticate: vi.fn(),
}));

vi.mock("next/link", () => ({
  default: ({ children, ...rest }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));

vi.mock("@/services/v2/bangumiAccount", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/bangumiAccount")>();
  return {
    ...actual,
    bangumiAccountService: {
      get: mocks.bangumiGet,
      connect: mocks.bangumiConnect,
      disconnect: mocks.bangumiDisconnect,
      test: mocks.bangumiTest,
      startAuthorization: mocks.bangumiStartAuth,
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

vi.mock("@/services/v2/providers", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/providers")>();
  return {
    ...actual,
    providerService: {
      ...actual.providerService,
      get: mocks.providerGet,
      authenticate: mocks.providerAuthenticate,
    },
  };
});

function makeBangumiAccount(connected = false): BangumiAccountView {
  return {
    provider: "bangumi",
    source_id: "bangumi.account",
    source_enabled: true,
    oauth_available: false,
    oauth_hint: "尚未配置 OAuth 应用",
    auth: {
      required: true,
      status: connected ? "connected" : "disconnected",
      methods: ["oauth", "access_token"],
      oauth_available: false,
      oauth_hint: "尚未配置 OAuth 应用",
      binding_id: connected ? "binding-1" : null,
      identity: connected
        ? {
            display_name: "Alice",
            username: "alice",
            avatar_url: null,
            external_account_id: "12345",
          }
        : null,
      method: connected ? "access_token" : null,
      credential_status: connected ? "valid" : "missing",
      credential_expires_at: null,
      last_checked_at: null,
      capabilities: [
        { id: "account.identity.read", label: "读取账户身份", state: "available", note: null },
      ],
    },
    last_test: {
      state: "untested",
      ok: null,
      error_code: null,
      message: null,
      checked_at: null,
    },
  } as unknown as BangumiAccountView;
}

function seedFeatures(options: {
  mode: "cloud" | "local" | null;
  personalBangumi?: boolean;
  personalTmdb?: boolean;
  dataSources?: FeatureAccess | null;
  stale?: boolean;
  status?: "idle" | "loading" | "ready" | "error";
}) {
  const capabilities: DeploymentCapabilities | null =
    options.mode === null
      ? null
      : {
          deployment_mode:
            options.mode === "cloud" ? "server_multi_user" : "local_single_user",
          personal_tmdb: options.personalTmdb,
          personal_bangumi: options.personalBangumi,
          trial_model: { available: false, paused: false },
          bangumi_sync: { available: Boolean(options.personalBangumi) },
          personal_background_learning: { available: false },
          mcp_dynamic_registration: { available: false },
          web_retrieval: { available: false, billing_mode: "user_self_billed" },
          conversation_retention_days: 14,
        };
  const entries =
    options.dataSources === null || options.dataSources === undefined
      ? []
      : [{ id: "data_sources", version: 1, access: options.dataSources }];
  const status = options.status ?? "ready";
  useFeatureStore.setState({
    status,
    error: status === "error" ? "network" : null,
    snapshot:
      status === "ready" || options.stale
        ? {
            entries,
            byId: new Map(entries.map((entry) => [entry.id, entry])),
            capabilities,
            backendKey: "http://localhost:3000",
            instanceId: null,
            identityEpoch: 1,
            stale: options.stale ?? false,
          }
        : null,
  });
}

function renderCard(ui: ReactNode) {
  return render(<App>{ui}</App>);
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  seedFeatures({
    mode: "cloud",
    personalBangumi: true,
    personalTmdb: true,
    dataSources: "forbidden",
  });
  mocks.bangumiGet.mockResolvedValue(makeBangumiAccount(false));
  mocks.httpRequest.mockResolvedValue({ configured: false });
});

afterEach(() => {
  cleanup();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
});

describe("DataSourceSettingsCard", () => {
  it("renders Bangumi card in chat mode: non-blocking, user-only notice, zero AI edit button, reuses PersonalBangumiAccount without leaking token", async () => {
    expect(CHAT_SETTINGS_CARD_BLOCKS_COMPOSER).toBe(false);
    const sampleCredential = "synthetic-chat-bangumi-secret-token";
    mocks.bangumiConnect.mockResolvedValue(makeBangumiAccount(true));

    renderCard(
      <DataSourceSettingsCard
        cardId="card-bgm-chat"
        sessionId="sess-1"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
        mode="chat"
      />,
    );

    const card = screen.getByTestId("data-source-settings-card-bangumi");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(card.getAttribute("data-target-id")).toBe("data.sources.bangumi_account");
    expect(screen.getByTestId("chat-settings-status").textContent).toBe("手动");
    // 严禁开启 edit_settings 授权按钮
    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
    expect(screen.getByTestId("data-source-user-only-notice").textContent).toContain(
      "凭据、OAuth 授权、绑定、断开、连接测试与同步均仅限本人在此表单操作，AI 不可代填或读取凭据",
    );
    expect(screen.getByTestId("data-source-user-only-notice").textContent).toContain(
      "配置数据源不会自动授权 AI 调用对应 MCP 工具",
    );

    expect(await screen.findByTestId("personal-bangumi-account")).toBeTruthy();
    expect(screen.getByTestId("data-source-card-status-summary").textContent).toContain(
      "尚未连接 Bangumi 个人账户",
    );

    fireEvent.click(screen.getByText("Access Token"));
    fireEvent.change(screen.getByLabelText("Bangumi Access Token"), {
      target: { value: sampleCredential },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));

    await waitFor(() =>
      expect(mocks.bangumiConnect).toHaveBeenCalledWith(sampleCredential, {
        idempotencyKey: expect.any(String),
      }),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    expect(screen.getByTestId("data-source-card-status-summary").textContent).toContain(
      "已连接并保存 Bangumi 个人账户",
    );
    // 凭据零泄漏
    expect(document.body.textContent).not.toContain(sampleCredential);
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("renders TMDB card in chat mode: non-blocking, user-only notice, no AI edit button, TMDB attribution, and zero credential leakage", async () => {
    const sampleCredential = "eyJ.synthetic-chat-tmdb-secret";
    mocks.httpRequest
      .mockResolvedValueOnce({ configured: false })
      .mockResolvedValueOnce({ configured: true });

    renderCard(
      <DataSourceSettingsCard
        cardId="card-tmdb-chat"
        sessionId="sess-1"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="chat"
      />,
    );

    const card = screen.getByTestId("data-source-settings-card-tmdb");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(card.getAttribute("data-target-id")).toBe("data.sources.tmdb");
    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
    expect(screen.getByTestId("data-source-user-only-notice").textContent).toContain(
      "仅限本人在此表单操作，AI 不可代填或读取凭据",
    );
    expect(screen.getByTestId("data-source-card-tmdb-attribution").textContent).toBe(
      TMDB_FALLBACK_ATTRIBUTION,
    );

    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );

    const input = screen.getByLabelText("TMDB Token") as HTMLInputElement;
    fireEvent.change(input, { target: { value: sampleCredential } });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("已配置"),
    );
    expect(screen.getByTestId("data-source-card-status-summary").textContent).toContain(
      "已保存个人 TMDB 凭据",
    );
    expect(input.value).toBe("");
    expect(document.body.textContent).not.toContain(sampleCredential);
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("supports onboarding mode for TMDB: saved awareness, sanitized callback, kept_current, and skipped", async () => {
    const sampleCredential = "eyJ.synthetic-onboarding-tmdb-secret";
    const onSaved = vi.fn();
    mocks.httpRequest
      .mockResolvedValueOnce({ configured: false })
      .mockResolvedValueOnce({ configured: true });

    const { unmount } = renderCard(
      <DataSourceSettingsCard
        cardId="card-tmdb-ob"
        sessionId="sess-ob"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        onStepOutcome={onSaved}
      />,
    );

    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );

    // 尚未保存前，完成此步按钮禁用
    const completeBtn = screen.getByTestId("data-source-onboarding-complete") as HTMLButtonElement;
    expect(completeBtn.disabled).toBe(true);

    // 保存凭据后感知已保存，仅回传脱敏摘要
    fireEvent.change(screen.getByLabelText("TMDB Token"), {
      target: { value: sampleCredential },
    });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

    await waitFor(() =>
      expect(screen.getByTestId("data-source-onboarding-saved-badge")).toBeTruthy(),
    );
    expect(completeBtn.disabled).toBe(false);
    fireEvent.click(completeBtn);

    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(onSaved).toHaveBeenCalledWith("saved", {
      targetId: "data.sources.tmdb",
      configured: true,
      availability: "available",
    });
    expect(JSON.stringify(onSaved.mock.calls)).not.toContain(sampleCredential);
    expect(screen.getByTestId("data-source-onboarding-outcome").textContent).toContain("已保存");
    unmount();

    // kept_current
    const onKeep = vi.fn();
    mocks.httpRequest.mockResolvedValueOnce({ configured: true });
    const view2 = renderCard(
      <DataSourceSettingsCard
        cardId="card-tmdb-keep"
        sessionId="sess-ob"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        onStepOutcome={onKeep}
      />,
    );
    await waitFor(() =>
      expect(
        (screen.getByTestId("data-source-onboarding-keep-current") as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByTestId("data-source-onboarding-keep-current"));
    expect(onKeep).toHaveBeenCalledWith("kept_current", {
      targetId: "data.sources.tmdb",
      configured: true,
      availability: "available",
    });
    view2.unmount();

    // skipped
    const onSkip = vi.fn();
    mocks.httpRequest.mockResolvedValueOnce({ configured: false });
    renderCard(
      <DataSourceSettingsCard
        cardId="card-tmdb-skip"
        sessionId="sess-ob"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        onStepOutcome={onSkip}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );
    fireEvent.click(screen.getByTestId("data-source-onboarding-skip"));
    expect(onSkip).toHaveBeenCalledWith("skipped", {
      targetId: "data.sources.tmdb",
      configured: false,
      availability: "available",
    });
  });

  it("supports onboarding mode for Bangumi: saved awareness after connect and sanitized callback", async () => {
    const sampleCredential = "synthetic-onboarding-bangumi-secret";
    const onStepOutcome = vi.fn();
    mocks.bangumiConnect.mockResolvedValue(makeBangumiAccount(true));

    renderCard(
      <DataSourceSettingsCard
        cardId="card-bgm-ob"
        sessionId="sess-ob"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
        mode="onboarding"
        onStepOutcome={onStepOutcome}
      />,
    );

    expect(await screen.findByTestId("personal-bangumi-account")).toBeTruthy();
    const completeBtn = screen.getByTestId("data-source-onboarding-complete") as HTMLButtonElement;
    expect(completeBtn.disabled).toBe(true);

    fireEvent.click(screen.getByText("Access Token"));
    fireEvent.change(screen.getByLabelText("Bangumi Access Token"), {
      target: { value: sampleCredential },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));

    await waitFor(() =>
      expect(screen.getByTestId("data-source-onboarding-saved-badge")).toBeTruthy(),
    );
    expect(completeBtn.disabled).toBe(false);
    fireEvent.click(completeBtn);

    expect(onStepOutcome).toHaveBeenCalledWith("saved", {
      targetId: "data.sources.bangumi_account",
      configured: true,
      availability: "available",
    });
    expect(JSON.stringify(onStepOutcome.mock.calls)).not.toContain(sampleCredential);
  });

  it("never counts load failure (form GET error or stale snapshot) as completed or unavailable", async () => {
    const onStepOutcome = vi.fn();
    mocks.httpRequest.mockRejectedValueOnce(new Error("offline"));

    const { unmount } = renderCard(
      <DataSourceSettingsCard
        cardId="card-tmdb-fail"
        sessionId="sess-fail"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        onStepOutcome={onStepOutcome}
      />,
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByTestId("data-source-card-status-summary").textContent).toContain(
      "状态加载失败（未完成）",
    );
    expect(screen.queryByTestId("data-source-onboarding-unavailable")).toBeNull();
    expect(
      (screen.getByTestId("data-source-onboarding-complete") as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(
      (screen.getByTestId("data-source-onboarding-keep-current") as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(onStepOutcome).not.toHaveBeenCalled();
    unmount();

    // Stale feature snapshot also fails closed as load_failed, never unavailable/completed
    seedFeatures({
      mode: "cloud",
      personalBangumi: true,
      dataSources: "forbidden",
      stale: true,
    });
    renderCard(
      <DataSourceSettingsCard
        cardId="card-bgm-stale"
        sessionId="sess-fail"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
        mode="onboarding"
        onStepOutcome={onStepOutcome}
      />,
    );

    expect(screen.getByTestId("data-source-card-load-failed")).toBeTruthy();
    expect(screen.queryByTestId("data-source-onboarding-unavailable")).toBeNull();
    expect(
      (screen.getByTestId("data-source-onboarding-complete") as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(
      (screen.getByTestId("data-source-onboarding-keep-current") as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(mocks.bangumiGet).not.toHaveBeenCalled();
  });

  it("distinguishes server-confirmed unavailable and unauthenticated no-permission states", () => {
    const onUnavailable = vi.fn();
    seedFeatures({
      mode: "cloud",
      personalTmdb: false,
      dataSources: "forbidden",
    });

    const { unmount } = renderCard(
      <DataSourceSettingsCard
        cardId="card-tmdb-unavail"
        sessionId="sess-unavail"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        onStepOutcome={onUnavailable}
      />,
    );

    expect(screen.getByTestId("data-source-card-unavailable")).toBeTruthy();
    expect(screen.getByTestId("data-source-card-tmdb-attribution").textContent).toBe(
      TMDB_FALLBACK_ATTRIBUTION,
    );
    expect(mocks.httpRequest).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("data-source-onboarding-unavailable"));
    expect(onUnavailable).toHaveBeenCalledWith("unavailable", {
      targetId: "data.sources.tmdb",
      configured: false,
      availability: "unavailable",
    });
    unmount();

    // Unauthenticated no-permission state
    useAuthStore.setState({ status: "unauthenticated", identityEpoch: 1 });
    seedFeatures({
      mode: "cloud",
      personalBangumi: true,
      dataSources: "forbidden",
    });
    const onNoPerm = vi.fn();
    renderCard(
      <DataSourceSettingsCard
        cardId="card-bgm-noperm"
        sessionId="sess-noperm"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
        mode="onboarding"
        onStepOutcome={onNoPerm}
      />,
    );
    expect(screen.getByTestId("data-source-card-no-permission")).toBeTruthy();
    expect(screen.queryByTestId("data-source-onboarding-complete")).toBeNull();
    expect(screen.queryByTestId("data-source-onboarding-unavailable")).toBeNull();
    expect(mocks.bangumiGet).not.toHaveBeenCalled();
  });

  it("renders historical readOnly mode with zero buttons and zero network requests", () => {
    renderCard(
      <DataSourceSettingsCard
        cardId="card-history"
        sessionId="sess-h"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        readOnly
        readOnlySummary="已完成个人 TMDB 凭据配置"
      />,
    );

    expect(screen.getByTestId("chat-settings-status").textContent).toBe("历史只读");
    expect(screen.getByTestId("data-source-card-readonly-summary").textContent).toBe(
      "已完成个人 TMDB 凭据配置",
    );
    expect(screen.getByTestId("data-source-card-tmdb-attribution").textContent).toBe(
      TMDB_FALLBACK_ATTRIBUTION,
    );
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(mocks.httpRequest).not.toHaveBeenCalled();
    expect(mocks.bangumiGet).not.toHaveBeenCalled();
  });

  it("resets onboarding outcome on account switch (identityEpoch)", async () => {
    const onStepOutcome = vi.fn();
    mocks.httpRequest
      .mockResolvedValueOnce({ configured: false })
      .mockResolvedValueOnce({ configured: false });

    renderCard(
      <DataSourceSettingsCard
        cardId="card-switch"
        sessionId="sess-switch"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
        mode="onboarding"
        onStepOutcome={onStepOutcome}
      />,
    );

    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );
    fireEvent.click(screen.getByTestId("data-source-onboarding-skip"));
    expect(screen.getByTestId("data-source-onboarding-outcome")).toBeTruthy();

    act(() => {
      useAuthStore.setState({ status: "authenticated", identityEpoch: 2 });
    });

    await waitFor(() =>
      expect(screen.queryByTestId("data-source-onboarding-outcome")).toBeNull(),
    );
  });

  it("reuses BangumiAccountSourceDetail in local_single_user mode without a second form", async () => {
    seedFeatures({
      mode: "local",
      personalBangumi: false,
      personalTmdb: false,
      dataSources: "available",
    });
    const localProvider: ProviderView = {
      id: "bangumi.account",
      provider_id: "bangumi",
      source_id: "bangumi.account",
      name: "Bangumi 账户 API",
      kind: "online_api",
      builtin: true,
      registered: true,
      enabled: true,
      configured: false,
      availability: "available",
      summary: "个人收藏",
      description: "个人收藏",
      capabilities: [],
      available_actions: [],
      actions: ["authenticate"],
      resource: null,
      job: null,
      detail_path: "/console/settings/data-sources/bangumi.account",
      revision: 1,
      configuration_schema: [],
      configuration: {},
      last_test: null,
      auth: makeBangumiAccount(false).auth,
    };
    mocks.providerGet.mockResolvedValueOnce(localProvider);

    renderCard(
      <DataSourceSettingsCard
        cardId="card-local-bgm"
        sessionId="sess-local"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
        mode="chat"
      />,
    );

    expect(await screen.findByTestId("local-bangumi-account-card")).toBeTruthy();
    expect(mocks.providerGet).toHaveBeenCalledWith("bangumi.account");
    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
  });

  it("renders flat compact layout without ChatSettingsCard chrome or 账户能力 list when embeddedInModal is true", async () => {
    renderCard(
      <DataSourceSettingsCard
        cardId="card-bgm-modal"
        sessionId="sess-modal"
        targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
        mode="onboarding"
        embeddedInModal
      />,
    );

    expect(await screen.findByTestId("personal-bangumi-account")).toBeTruthy();
    expect(screen.queryByTestId("chat-settings-card-toggle")).toBeNull();
    expect(screen.queryByText("账户能力")).toBeNull();
    expect(screen.getByTestId("data-source-user-only-notice")).toBeTruthy();
    expect(screen.getByTestId("data-source-onboarding-skip")).toBeTruthy();
  });
});
