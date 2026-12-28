import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { App } from "antd";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/v2/http";
import type { ProviderAuthView, ProviderView } from "@/services/v2/providers";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  applyConfiguration: vi.fn(),
  setEnabled: vi.fn(),
  testConnection: vi.fn(),
  runAction: vi.fn(),
  getJob: vi.fn(),
  authenticate: vi.fn(),
  disconnect: vi.fn(),
  startAuthorization: vi.fn(),
  createSnapshot: vi.fn(),
  createPreview: vi.fn(),
  routeId: { value: "bangumi.archive" },
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: mocks.routeId.value }),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));

vi.mock("@/services/v2/providers", () => ({
  providerService: {
    get: mocks.get,
    applyConfiguration: mocks.applyConfiguration,
    setEnabled: mocks.setEnabled,
    testConnection: mocks.testConnection,
    runAction: mocks.runAction,
    authenticate: mocks.authenticate,
    disconnect: mocks.disconnect,
    startAuthorization: mocks.startAuthorization,
  },
}));

vi.mock("@/services/v2/datasets", () => ({
  datasetService: {
    getJob: mocks.getJob,
  },
}));

vi.mock("@/services/v2/accountSync", () => ({
  accountSyncService: {
    createSnapshot: mocks.createSnapshot,
  },
}));

vi.mock("@/services/v2/merge", () => ({
  mergeService: {
    createPreview: mocks.createPreview,
  },
}));

import { DataSourceDetailPage } from "./DataSourceDetailPage";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

function seedSnapshot(options: {
  mode: "local_single_user" | "server_multi_user";
  dataSourcesAccess?: "available" | "forbidden";
  personalBangumi?: boolean;
  personalTmdb?: boolean;
}) {
  const access = options.dataSourcesAccess ?? "available";
  const entries = [{ id: "data_sources", version: 1, access }];
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries,
      byId: new Map(entries.map((entry) => [entry.id, entry])),
      capabilities: {
        deployment_mode: options.mode,
        personal_bangumi: options.personalBangumi ?? false,
        personal_tmdb: options.personalTmdb ?? false,
        trial_model: { available: false, paused: false },
        bangumi_sync: { available: false },
        personal_background_learning: { available: false },
        mcp_dynamic_registration: { available: false },
        web_retrieval: { available: false, billing_mode: "user_self_billed" },
        conversation_retention_days: 14,
      },
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
}

function providerView(overrides: Partial<ProviderView> = {}): ProviderView {
  return {
    id: "bangumi.archive",
    provider_id: "bangumi",
    source_id: "bangumi.archive",
    name: "Bangumi Archive",
    kind: "local_archive",
    builtin: true,
    registered: true,
    enabled: true,
    configured: true,
    availability: "not_ready",
    summary: "本地离线数据集",
    description: "Bangumi Archive 离线数据集",
    capabilities: ["dataset_manage", "local_search"],
    available_actions: ["download"],
    actions: ["download"],
    resource: {
      installed: false,
      imported: false,
      version: null,
      record_count: null,
      freshness_seconds: null,
      active_dataset: null,
      last_error_code: null,
      update_available: null,
      latest_version: null,
    },
    job: null,
    detail_path: "/console/settings/data-sources/bangumi.archive",
    revision: 3,
    configuration_schema: [],
    configuration: {},
    last_test: null,
    ...overrides,
  };
}

function publicView(overrides: Partial<ProviderView> = {}): ProviderView {
  return providerView({
    id: "bangumi.public",
    source_id: "bangumi.public",
    name: "Bangumi 公开 API",
    kind: "online_api",
    availability: "available",
    summary: "作品检索与公开媒体信息",
    capabilities: ["lookup_search", "lookup_detail"],
    available_actions: [],
    actions: ["enable", "disable", "apply", "test_connection"],
    resource: null,
    job: null,
    configuration_schema: [
      {
        key: "base_url",
        label: "API 地址",
        type: "string",
        required: false,
        default: "https://api.bgm.tv",
      },
      { key: "language", label: "语言", type: "string", required: false, default: null },
    ],
    configuration: { base_url: "https://api.bgm.tv", language: null },
    detail_path: "/console/settings/data-sources/bangumi.public",
    revision: 3,
    ...overrides,
  });
}

