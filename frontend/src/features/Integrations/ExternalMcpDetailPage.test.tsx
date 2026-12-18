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
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

vi.mock("next/link", () => ({
  default: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}));

import { ExternalMcpDetailPage } from "./ExternalMcpDetailPage";

const TOOLS = [
  {
    tool_name: "search_media",
    capability_id: "mcp.demo.search_media",
    capability_version: "1",
    title: "搜索媒体",
    description: "在媒体库中搜索",
    input_schema: {
      type: "object",
      properties: { query: { type: "string" } },
    },
    read_only_hint: true,
  },
  {
    tool_name: "update_item",
    capability_id: "mcp.demo.update_item",
    capability_version: "2",
    title: null,
    description: "更新条目",
    input_schema: { type: "object" },
    read_only_hint: false,
  },
];

function serverView(overrides: Record<string, unknown> = {}) {
  return {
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
    tool_count: TOOLS.length,
    tools: TOOLS,
    last_error_code: null,
    last_checked_at: null,
    last_success_at: null,
    config_revision: 4,
    discovery_revision: 2,
    created_at: "2026-11-20T00:00:00Z",
    updated_at: "2026-11-20T00:00:00Z",
    ...overrides,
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
      <ExternalMcpDetailPage />
    </App>,
  );
}

function textOf(element: HTMLElement): string {
  return element.textContent ?? "";
}

