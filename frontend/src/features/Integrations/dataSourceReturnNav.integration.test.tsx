import { App } from "antd";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ProviderView } from "@/services/v2/providers";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  routeId: { value: "bangumi.account" },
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
  },
}));

import { DataSourceDetailPage } from "./DataSourceDetailPage";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

function makeAccountProvider(): ProviderView {
  return {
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
    summary: "个人收藏、观看进度及账户授权访问",
    description: "Bangumi 账户 API",
    capabilities: [],
    available_actions: [],
    actions: ["authorize", "authenticate"],
    resource: null,
    job: null,
    detail_path: "/console/settings/data-sources/bangumi.account",
    revision: 1,
    configuration_schema: [],
    configuration: {},
    last_test: null,
    auth: {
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
    },
  };
}

function makeTmdbProvider(): ProviderView {
  return {
    id: "tmdb.api",
    provider_id: "tmdb",
    source_id: "tmdb.api",
    name: "TMDB",
    kind: "online_api",
    builtin: true,
    registered: true,
    enabled: true,
    configured: false,
    credential_configured: false,
    availability: "needs_configuration",
    summary: "TMDB 在线作品资料",
    description: "TMDB 在线作品资料",
    capabilities: ["lookup_search", "lookup_detail"],
    available_actions: [],
    actions: ["enable", "disable", "apply", "test_connection"],
    resource: null,
    job: null,
    detail_path: "/console/settings/data-sources/tmdb.api",
    revision: 1,
    configuration_schema: [],
    configuration: { language: "zh-CN" },
    last_test: null,
  };
}

function renderPage() {
  return render(
    <App>
      <DataSourceDetailPage />
    </App>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  const entries = [{ id: "data_sources", version: 1, access: "available" as const }];
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries,
      byId: new Map(entries.map((entry) => [entry.id, entry])),
      capabilities: {
        deployment_mode: "local_single_user",
        personal_bangumi: false,
        personal_tmdb: false,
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
  cleanup();
  vi.unstubAllGlobals();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
  window.history.replaceState(null, "", "/");
});

describe("DataSourceDetailPage · MCP 返回定位恢复与白名单校验", () => {
  it("携带合法 MCP from 参数进入 Bangumi 账户与 TMDB 详情页时，返回链接可恢复原 MCP 页面与页签", async () => {
    const bangumiReturn =
      "/console/integrations/mcp/server/otakuneko-bangumi?section=settings#mcp-source-dependencies";
    window.history.replaceState(
      null,
      "",
      `/console/settings/data-sources/bangumi.account?from=${encodeURIComponent(bangumiReturn)}`,
    );
    mocks.routeId.value = "bangumi.account";
    mocks.get.mockResolvedValue(makeAccountProvider());

    const bangumiView = renderPage();
    const bangumiBack = await screen.findByTestId("data-source-back-link");
    await waitFor(() => expect(bangumiBack.getAttribute("href")).toBe(bangumiReturn));
    expect(bangumiBack.textContent).toContain("返回 Bangumi MCP");
    bangumiView.unmount();

    const tmdbReturn =
      "/console/integrations/mcp/server/otakuneko-tmdb?section=tools#mcp-source-dependencies";
    window.history.replaceState(
      null,
      "",
      `/console/settings/data-sources/tmdb.api?from=${encodeURIComponent(tmdbReturn)}`,
    );
    mocks.routeId.value = "tmdb.api";
    mocks.get.mockResolvedValue(makeTmdbProvider());

    renderPage();
    const tmdbBack = await screen.findByTestId("data-source-back-link");
    await waitFor(() => expect(tmdbBack.getAttribute("href")).toBe(tmdbReturn));
    expect(tmdbBack.textContent).toContain("返回 TMDB MCP");
  });

  it("遇到外部 URL 或协议相对地址 from 参数时拒绝跳转并安全回退到数据源列表", async () => {
    window.history.replaceState(
      null,
      "",
      `/console/settings/data-sources/bangumi.account?from=${encodeURIComponent("https://evil.example/phish")}`,
    );
    mocks.routeId.value = "bangumi.account";
    mocks.get.mockResolvedValue(makeAccountProvider());

    const view1 = renderPage();
    const back1 = await screen.findByTestId("data-source-back-link");
    expect(back1.getAttribute("href")).toBe("/console/settings/data-sources");
    expect(back1.textContent).toContain("数据源");
    view1.unmount();

    window.history.replaceState(
      null,
      "",
      `/console/settings/data-sources/tmdb.api?from=${encodeURIComponent("//evil.example/console/integrations")}`,
    );
    mocks.routeId.value = "tmdb.api";
    mocks.get.mockResolvedValue(makeTmdbProvider());

    renderPage();
    const back2 = await screen.findByTestId("data-source-back-link");
    expect(back2.getAttribute("href")).toBe("/console/settings/data-sources");
    expect(back2.textContent).toContain("数据源");
  });
});