function tmdbView(overrides: Partial<ProviderView> = {}): ProviderView {
  return providerView({
    id: "tmdb.api",
    source_id: "tmdb.api",
    provider_id: "tmdb",
    name: "TMDB",
    kind: "online_api",
    availability: "needs_configuration",
    configured: false,
    credential_configured: false,
    summary: "TMDB 在线作品资料（只读预览）",
    capabilities: ["lookup_search", "lookup_detail"],
    available_actions: [],
    actions: ["enable", "disable", "apply", "test_connection"],
    resource: null,
    job: null,
    configuration_schema: [
      {
        key: "language",
        label: "语言",
        type: "enum",
        required: true,
        choices: ["zh-CN", "en-US"],
        default: "zh-CN",
      },
      {
        key: "access_token",
        label: "API Read Access Token",
        type: "secret",
        required: true,
        secret: true,
        configured: false,
        description: "在 themoviedb.org 账户设置中获取。",
      },
    ],
    configuration: { language: "zh-CN" },
    detail_path: "/console/settings/data-sources/tmdb.api",
    revision: 3,
    ...overrides,
  });
}

function authView(overrides: Partial<ProviderAuthView> = {}): ProviderAuthView {
  return {
    required: true,
    status: "disconnected",
    methods: ["oauth", "access_token"],
    oauth_available: false,
    oauth_hint: "尚未配置 OAuth 应用",
    binding_id: null,
    identity: null,
    method: null,
    credential_status: "missing",
    credential_expires_at: null,
    last_checked_at: null,
    capabilities: [
      { id: "collection.read", label: "读取个人收藏", state: "pending_authorization", note: null },
      { id: "collection.write", label: "写入个人收藏", state: "not_implemented", note: "尚未实现" },
    ],
    ...overrides,
  };
}

function accountView(overrides: Partial<ProviderView> = {}): ProviderView {
  return providerView({
    id: "bangumi.account",
    source_id: "bangumi.account",
    name: "Bangumi 账户 API",
    kind: "online_api",
    availability: "available",
    summary: "个人收藏、观看进度及账户授权访问",
    capabilities: [],
    available_actions: [],
    actions: ["authorize", "authenticate", "disconnect", "test_connection"],
    resource: null,
    job: null,
    configuration_schema: [],
    configuration: {},
    detail_path: "/console/settings/data-sources/bangumi.account",
    revision: 3,
    auth: authView(),
    ...overrides,
  });
}

function connectedAccountView(): ProviderView {
  return accountView({
    revision: 4,
    auth: authView({
      status: "connected",
      binding_id: "binding-1",
      identity: {
        display_name: "测试用户",
        username: "tester",
        avatar_url: null,
        external_account_id: "42",
      },
      method: "access_token",
      credential_status: "valid",
      credential_expires_at: "2027-01-01T00:00:00Z",
      last_checked_at: "2026-11-25T04:00:00Z",
      capabilities: [
        { id: "collection.read", label: "读取个人收藏", state: "available", note: null },
        { id: "collection.write", label: "写入个人收藏", state: "not_implemented", note: "尚未实现" },
      ],
    }),
  });
}

function renderPage() {
  return render(
    <App>
      <DataSourceDetailPage />
    </App>,
  );
}

beforeEach(() => {
  mocks.routeId.value = "bangumi.archive";
  for (const fn of Object.values(mocks)) {
    if (typeof fn === "function") fn.mockReset();
  }
  seedSnapshot({ mode: "local_single_user", dataSourcesAccess: "available" });
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
});

afterEach(() => {
  vi.unstubAllGlobals();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
});