describe("ExternalMcpDetailPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/");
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
    window.history.replaceState(null, "", "/");
  });

  it("完全由 ServerView 渲染状态、认证、工具与可折叠 Schema", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(jsonResponse(serverView())),
    );
    renderPage();

    expect(
      textOf(await screen.findByTestId("external-status")),
    ).toBe("可用");
    expect(screen.getByText("Demo MCP")).toBeTruthy();
    expect(screen.getByText("https://example.com/mcp")).toBeTruthy();
    expect(screen.getByText("已配置认证")).toBeTruthy();
    expect(screen.getByText("搜索媒体")).toBeTruthy();
    expect(screen.getByText("只读")).toBeTruthy();
    expect(screen.getByText("可写")).toBeTruthy();

    // input_schema 默认折叠，点击后展示完整 JSON。
    expect(screen.queryByTestId("tool-schema-search_media")).toBeNull();
    fireEvent.click(screen.getByTestId("tool-schema-toggle-search_media"));
    const schema = await screen.findByTestId("tool-schema-search_media");
    expect(textOf(schema)).toContain('"query"');

    // 非 available 时状态文案不使用「可用」。
    expect(textOf(screen.getByTestId("external-status"))).not.toBe("连接异常");
  });

  it("刷新调用 refresh 端点，编辑保存走 PATCH 并携带配置版本", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(serverView()))
      .mockResolvedValueOnce(jsonResponse(serverView({ status: "degraded" })))
      .mockResolvedValueOnce(
        jsonResponse(serverView({ display_name: "Demo MCP 2" })),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    await screen.findByTestId("external-status");
    fireEvent.click(screen.getByTestId("external-refresh-button"));
    await waitFor(() =>
      expect(fetchMock.mock.calls[1]?.[0]).toBe(
        "/api/v2/mcp/servers/mcp-demo/refresh",
      ),
    );
    expect((fetchMock.mock.calls[1]?.[1] as RequestInit).method).toBe("POST");
    // 刷新后的降级状态立即反映到页面。
    expect(textOf(await screen.findByTestId("external-status"))).toBe(
      "连接异常",
    );

    fireEvent.click(screen.getByTestId("external-edit-button"));
    const nameInput = (await screen.findByTestId(
      "external-name-input",
    )) as HTMLInputElement;
    expect(nameInput.value).toBe("Demo MCP");
    fireEvent.change(nameInput, { target: { value: "Demo MCP 2" } });
    fireEvent.click(screen.getByTestId("external-save-button"));

    await waitFor(() =>
      expect(fetchMock.mock.calls[2]?.[0]).toBe(
        "/api/v2/mcp/servers/mcp-demo",
      ),
    );
    const [patchUrl, patchInit] = fetchMock.mock.calls[2] as [
      string,
      RequestInit,
    ];
    expect(patchUrl).toBe("/api/v2/mcp/servers/mcp-demo");
    expect(patchInit.method).toBe("PATCH");
    expect(JSON.parse(patchInit.body as string)).toEqual({
      display_name: "Demo MCP 2",
      endpoint: "https://example.com/mcp",
      auth_type: "none",
      expected_config_revision: 4,
    });
    // 编辑区保存成功后关闭。
    await waitFor(() =>
      expect(screen.queryByTestId("external-save-button")).toBeNull(),
    );
  });

  it("服务不存在时展示错误提示与重试入口", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        jsonResponse({ error: { code: "not_found" } }, 404),
      ),
    );
    renderPage();

    const errorAlert = await screen.findByTestId("external-load-error");
    expect(textOf(errorAlert)).toContain("未找到该 MCP 服务。");
    expect(screen.getByTestId("external-load-retry")).toBeTruthy();
    expect(screen.queryByTestId("external-status")).toBeNull();
  });

  it("未授权 OAuth 服务展示授权按钮，调用 authorize 并打开授权页面", async () => {
    const openMock = vi.fn();
    vi.stubGlobal("open", openMock);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          serverView({
            auth_type: "oauth",
            auth_status: "reauth_required",
            auth_configured: false,
            status: "reauth_required",
            tool_count: 0,
            tools: [],
          }),
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          server_id: "mcp-demo",
          authorization_url:
            "https://auth.example.com/authorize?client_id=demo&state=opaque",
          state: "opaque",
          expires_at: "2026-11-23T00:10:00Z",
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    expect(textOf(await screen.findByTestId("external-status"))).toBe(
      "需要重新授权",
    );
    expect(screen.getByTestId("external-oauth-hint")).toBeTruthy();
    const authorizeButton = await screen.findByTestId(
      "external-authorize-button",
    );
    expect(textOf(authorizeButton)).toBe("重新授权");
    fireEvent.click(authorizeButton);

    await waitFor(() =>
      expect(fetchMock.mock.calls[1]?.[0]).toBe(
        "/api/v2/mcp/servers/mcp-demo/authorize",
      ),
    );
    expect((fetchMock.mock.calls[1]?.[1] as RequestInit).method).toBe("POST");
    await waitFor(() =>
      expect(openMock).toHaveBeenCalledWith(
        "https://auth.example.com/authorize?client_id=demo&state=opaque",
        "_blank",
        "noopener,noreferrer",
      ),
    );
    // 授权地址与 state 不渲染到页面上。
    expect(document.body.textContent ?? "").not.toContain("auth.example.com");
  });

  it("已授权 OAuth 服务支持取消授权并重新读取状态", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          serverView({
            auth_type: "oauth",
            auth_status: "authorized",
            auth_configured: true,
          }),
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          serverView({
            auth_type: "oauth",
            auth_status: "not_configured",
            auth_configured: false,
            status: "reauth_required",
            tool_count: 0,
            tools: [],
          }),
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    await screen.findByTestId("external-status");
    const revokeButton = await screen.findByTestId("external-revoke-button");
    expect(textOf(revokeButton)).toBe("取消授权");
    fireEvent.click(revokeButton);

    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: /取消授权/ }),
    );

    await waitFor(() =>
      expect(fetchMock.mock.calls[1]?.[0]).toBe(
        "/api/v2/mcp/servers/mcp-demo/revoke",
      ),
    );
    expect((fetchMock.mock.calls[1]?.[1] as RequestInit).method).toBe("POST");
    await waitFor(() =>
      expect(textOf(screen.getByTestId("external-status"))).toBe(
        "需要重新授权",
      ),
    );
    expect(await screen.findByTestId("external-authorize-button")).toBeTruthy();
  });

  it("OAuth 回调成功时提示结果、立即重新读取并清理 URL 参数", async () => {
    window.history.replaceState(
      null,
      "",
      "/console/integrations/mcp/mcp-demo?mcp_authorization=success",
    );
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          serverView({
            auth_type: "oauth",
            auth_status: "authorized",
            status: "pending_verification",
            tool_count: 0,
            tools: [],
          }),
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          serverView({ auth_type: "oauth", auth_status: "authorized" }),
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    await waitFor(() =>
      expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(2),
    );
    await screen.findByText("授权成功，正在刷新服务状态。");
    await waitFor(() =>
      expect(textOf(screen.getByTestId("external-status"))).toBe("可用"),
    );
    expect(window.location.search).toBe("");
  });

  it("OAuth 回调失败时展示中文错误并清理 URL 参数", async () => {
    window.history.replaceState(
      null,
      "",
      "/console/integrations/mcp/mcp-demo?mcp_authorization=error&error_code=oauth_authorization_denied",
    );
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        jsonResponse(
          serverView({
            auth_type: "oauth",
            auth_status: "reauth_required",
            auth_configured: false,
            status: "reauth_required",
            tool_count: 0,
            tools: [],
          }),
        ),
      ),
    );
    renderPage();

    await screen.findByTestId("external-status");
    await screen.findByText("授权已被取消。");
    expect(window.location.search).toBe("");
  });
});
