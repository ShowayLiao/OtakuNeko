import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  default: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}));

import { AddMcpPage } from "./AddMcpPage";
import { INTEGRATIONS_STORAGE_KEY } from "./data";

const PROBE_RESULT = {
  server: {
    display_name: "Demo MCP",
    origin: "user_registered",
    endpoint: "https://example.com/mcp",
    transport: "streamable_http",
    auth_type: "none",
    auth_status: "configured",
    auth_configured: true,
    enabled: true,
    status: "available",
    server_name: "demo-mcp",
    server_version: "1.0.0",
    protocol_version: "2025-03-26",
  },
  tools: [
    {
      tool_name: "search",
      capability_id: "mcp.demo.search",
      capability_version: "1",
      title: "搜索",
      description: "搜索示例",
      input_schema: { type: "object" },
      read_only_hint: true,
    },
    {
      tool_name: "fetch",
      capability_id: "mcp.demo.fetch",
      capability_version: "1",
      title: null,
      description: "读取示例",
      input_schema: { type: "object" },
      read_only_hint: false,
    },
  ],
  tool_count: 2,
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
  tools: PROBE_RESULT.tools,
  last_error_code: null,
  last_checked_at: null,
  last_success_at: null,
  config_revision: 1,
  discovery_revision: 1,
  created_at: "2026-11-20T00:00:00Z",
  updated_at: "2026-11-20T00:00:00Z",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage() {
  render(
    <App>
      <AddMcpPage />
    </App>,
  );
}

function textOf(element: HTMLElement): string {
  return element.textContent ?? "";
}

describe("AddMcpPage", () => {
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

  it("测试连接（probe，不落库）→ 展示结果 → 确认添加并返回列表", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(PROBE_RESULT))
      .mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER, 201));
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    fireEvent.change(screen.getByTestId("add-mcp-url-input"), {
      target: { value: "https://example.com/mcp" },
    });
    fireEvent.click(screen.getByTestId("add-mcp-probe-button"));

    const probeResult = await screen.findByTestId("add-mcp-probe-result");
    expect(textOf(probeResult)).toContain("demo-mcp");
    expect(textOf(probeResult)).toContain("2 个工具");
    expect(textOf(probeResult)).toContain("尚未保存，确认后才会添加");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [probeUrl, probeInit] = fetchMock.mock.calls[0] as [
      string,
      RequestInit,
    ];
    expect(probeUrl).toBe("/api/v2/mcp/servers/probe");
    expect(probeInit.method).toBe("POST");
    expect(JSON.parse(probeInit.body as string)).toEqual({
      endpoint: "https://example.com/mcp",
      transport: "streamable_http",
      auth_type: "none",
    });

    fireEvent.click(screen.getByTestId("add-mcp-confirm-button"));
    await waitFor(() =>
      expect(mocks.push).toHaveBeenCalledWith("/console/integrations"),
    );

    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [createUrl, createInit] = fetchMock.mock.calls[1] as [
      string,
      RequestInit,
    ];
    expect(createUrl).toBe("/api/v2/mcp/servers");
    expect(createInit.method).toBe("POST");
    // 凭据与配置只存在于内存和请求体，不写 localStorage。
    expect(window.localStorage.length).toBe(0);
  });

  it("探测失败时只展示简洁中文错误，且不允许确认添加", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      jsonResponse({ error: { code: "network_error" } }, 502),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderPage();

    fireEvent.change(screen.getByTestId("add-mcp-url-input"), {
      target: { value: "https://example.com/mcp" },
    });
    fireEvent.click(screen.getByTestId("add-mcp-probe-button"));

    const errorAlert = await screen.findByTestId("add-mcp-probe-error");
    expect(textOf(errorAlert)).toContain("无法连接 MCP 服务，请检查地址与网络。");
    expect(textOf(errorAlert)).not.toContain("network_error");
    expect(screen.queryByTestId("add-mcp-confirm-button")).toBeNull();
    expect(screen.queryByTestId("add-mcp-probe-result")).toBeNull();
  });

  it("检测到旧本地草稿时提示查看/重新提交，不再自动写入草稿", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    window.localStorage.setItem(
      INTEGRATIONS_STORAGE_KEY,
      JSON.stringify({
        schemaVersion: 1,
        drafts: [
          {
            id: "mcp-legacy1",
            name: "旧草稿服务",
            url: "https://legacy.example.com/mcp",
            transport: "streamable-http",
            authType: "bearer",
            createdAt: "2026-11-01T00:00:00.000Z",
            updatedAt: "2026-11-01T00:00:00.000Z",
          },
        ],
        toolPreferences: [],
      }),
    );
    renderPage();

    const notice = await screen.findByTestId("add-mcp-legacy-drafts");
    expect(textOf(notice)).toContain("检测到旧版本保存在本地的 MCP 草稿");
    expect(textOf(notice)).toContain("不会自动上传");

    fireEvent.click(screen.getByTestId("add-mcp-legacy-view-toggle"));
    const draftRow = await screen.findByTestId(
      "add-mcp-legacy-draft-mcp-legacy1",
    );
    expect(textOf(draftRow)).toContain("https://legacy.example.com/mcp");
    expect(textOf(draftRow)).toContain("Bearer Token");

    fireEvent.click(
      screen.getByTestId("add-mcp-legacy-resubmit-mcp-legacy1"),
    );
    expect(
      (screen.getByTestId("add-mcp-url-input") as HTMLInputElement).value,
    ).toBe("https://legacy.example.com/mcp");
    expect(
      (screen.getByTestId("add-mcp-name-input") as HTMLInputElement).value,
    ).toBe("旧草稿服务");
    // 用户尚未测试连接，因此不会自动提交。
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