describe("DataSourceDetailPage · Archive 生命周期", () => {
  it("未安装时展示安装说明与下载入口，不伪造版本", async () => {
    mocks.get.mockResolvedValue(providerView());

    renderPage();

    expect(await screen.findByText("尚未安装本地数据集。安装后可离线检索作品资料；安装不影响已收藏的 Library。")).toBeTruthy();
    expect(screen.getByTestId("data-source-detail-status").textContent).toBe("未就绪");
    expect(screen.getByTestId("data-source-action-download")).toBeTruthy();
    expect(screen.queryByTestId("data-source-archive-version")).toBeNull();
  });

  it("后台任务进行中展示真实进度与取消，并轮询到终态", async () => {
    const working = providerView({
      availability: "not_ready",
      available_actions: ["cancel"],
      actions: ["cancel"],
      job: {
        job_id: "job-1",
        status: "running",
        phase: "download",
        progress: { bytes: 1048576, total: 4194304 },
        error_code: null,
      },
      resource: {
        installed: true,
        imported: true,
        version: "20260101",
        record_count: 1200,
        freshness_seconds: 60,
        active_dataset: "bangumi-archive-20260101",
        last_error_code: null,
        update_available: null,
        latest_version: null,
      },
    });
    const active = providerView({
      availability: "available",
      available_actions: ["check_update"],
      job: null,
      resource: working.resource,
    });
    mocks.get.mockResolvedValueOnce(working).mockResolvedValue(active);
    mocks.getJob
      .mockResolvedValueOnce({
        job: { ...working.job!, status: "running" },
      })
      .mockResolvedValueOnce({
        job: {
          ...working.job!,
          status: "succeeded",
          phase: "activated",
          progress: null,
        },
      });

    renderPage();

    expect(await screen.findByText(/更新期间当前版本仍可用/)).toBeTruthy();
    expect(screen.getByTestId("data-source-job-progress").textContent).toContain(
      "1.0 MB / 4.0 MB",
    );
    expect(screen.getByTestId("data-source-action-cancel")).toBeTruthy();

    await waitFor(
      () => expect(screen.getByTestId("data-source-job-status").textContent).toBe("已完成"),
      { timeout: 4000 },
    );
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
    expect(mocks.getJob).toHaveBeenCalledTimes(2);
  });

  it("索引就绪但未激活时只提供激活入口", async () => {
    mocks.get.mockResolvedValue(
      providerView({
        availability: "not_ready",
        available_actions: ["import"],
        actions: ["import"],
        resource: {
          installed: true,
          imported: false,
          version: "20260101",
          record_count: 1200,
          freshness_seconds: 60,
          active_dataset: null,
          last_error_code: null,
          update_available: null,
          latest_version: null,
        },
      }),
    );
    mocks.runAction.mockResolvedValue({ ok: true, dataset: null });

    renderPage();

    expect(
      await screen.findByText("索引已构建完成，等待激活后才会用于检索。"),
    ).toBeTruthy();
    fireEvent.click(screen.getByTestId("data-source-action-import"));
    await waitFor(() =>
      expect(mocks.runAction).toHaveBeenCalledWith("bangumi.archive", "import", {}),
    );
  });

  it("已激活时展示真实版本、记录数与索引大小", async () => {
    mocks.get.mockResolvedValue(
      providerView({
        availability: "available",
        available_actions: ["check_update", "update", "uninstall"],
        actions: ["check_update", "update", "uninstall"],
        resource: {
          installed: true,
          imported: true,
          version: "20260101",
          record_count: 1200,
          freshness_seconds: 3600,
          active_dataset: "bangumi-archive-20260101",
          last_error_code: null,
          update_available: false,
          latest_version: "20260101",
          size_bytes: 5242880,
        },
      }),
    );

    renderPage();

    expect((await screen.findByTestId("data-source-archive-version")).textContent).toBe(
      "20260101",
    );
    expect(screen.getByText("1,200 条记录")).toBeTruthy();
    expect(screen.getByText("5.0 MB")).toBeTruthy();
    expect(screen.getByTestId("data-source-action-check_update")).toBeTruthy();
    expect(screen.getByTestId("data-source-action-update")).toBeTruthy();
    expect(screen.getByTestId("data-source-action-uninstall")).toBeTruthy();
  });

  it("失败时展示错误说明与重试入口", async () => {
    mocks.get.mockResolvedValue(
      providerView({
        availability: "error",
        available_actions: ["retry"],
        actions: ["retry"],
        job: {
          job_id: "job-2",
          status: "failed",
          phase: "download",
          progress: null,
          error_code: "download_failed",
        },
        resource: {
          installed: false,
          imported: false,
          version: null,
          record_count: null,
          freshness_seconds: null,
          active_dataset: null,
          last_error_code: "download_failed",
          update_available: null,
          latest_version: null,
        },
      }),
    );

    renderPage();

    expect(await screen.findByText("本地数据集操作失败")).toBeTruthy();
    expect(screen.getByTestId("data-source-resource-error").textContent).toContain(
      "Archive 下载失败，请稍后重试。",
    );
    expect(screen.getByTestId("data-source-action-retry")).toBeTruthy();
  });

  it("加载失败时可重试", async () => {
    mocks.get
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce(providerView());

    renderPage();

    expect(await screen.findByTestId("data-source-detail-error")).toBeTruthy();
    fireEvent.click(screen.getByTestId("data-source-detail-retry"));

    expect(await screen.findByTestId("data-source-detail-status")).toBeTruthy();
    expect(mocks.get).toHaveBeenCalledTimes(2);
  });
});

