import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "antd";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: vi.fn(), back: vi.fn() }),
  useParams: () => ({ id: "mcp-demo" }),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));

import { IntegrationsListPage } from "./IntegrationsListPage";

const BUILTIN_SERVER = {
  server_id: "otakuneko-media",
  origin: "builtin",
  status: "connected",
  name: "Media MCP",
  description: "内置媒体库服务",
  version: "1.0.0",
  icon: null,
  tools: null,
  tool_count: 3,
  sections: null,
  manifest_invalid: false,
  error_code: null,
  last_success_at: null,
};

const BANGUMI_SERVER = {
  server_id: "otakuneko-bangumi",
  origin: "builtin",
  status: "connected",
  name: "Bangumi MCP",
  description: "Bangumi 平台查询服务",
  version: "1.0.0",
  icon: null,
  tools: [
    { name: "bangumi_api", title: "Bangumi API", description: "公开 API", read_only: true },
    { name: "bangumi_reviews", title: "社区评价", description: "评论与长评", read_only: true },
  ],
  tool_count: 2,
  sections: null,
  manifest_invalid: false,
  error_code: null,
  last_success_at: null,
  agent_enabled: true,
};

const TMDB_SERVER = {
  server_id: "otakuneko-tmdb",
  origin: "builtin",
  status: "connected",
  name: "TMDB MCP",
  description: "TMDB 在线作品资料",
  version: "1.0.0",
  icon: null,
  tools: null,
  tool_count: null,
  sections: null,
  manifest_invalid: false,
  error_code: null,
  last_success_at: null,
  agent_enabled: true,
};

const REGISTERED_SERVER = {
  server_id: "mcp-demo",
  display_name: "Demo MCP",
  origin: "user_registered",
  endpoint: "https://example.com/mcp",
  transport: "streamable_http",
  auth_type: "none",
  auth_status: "configured",
  auth_configured: true,
  enabled: true,
  status: "available",
  tool_count: 2,
  tools: [],
  last_error_code: null,
  last_checked_at: null,
  last_success_at: null,
  config_revision: 1,
  discovery_revision: 1,
  created_at: "2026-11-20T00:00:00Z",
  updated_at: "2026-11-20T00:00:00Z",
};

