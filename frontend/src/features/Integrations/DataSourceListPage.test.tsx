import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ProviderAuthView, ProviderView } from "@/services/v2/providers";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  push: vi.fn(),
  bangumiGet: vi.fn(),
  httpRequest: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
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
    list: mocks.list,
  },
}));

vi.mock("@/services/v2/bangumiAccount", () => ({
  bangumiAccountService: {
    get: mocks.bangumiGet,
  },
}));

vi.mock("@/services/v2/http", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/http")>();
  return { ...actual, request: mocks.httpRequest };
});

import { DataSourceListPage } from "./DataSourceListPage";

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
    capabilities: [],
    ...overrides,
  };
}

function provider(overrides: Partial<ProviderView> = {}): ProviderView {
  return {
    id: "bangumi.public",
    provider_id: "bangumi",
    provider_name: "Bangumi",
    source_id: "bangumi.public",
    source_name: "公开 API",
    name: "Bangumi 公开 API",
    kind: "online_api",
    builtin: true,
    registered: true,
    enabled: true,
    configured: true,
    availability: "available",
    summary: "作品检索与公开媒体信息",
    capabilities: ["lookup_search", "lookup_detail"],
    available_actions: [],
    actions: ["disable"],
    resource: null,
    job: null,
    detail_path: "/console/settings/data-sources/bangumi.public",
    revision: 1,
    auth: null,
    ...overrides,
  };
}

const SOURCES: ProviderView[] = [
  provider(),
  provider({
    id: "bangumi.account",
    provider_id: "bangumi",
    provider_name: "Bangumi",
    source_id: "bangumi.account",
    source_name: "账户 API",
    name: "Bangumi 账户 API",
    summary: "个人收藏、观看进度及账户授权访问",
    capabilities: [],
    actions: ["authorize"],
    detail_path: "/console/settings/data-sources/bangumi.account",
    auth: authView({
      status: "connected",
      identity: {
        display_name: "测试用户",
        username: "tester",
        avatar_url: null,
        external_account_id: "42",
      },
      method: "oauth",
      credential_status: "valid",
      binding_id: "binding-1",
    }),
  }),
  provider({
    id: "bangumi.archive",
    provider_id: "bangumi",
    provider_name: "Bangumi",
    source_id: "bangumi.archive",
    source_name: "Archive",
    name: "Bangumi Archive",
    kind: "local_archive",
    summary: "本地离线数据集",
    availability: "not_ready",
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
    detail_path: "/console/settings/data-sources/bangumi.archive",
  }),
];

beforeEach(() => {
  mocks.list.mockReset();
  mocks.push.mockReset();
  mocks.bangumiGet.mockReset();
  mocks.httpRequest.mockReset();
  seedSnapshot({ mode: "local_single_user", dataSourcesAccess: "available" });
});

afterEach(() => {
  vi.unstubAllGlobals();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
});