describe("DataSourceDetailPage · Bangumi 公开 API", () => {
  beforeEach(() => {
    mocks.routeId.value = "bangumi.public";
    mocks.get.mockResolvedValue(publicView());
  });

  it("渲染启用开关与连接状态，加载时不自动探测", async () => {
    renderPage();

    expect(await screen.findByText("Bangumi 公开 API")).toBeTruthy();
    expect(screen.getByTestId("data-source-public-toggle")).toBeTruthy();
    expect(screen.getByTestId("data-source-public-test-status").textContent).toBe(
      "尚未进行连接测试",
    );
    expect(mocks.testConnection).not.toHaveBeenCalled();
    // 公开源页面不出现任何账户 / Token / 收藏内容。
    expect(screen.queryByText("账户连接")).toBeNull();
    expect(screen.queryByTestId("data-source-account-method")).toBeNull();
  });

  it("检查连接使用后端真实结果并展示失败原因", async () => {
    mocks.testConnection.mockResolvedValue({
      state: "failed",
      ok: false,
      error_code: "check_failed",
      message: null,
      checked_at: "2026-11-25T04:00:00Z",
    });

    renderPage();

    fireEvent.click(await screen.findByTestId("data-source-public-check"));

    await waitFor(() =>
      expect(mocks.testConnection).toHaveBeenCalledWith("bangumi.public"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("data-source-public-test-status").textContent).toBe(
        "连接失败：检查更新失败，请稍后重试。",
      ),
    );
  });

  it("启用开关走后端动作并采用返回状态", async () => {
    mocks.setEnabled.mockResolvedValue({
      ...publicView({ enabled: false }),
      enabled: true,
      revision: 4,
    });

    renderPage();

    const toggle = await screen.findByTestId("data-source-public-toggle");
    fireEvent.click(toggle);

    await waitFor(() => {
      expect(mocks.setEnabled).toHaveBeenCalled();
    });
    const [providerId, enabled, revision] = mocks.setEnabled.mock.calls[0];
    expect(providerId).toBe("bangumi.public");
    expect(typeof enabled).toBe("boolean");
    expect(revision).toBe(3);
  });

  it("高级配置默认收起，修改后才显示保存并提交 revision", async () => {
    mocks.applyConfiguration.mockResolvedValue({ ...publicView(), revision: 4 });

    renderPage();

    expect(await screen.findByText("Bangumi 公开 API")).toBeTruthy();
    expect(screen.queryByTestId("data-source-config-base_url")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "展开高级配置" }));
    fireEvent.change(screen.getByTestId("data-source-config-base_url"), {
      target: { value: "https://example.test" },
    });
    fireEvent.click(screen.getByTestId("data-source-config-save"));

    await waitFor(() =>
      expect(mocks.applyConfiguration).toHaveBeenCalledWith("bangumi.public", {
        configuration: { base_url: "https://example.test", language: null },
        expected_revision: 3,
      }),
    );
  });
});

