import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mcpService, type McpServersView } from "@/services/v2/mcp";

const API = "/api/v2/mcp/servers";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function noContentResponse(): Response {
  return new Response(null, { status: 204 });
}

function lastRequest(fetchMock: ReturnType<typeof vi.fn>) {
  const call = fetchMock.mock.calls.at(-1);
  expect(call).toBeDefined();
  const [url, init] = call as [string, RequestInit];
  return {
    url,
    method: init.method,
    headers: init.headers as Record<string, string>,
    body:
      typeof init.body === "string"
        ? (JSON.parse(init.body) as unknown)
        : undefined,
  };
}

const SERVERS_VIEW: McpServersView = {
  core: {
    available: true,
    business_mcp_configured: true,
    server_id: "otakuneko-media",
  },
  servers: [],
  providers: [],
  registered_servers: [],
  dynamic_registration: { available: true },
};

const REGISTERED_SERVER = {
  server_id: "mcp-demo",
  display_name: "Demo MCP",
  origin: "user_registered",
  endpoint: "https://example.com/mcp",
  transport: "streamable_http",
  auth_type: "bearer",
  auth_status: "configured",
  auth_configured: true,
  enabled: true,
  status: "available",
  tool_count: 1,
  tools: [],
  last_error_code: null,
  last_checked_at: null,
  last_success_at: null,
  config_revision: 1,
  discovery_revision: 1,
  created_at: "2026-11-20T00:00:00Z",
  updated_at: "2026-11-20T00:00:00Z",
};

describe("mcpService", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("crypto", { randomUUID: () => "test-idempotency-key" });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("directory() 读取内置目录与注册列表", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(SERVERS_VIEW));

    await expect(mcpService.directory()).resolves.toEqual(SERVERS_VIEW);
    const request = lastRequest(fetchMock);
    expect(request.url).toBe(API);
    expect(request.method).toBe("GET");
    expect(request.headers["Idempotency-Key"]).toBeUndefined();
  });

  it("probe() 只发送候选配置，不落库也不写本地存储", async () => {
    const probeResult = {
      server: {
        display_name: "Demo MCP",
        origin: "user_registered",
        endpoint: "https://example.com/mcp",
        transport: "streamable_http",
        auth_type: "bearer",
        auth_status: "configured",
        auth_configured: true,
        enabled: true,
        status: "available",
        server_name: "demo",
        server_version: "1.0.0",
        protocol_version: "2025-03-26",
      },
      tools: [],
      tool_count: 0,
    };
    fetchMock.mockResolvedValueOnce(jsonResponse(probeResult));

    const candidate = {
      endpoint: "https://example.com/mcp",
      transport: "streamable_http" as const,
      auth_type: "bearer" as const,
      credential: { kind: "bearer" as const, token: "secret-token" },
    };
    await expect(mcpService.probe(candidate)).resolves.toEqual(probeResult);

    const request = lastRequest(fetchMock);
    expect(request.url).toBe(`${API}/probe`);
    expect(request.method).toBe("POST");
    expect(request.body).toEqual(candidate);
    expect(request.headers["Idempotency-Key"]).toBe("test-idempotency-key");
    expect(window.localStorage.length).toBe(0);
  });

  it("createServer() 提交候选配置并返回 ServerView", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER, 201));

    await expect(
      mcpService.createServer({
        endpoint: "https://example.com/mcp",
        transport: "streamable_http",
        auth_type: "none",
      }),
    ).resolves.toEqual(REGISTERED_SERVER);

    const request = lastRequest(fetchMock);
    expect(request.url).toBe(API);
    expect(request.method).toBe("POST");
    expect(request.body).toEqual({
      endpoint: "https://example.com/mcp",
      transport: "streamable_http",
      auth_type: "none",
    });
  });

  it("getServer() 对 server_id 做 URL 编码", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER));

    await mcpService.getServer("mcp demo/1");

    expect(lastRequest(fetchMock).url).toBe(`${API}/mcp%20demo%2F1`);
  });

  it("updateServer() 使用 PATCH 与乐观并发版本号", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER));

    await mcpService.updateServer("mcp-demo", {
      display_name: "Demo",
      expected_config_revision: 1,
    });

    const request = lastRequest(fetchMock);
    expect(request.url).toBe(`${API}/mcp-demo`);
    expect(request.method).toBe("PATCH");
    expect(request.body).toEqual({
      display_name: "Demo",
      expected_config_revision: 1,
    });
  });

  it("deleteServer() 处理 204 空响应", async () => {
    fetchMock.mockResolvedValueOnce(noContentResponse());

    await expect(mcpService.deleteServer("mcp-demo")).resolves.toBeUndefined();
    expect(lastRequest(fetchMock).method).toBe("DELETE");
  });

  it("refreshServer()/probeServer()/serverTools() 命中对应端点", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER))
      .mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER))
      .mockResolvedValueOnce(
        jsonResponse({ server_id: "mcp-demo", tool_count: 0, tools: [] }),
      );

    await mcpService.refreshServer("mcp-demo");
    expect(lastRequest(fetchMock).url).toBe(`${API}/mcp-demo/refresh`);
    expect(lastRequest(fetchMock).method).toBe("POST");

    await mcpService.probeServer("mcp-demo");
    expect(lastRequest(fetchMock).url).toBe(`${API}/mcp-demo/probe`);
    expect(lastRequest(fetchMock).method).toBe("POST");

    await mcpService.serverTools("mcp-demo");
    expect(lastRequest(fetchMock).url).toBe(`${API}/mcp-demo/tools`);
    expect(lastRequest(fetchMock).method).toBe("GET");
  });

  it("authorizeServer()/revokeServer() 使用 POST 并携带写请求幂等键", async () => {
    const authorization = {
      server_id: "mcp-demo",
      authorization_url:
        "https://auth.example.com/authorize?client_id=demo&state=opaque",
      state: "opaque",
      expires_at: "2026-11-23T00:10:00Z",
    };
    fetchMock
      .mockResolvedValueOnce(jsonResponse(authorization))
      .mockResolvedValueOnce(jsonResponse(REGISTERED_SERVER));

    await expect(mcpService.authorizeServer("mcp-demo")).resolves.toEqual(
      authorization,
    );
    let request = lastRequest(fetchMock);
    expect(request.url).toBe(`${API}/mcp-demo/authorize`);
    expect(request.method).toBe("POST");
    expect(request.headers["Idempotency-Key"]).toBe("test-idempotency-key");

    await expect(mcpService.revokeServer("mcp-demo")).resolves.toEqual(
      REGISTERED_SERVER,
    );
    request = lastRequest(fetchMock);
    expect(request.url).toBe(`${API}/mcp-demo/revoke`);
    expect(request.method).toBe("POST");
    expect(request.headers["Idempotency-Key"]).toBe("test-idempotency-key");
  });
});