function serversView(
  overrides: {
    registeredServers?: unknown[];
    dynamicAvailable?: boolean;
    servers?: unknown[];
    core?: Record<string, unknown>;
  } = {},
) {
  return {
    core: {
      available: true,
      business_mcp_configured: true,
      server_id: "otakuneko-media",
      ...overrides.core,
    },
    servers: overrides.servers ?? [BUILTIN_SERVER],
    providers: [],
    registered_servers: overrides.registeredServers ?? [REGISTERED_SERVER],
    dynamic_registration: {
      available: overrides.dynamicAvailable ?? true,
    },
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage() {
  render(
    <App>
      <IntegrationsListPage />
    </App>,
  );
}

function textOf(element: HTMLElement): string {
  return element.textContent ?? "";
}

describe("IntegrationsListPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal("crypto", { randomUUID: () => "test-idempotency-key" });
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
    window.localStorage.clear();
  });

  it("分组展示内置服务与已添加的服务，并使用后端状态文案", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(jsonResponse(serversView())),
    );
    renderPage();

    expect(await screen.findByText("内置服务")).toBeTruthy();
    expect(screen.getByText("已添加的服务")).toBeTruthy();
    expect(await screen.findByTestId("mcp-media-card")).toBeTruthy();
    expect(textOf(screen.getByTestId("mcp-server-status-otakuneko-media"))).toBe(
      "已连接",
    );

    const registeredCard = await screen.findByTestId(
      "registered-server-card-mcp-demo",
    );
    expect(textOf(registeredCard)).toContain("Demo MCP");
    expect(textOf(registeredCard)).toContain("https://example.com/mcp");
    expect(
      textOf(screen.getByTestId("registered-server-status-mcp-demo")),
    ).toBe("可用");
    expect(screen.getByTestId("integrations-add-button")).toBeTruthy();
    expect(screen.queryByTestId("mcp-dynamic-unavailable")).toBeNull();
  });

  it("动态注册不可用时提示并禁用添加，已有服务仍可查看", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(
          jsonResponse(serversView({ dynamicAvailable: false })),
        ),
    );
    renderPage();

    const hint = await screen.findByTestId("mcp-dynamic-unavailable");
    expect(textOf(hint)).toContain("动态注册不可用");
    const addButton = screen.getByTestId(
      "integrations-add-button",
    ) as HTMLButtonElement;
    expect(addButton.disabled).toBe(true);
    // 已注册服务仍来自后端数据，不因动态注册开关被隐藏。
    expect(
      await screen.findByTestId("registered-server-card-mcp-demo"),
    ).toBeTruthy();
  });

  it("只显示实际返回的 Bangumi MCP 工具，并通过后端开关管理 Agent 启用状态", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(serversView({ servers: [BUILTIN_SERVER, BANGUMI_SERVER] })))
      .mockResolvedValueOnce(jsonResponse({ server_id: "otakuneko-bangumi", agent_enabled: false }));
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    const card = await screen.findByTestId("mcp-server-card-otakuneko-bangumi");
    expect(textOf(card)).toContain("2 个工具");
    expect(screen.getByTestId("mcp-tool-count-otakuneko-bangumi").textContent).toBe("2 个工具");
    expect(card.getAttribute("href")).toBe("/console/integrations/mcp/server/otakuneko-bangumi");

    fireEvent.click(screen.getByRole("switch", { name: "otakuneko-bangumi Agent 启用" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [toggleUrl, toggleInit] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(toggleUrl).toBe("/api/v2/mcp/servers/otakuneko-bangumi/agent");
    expect(toggleInit.method).toBe("PATCH");
    expect(JSON.parse(toggleInit.body as string)).toEqual({ enabled: false });
  });

  it("发现失败时工具数量保持未知，真实空目录才显示 0", async () => {
    const unknown = { ...BUILTIN_SERVER, tools: null, tool_count: null };
    const empty = { ...BUILTIN_SERVER, server_id: "otakuneko-bangumi", tools: [], tool_count: 0 };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(jsonResponse(serversView({ servers: [unknown, empty] }))),
    );
    renderPage();

    expect(await screen.findByText("工具数未知")).toBeTruthy();
    expect(screen.getByTestId("mcp-tool-count-otakuneko-bangumi").textContent).toBe("0 个工具");
  });

  it("后端响应缺少已添加/动态注册字段时降级处理而不崩溃", async () => {
    // 兼容尚未重启、仍是旧版 API 的后端：缺少新字段时按“动态注册不可用”处理。
    const legacy = serversView({ registeredServers: [] }) as Record<
      string,
      unknown
    >;
    delete legacy.registered_servers;
    delete legacy.dynamic_registration;
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(legacy)));
    renderPage();

    const hint = await screen.findByTestId("mcp-dynamic-unavailable");
    expect(textOf(hint)).toContain("动态注册不可用");
    expect(
      (screen.getByTestId("integrations-add-button") as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("删除用户服务需要确认，成功后就地移除并提示", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(serversView()))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    fireEvent.click(
      await screen.findByTestId("registered-server-delete-mcp-demo"),
    );

    const dialog = await screen.findByRole("dialog");
    expect(textOf(dialog)).toContain("删除后该 MCP 服务及其凭据将从后端移除");
    fireEvent.click(within(dialog).getByRole("button", { name: /删\s*除/ }));

    await waitFor(() =>
      expect(
        screen.queryByTestId("registered-server-card-mcp-demo"),
      ).toBeNull(),
    );
    const [deleteUrl, deleteInit] = fetchMock.mock.calls[1] as [
      string,
      RequestInit,
    ];
    expect(deleteUrl).toBe("/api/v2/mcp/servers/mcp-demo");
    expect(deleteInit.method).toBe("DELETE");
    expect(mocks.push).not.toHaveBeenCalledWith("/console/integrations/mcp/mcp-demo");
  });

  it("为 TMDB 首方服务提供 Agent 开关并提示关闭状态", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          serversView({ servers: [BUILTIN_SERVER, BANGUMI_SERVER, TMDB_SERVER] }),
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({ server_id: "otakuneko-tmdb", agent_enabled: false }),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    const card = await screen.findByTestId("mcp-server-card-otakuneko-tmdb");
    expect(card.getAttribute("href")).toBe(
      "/console/integrations/mcp/server/otakuneko-tmdb",
    );
    expect(screen.getByTestId("mcp-agent-toggle-otakuneko-tmdb")).toBeTruthy();
    expect(screen.queryByTestId("mcp-agent-disabled-hint")).toBeNull();

    fireEvent.click(
      screen.getByRole("switch", { name: "otakuneko-tmdb Agent 启用" }),
    );
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [toggleUrl, toggleInit] = fetchMock.mock.calls[1] as [
      string,
      RequestInit,
    ];
    expect(toggleUrl).toBe("/api/v2/mcp/servers/otakuneko-tmdb/agent");
    expect(toggleInit.method).toBe("PATCH");
    expect(JSON.parse(toggleInit.body as string)).toEqual({ enabled: false });
    expect(await screen.findByTestId("mcp-agent-disabled-hint")).toBeTruthy();
  });

  it("部署未开启 TMDB Agent 访问时在列表说明原因", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        jsonResponse(serversView({ core: { tmdb_mcp_configured: false } })),
      ),
    );
    renderPage();

    const hint = await screen.findByTestId("mcp-tmdb-unconfigured");
    expect(textOf(hint)).toContain("TMDB Agent 访问未开启");
    expect(screen.queryByTestId("mcp-server-card-otakuneko-tmdb")).toBeNull();
  });

  it("支持通过「插件」与「MCP 服务」页签筛选视图并保留帮助入口", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(jsonResponse(serversView())),
    );
    renderPage();

    expect(await screen.findByTestId("mcp-media-card")).toBeTruthy();
    expect(screen.getByTestId("registered-server-card-mcp-demo")).toBeTruthy();
    expect(screen.getByTestId("settings-help-help.integrations")).toBeTruthy();

    fireEvent.click(screen.getByTestId("integrations-tab-plugins"));
    expect(screen.getByTestId("mcp-media-card")).toBeTruthy();
    expect(screen.queryByTestId("registered-server-card-mcp-demo")).toBeNull();

    fireEvent.click(screen.getByTestId("integrations-tab-mcp"));
    expect(screen.queryByTestId("mcp-media-card")).toBeNull();
    expect(screen.getByTestId("registered-server-card-mcp-demo")).toBeTruthy();

    fireEvent.click(screen.getByTestId("integrations-tab-all"));
    expect(screen.getByTestId("mcp-media-card")).toBeTruthy();
    expect(screen.getByTestId("registered-server-card-mcp-demo")).toBeTruthy();
  });
});