describe("DataSourceDetailPage · Bangumi 账户 API", () => {
  beforeEach(() => {
    mocks.routeId.value = "bangumi.account";
    mocks.get.mockResolvedValue(accountView());
  });

  it("未连接时展示 OAuth / Access Token 两种认证方式，不伪造成功", async () => {
    mocks.authenticate.mockResolvedValue(connectedAccountView());

    renderPage();

    expect(await screen.findByTestId("data-source-account-disconnected")).toBeTruthy();
    expect(screen.getByText("授权后可访问个人收藏及相关账户功能。")).toBeTruthy();

    // OAuth 不可用时默认落在 Access Token，但 OAuth 方式仍可查看（按钮禁用并说明原因）。
    fireEvent.click(screen.getByText("OAuth 授权"));
    expect(screen.getByTestId("data-source-account-oauth-start").closest("button")).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByTestId("data-source-account-oauth-hint").textContent).toBe(
      "尚未配置 OAuth 应用",
    );

    fireEvent.click(screen.getByText("Access Token"));
    fireEvent.change(await screen.findByTestId("data-source-account-token-input"), {
      target: { value: "  secret-token  " },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));

    await waitFor(() =>
      expect(mocks.authenticate).toHaveBeenCalledWith(
        "bangumi.account",
        "secret-token",
        3,
      ),
    );
  });

  it("Token 无效时在输入区附近提示，不清空输入也不显示已连接", async () => {
    mocks.authenticate.mockRejectedValue(
      new ApiError(400, "invalid_credential", "authenticate"),
    );

    renderPage();

    fireEvent.click(await screen.findByText("Access Token"));
    fireEvent.change(await screen.findByTestId("data-source-account-token-input"), {
      target: { value: "bad-token" },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));

    expect(await screen.findByTestId("data-source-account-token-error")).toBeTruthy();
    expect(
      screen.getByTestId("data-source-account-token-input"),
    ).toHaveProperty("value", "bad-token");
    expect(screen.queryByTestId("data-source-account-identity")).toBeNull();
  });

  it("认证成功后展示后端返回的真实身份与能力状态", async () => {
    mocks.authenticate.mockResolvedValue(connectedAccountView());

    renderPage();

    fireEvent.click(await screen.findByText("Access Token"));
    fireEvent.change(await screen.findByTestId("data-source-account-token-input"), {
      target: { value: "good-token" },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));

    const identity = await screen.findByTestId("data-source-account-identity");
    expect(identity.textContent).toContain("测试用户");
    expect(identity.textContent).toContain("@tester");
    // 连接成功后表单收起；再次展开「重新授权」时输入框必须为空，不回显历史 Token。
    fireEvent.click(screen.getByTestId("data-source-account-reauth"));
    expect(screen.getByTestId("data-source-account-token-input")).toHaveProperty(
      "value",
      "",
    );
    expect(screen.getByTestId("data-source-account-capability-collection.read").textContent).toBe(
      "可用",
    );
    expect(screen.getByTestId("data-source-account-capability-collection.write").textContent).toBe(
      "尚未实现",
    );
  });

  it("已连接时展示凭据信息、能力与折叠的收藏同步，解除连接需二次确认", async () => {
    mocks.get.mockResolvedValue(connectedAccountView());
    mocks.disconnect.mockResolvedValue(accountView());

    renderPage();

    expect((await screen.findByTestId("data-source-account-identity")).textContent).toContain(
      "@tester",
    );
    expect(screen.getByText("Access Token")).toBeTruthy();
    expect(screen.getByText("有效")).toBeTruthy();
    expect(screen.queryByTestId("data-source-sync-plan-start")).toBeNull();
    expect(screen.getByRole("button", { name: "个人收藏同步" })).toBeTruthy();
    expect(
      screen.getByTestId("data-source-account-capabilities-hint").textContent,
    ).toContain("Agent 读取的是本地库");

    fireEvent.click(screen.getByTestId("data-source-account-disconnect"));
    await screen.findAllByText("解除 Bangumi 账户连接？");
    const dialogs = document.querySelectorAll<HTMLElement>(".ant-modal-confirm");
    const dialog = dialogs[dialogs.length - 1];
    fireEvent.click(within(dialog).getByRole("button", { name: "解除连接" }));

    await waitFor(() => expect(mocks.disconnect).toHaveBeenCalledWith("bangumi.account"));
  });

  it("授权过期时提示重新授权，且不展示可用能力", async () => {
    mocks.get.mockResolvedValue(
      accountView({
        auth: authView({
          status: "expired",
          credential_status: "expired",
          capabilities: [
            { id: "collection.read", label: "读取个人收藏", state: "pending_authorization", note: null },
          ],
        }),
      }),
    );

    renderPage();

    expect(await screen.findByTestId("data-source-account-status")).toBeTruthy();
    expect(screen.getByTestId("data-source-account-status").textContent).toBe("授权已过期");
    expect(screen.queryByTestId("data-source-account-capabilities-hint")).toBeNull();
    fireEvent.click(screen.getByTestId("data-source-account-reauth-start"));
    expect(await screen.findByTestId("data-source-account-method")).toBeTruthy();
    expect(screen.getByTestId("data-source-account-capability-collection.read").textContent).toBe(
      "待授权",
    );
  });
});