describe("DataSourceListPage", () => {
  it("只渲染后端返回的数据源，状态文案来自视图", async () => {
    mocks.list.mockResolvedValue({ items: SOURCES });

    render(<DataSourceListPage />);

    expect(await screen.findByText("Bangumi")).toBeTruthy();
    expect(screen.getByText("公开 API")).toBeTruthy();
    expect(screen.getByText("账户 API")).toBeTruthy();
    expect(screen.getByText("Archive")).toBeTruthy();
    expect(screen.getByTestId("data-source-group-bangumi").textContent).toContain("3 个渠道");
    expect(screen.getByText("作品检索与公开媒体信息")).toBeTruthy();
    expect(screen.getByText("个人收藏、观看进度及账户授权访问")).toBeTruthy();

    expect(screen.getByTestId("data-source-status-bangumi.public").textContent).toBe(
      "已启用",
    );
    expect(screen.getByTestId("data-source-status-bangumi.account").textContent).toBe(
      "已启用 · 已授权 @tester",
    );
    expect(screen.getByTestId("data-source-status-bangumi.archive").textContent).toBe(
      "未下载",
    );

    // 页面不再提供顶部刷新按钮或额外的 Bangumi 登录入口。
    expect(screen.queryByText("刷新")).toBeNull();
    expect(screen.queryByText("登录 Bangumi")).toBeNull();
  });

  it("账户源未连接 / 授权失效时展示对应状态", async () => {
    mocks.list.mockResolvedValue({
      items: [
        provider({
          id: "bangumi.account",
          provider_id: "bangumi",
          provider_name: "Bangumi",
          source_id: "bangumi.account",
          source_name: "账户 API",
          name: "Bangumi 账户 API",
          auth: authView({ status: "disconnected" }),
        }),
      ],
    });

    render(<DataSourceListPage />);

    expect((await screen.findByTestId("data-source-status-bangumi.account")).textContent).toBe(
      "已启用 · 未连接账户",
    );
  });

  it("配置按钮跳转到后端返回的 detail_path", async () => {
    mocks.list.mockResolvedValue({ items: SOURCES });

    render(<DataSourceListPage />);

    fireEvent.click(await screen.findByTestId("data-source-manage-bangumi.account"));
    expect(mocks.push).toHaveBeenCalledWith(
      "/console/settings/data-sources/bangumi.account",
    );

    const link = screen.getByTestId("data-source-name-bangumi.public");
    expect(link.getAttribute("href")).toBe(
      "/console/settings/data-sources/bangumi.public",
    );
  });

  it("列表为空时展示空态", async () => {
    mocks.list.mockResolvedValue({ items: [] });

    render(<DataSourceListPage />);

    expect(await screen.findByTestId("data-source-list-empty")).toBeTruthy();
  });

  it("读取失败时展示错误并可重试", async () => {
    mocks.list
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce({ items: SOURCES });

    render(<DataSourceListPage />);

    expect(await screen.findByTestId("data-source-list-error")).toBeTruthy();
    fireEvent.click(screen.getByTestId("data-source-list-retry"));

    await waitFor(() => expect(screen.getByText("公开 API")).toBeTruthy());
    expect(mocks.list).toHaveBeenCalledTimes(2);
  });

  it("云端多账号模式仅渲染个人数据源卡片且不请求管理级列表接口", async () => {
    seedSnapshot({
      mode: "server_multi_user",
      dataSourcesAccess: "forbidden",
      personalBangumi: true,
      personalTmdb: true,
    });
    mocks.bangumiGet.mockResolvedValueOnce({
      provider: "bangumi",
      source_id: "bangumi.account",
      source_enabled: true,
      oauth_available: false,
      oauth_hint: null,
      auth: authView({
        status: "connected",
        identity: {
          display_name: "Alice",
          username: "alice",
          avatar_url: null,
          external_account_id: "1",
        },
        method: "access_token",
        credential_status: "valid",
        binding_id: "b-1",
      }),
      last_test: { state: "untested", ok: null, error_code: null, message: null, checked_at: null },
    });
    mocks.httpRequest.mockResolvedValueOnce({ configured: false });

    render(<DataSourceListPage />);

    expect(await screen.findByTestId("data-source-group-personal")).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByTestId("data-source-status-bangumi.account").textContent).toBe("已配置"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("data-source-status-tmdb.personal").textContent).toBe("未配置"),
    );
    expect(screen.getByTestId("data-source-name-bangumi.account").getAttribute("href")).toBe(
      "/console/settings/data-sources/bangumi.account",
    );
    expect(screen.getByTestId("data-source-name-tmdb.personal").getAttribute("href")).toBe(
      "/console/settings/data-sources/tmdb.personal",
    );
    expect(screen.getByTestId("data-source-cloud-admin-note").textContent).toContain("部署管理员");
    expect(screen.queryByTestId("data-source-name-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("data-source-name-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("data-source-name-bangumi.archive")).toBeNull();
    expect(mocks.list).not.toHaveBeenCalled();
  });

  it("兼容本地能力快照未携带 deployment_mode 的场景，但云端身份仍 fail-closed", async () => {
    const entries = [{ id: "data_sources", version: 1, access: "available" as const }];
    useAuthStore.setState({
      status: "authenticated",
      identityMode: null,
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
    mocks.list.mockResolvedValueOnce({ items: SOURCES });

    const localView = render(<DataSourceListPage />);
    expect(await screen.findByText("公开 API")).toBeTruthy();
    expect(mocks.list).toHaveBeenCalledTimes(1);
    localView.unmount();

    mocks.list.mockReset();
    useAuthStore.setState({
      status: "authenticated",
      identityMode: "server_multi_user",
      identityEpoch: 2,
    });
    render(<DataSourceListPage />);
    expect(screen.getByTestId("data-source-list-loading")).toBeTruthy();
    expect(mocks.list).not.toHaveBeenCalled();
  });

  it("uses dual-color SettingsPageTitle for 数据源 header", async () => {
    mocks.list.mockResolvedValue({ items: [] });
    render(<DataSourceListPage />);
    const heading = await screen.findByRole("heading", { level: 1 });
    expect(heading.textContent).toContain("数据源");
    expect(heading.querySelectorAll("span").length).toBeGreaterThanOrEqual(2);
  });
});