describe("DataSourceDetailPage · TMDB 公开 API", () => {
  beforeEach(() => {
    mocks.routeId.value = "tmdb.api";
    mocks.get.mockResolvedValue(tmdbView());
  });

  it("未配置 Token 时区分「未启用 / 缺少 API Token / 可用」状态并提示填写", async () => {
    renderPage();

    expect(await screen.findByText("TMDB")).toBeTruthy();
    expect(screen.getByTestId("data-source-public-status").textContent).toBe(
      "缺少 API Token",
    );
    expect(screen.getByTestId("data-source-public-credential-missing")).toBeTruthy();
    expect(screen.getByText(/部署许可/)).toBeTruthy();
    expect(screen.getByTestId("data-source-public-test-status").textContent).toBe(
      "尚未进行连接测试",
    );
    expect(mocks.testConnection).not.toHaveBeenCalled();
  });

  it("停用时优先显示未启用，已配置 Token 且启用时显示可用", async () => {
    mocks.get.mockResolvedValue(
      tmdbView({ enabled: false, credential_configured: true }),
    );
    const disabled = renderPage();
    expect(await screen.findByTestId("data-source-public-status")).toBeTruthy();
    expect(screen.getByTestId("data-source-public-status").textContent).toBe("未启用");
    disabled.unmount();

    mocks.get.mockResolvedValue(
      tmdbView({
        availability: "available",
        configured: true,
        credential_configured: true,
        enabled: true,
      }),
    );
    renderPage();
    expect(await screen.findByTestId("data-source-public-status")).toBeTruthy();
    expect(screen.getByTestId("data-source-public-status").textContent).toBe("可用");
    expect(screen.queryByTestId("data-source-public-credential-missing")).toBeNull();
    expect(screen.getByText(/已配置 API Read Access Token/)).toBeTruthy();
  });

  it("Token 通过 secret 配置字段随 apply 提交，输入框不回显历史值", async () => {
    mocks.applyConfiguration.mockResolvedValue(
      tmdbView({
        availability: "available",
        configured: true,
        credential_configured: true,
        revision: 4,
      }),
    );

    renderPage();

    expect(await screen.findByText("TMDB")).toBeTruthy();
    // Token 输入框直接可见，不再需要展开折叠区。
    expect(screen.getByTestId("data-source-tmdb-config")).toBeTruthy();
    expect(
      screen.getByTestId("data-source-config-access_token"),
    ).toHaveProperty("value", "");
    fireEvent.change(screen.getByTestId("data-source-config-access_token"), {
      target: { value: " tmdb-read-token " },
    });
    fireEvent.click(screen.getByTestId("data-source-config-save"));

    await waitFor(() =>
      expect(mocks.applyConfiguration).toHaveBeenCalledWith("tmdb.api", {
        configuration: { language: "zh-CN", access_token: "tmdb-read-token" },
        expected_revision: 3,
      }),
    );
    expect(await screen.findByText("已配置 API Read Access Token（加密保存，不会回显）。")).toBeTruthy();
  });

  it("连接测试遇到 429 时展示速率限制提示", async () => {
    mocks.testConnection.mockRejectedValue(
      new ApiError(429, "rate_limited", "test_connection"),
    );

    renderPage();

    fireEvent.click(await screen.findByTestId("data-source-public-check"));

    expect(await screen.findByTestId("data-source-public-test-error")).toBeTruthy();
    expect(screen.getByTestId("data-source-public-test-error").textContent).toContain(
      "上游请求过于频繁，请稍后重试。",
    );
  });

  it("部署未开启读取许可时启用失败并提示，不伪造启用状态", async () => {
    mocks.get.mockResolvedValue(
      tmdbView({ enabled: false, credential_configured: true }),
    );
    mocks.setEnabled.mockRejectedValue(
      new ApiError(409, "deployment_locked", "enable"),
    );

    renderPage();

    fireEvent.click(await screen.findByTestId("data-source-public-toggle"));

    expect(await screen.findByTestId("data-source-public-toggle-error")).toBeTruthy();
    expect(
      screen.getByTestId("data-source-public-toggle-error").textContent,
    ).toContain("此部署未开启该数据源的读取许可。");
    expect(screen.getByTestId("data-source-public-status").textContent).toBe("未启用");
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
  });
});

describe("DataSourceDetailPage · 云端多账号个人数据源", () => {
  it("bangumi.account 在云端渲染 PersonalBangumiAccount，且不请求管理级详情接口", async () => {
    seedSnapshot({
      mode: "server_multi_user",
      dataSourcesAccess: "forbidden",
      personalBangumi: true,
    });
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          provider: "bangumi",
          source_id: "bangumi.account",
          source_enabled: true,
          oauth_available: false,
          oauth_hint: null,
          auth: authView(),
          last_test: { state: "untested", ok: null, error_code: null, message: null, checked_at: null },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    mocks.routeId.value = "bangumi.account";

    renderPage();

    expect(await screen.findByTestId("personal-bangumi-account")).toBeTruthy();
    expect(mocks.get).not.toHaveBeenCalled();
  });

  it("tmdb.personal 与 tmdb 别名在云端渲染 PersonalTmdb，且不请求管理级详情接口", async () => {
    seedSnapshot({
      mode: "server_multi_user",
      dataSourcesAccess: "forbidden",
      personalTmdb: true,
    });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ configured: false }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    mocks.routeId.value = "tmdb.personal";

    const view1 = renderPage();
    expect(await screen.findByTestId("tmdb-personal-credential")).toBeTruthy();
    expect(mocks.get).not.toHaveBeenCalled();
    view1.unmount();

    mocks.routeId.value = "tmdb";
    renderPage();
    expect(await screen.findByTestId("tmdb-personal-credential")).toBeTruthy();
    expect(mocks.get).not.toHaveBeenCalled();
  });

  it.each(["bangumi.public", "tmdb.api", "bangumi.archive"])(
    "云端拒绝访问管理级/公共数据源 %s 且不发起请求",
    (id) => {
      seedSnapshot({
        mode: "server_multi_user",
        dataSourcesAccess: "forbidden",
        personalBangumi: true,
        personalTmdb: true,
      });
      mocks.routeId.value = id;

      renderPage();

      expect(screen.getByTestId("data-source-detail-forbidden")).toBeTruthy();
      expect(mocks.get).not.toHaveBeenCalled();
    },
  );

  it("兼容本地能力快照未携带 deployment_mode 的场景，但云端身份仍 fail-closed", async () => {
    const entries = [{ id: "data_sources", version: 1, access: "available" as const }];
    useAuthStore.setState({
      status: "authenticated",
      identityMode: "local_single_user",
      identityEpoch: 1,
    });
    useFeatureStore.setState({
      status: "ready",
      error: null,
      snapshot: {
        entries,
        byId: new Map(entries.map((entry) => [entry.id, entry])),
        capabilities: null,
        backendKey: "http://localhost:3000",
        instanceId: null,
        identityEpoch: 1,
        stale: false,
      },
    });
    mocks.routeId.value = "bangumi.account";
    mocks.get.mockResolvedValueOnce(accountView());

    const localView = renderPage();
    expect(await screen.findByText("Bangumi 账户 API")).toBeTruthy();
    expect(mocks.get).toHaveBeenCalledWith("bangumi.account");
    localView.unmount();

    mocks.get.mockReset();
    useAuthStore.setState({
      status: "authenticated",
      identityMode: "server_multi_user",
      identityEpoch: 2,
    });
    renderPage();
    expect(screen.getByTestId("data-source-detail-loading")).toBeTruthy();
    expect(mocks.get).not.toHaveBeenCalled();
  });
});
