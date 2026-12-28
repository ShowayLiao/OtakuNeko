import { App } from "antd";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  directory: vi.fn(),
  readResource: vi.fn(),
  setAgentEnabled: vi.fn(),
}));

vi.mock("next/link", () => ({
  default: ({ children, ...rest }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));
vi.mock("@/services/v2/mcp", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/mcp")>();
  return {
    ...actual,
    mcpService: {
      directory: mocks.directory,
      readResource: mocks.readResource,
      setAgentEnabled: mocks.setAgentEnabled,
    },
  };
});

import { McpDetailPage } from "./McpDetailPage";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

const MEDIA_TOOLS = [
  "media_search",
  "media_get_detail",
  "media_get_relations",
  "media_get_broadcasts",
  "media_batch_get",
  "library_list",
  "library_query",
  "library_stats",
  "library_history",
  "progress_get",
].map((name) => ({ name, title: name, description: name === "media_search" ? "只查本地目录" : "本地读取", read_only: true }));

function directory(
  server: Record<string, unknown>,
  coreOverrides: Record<string, unknown> = {},
) {
  return {
    core: {
      available: true,
      business_mcp_configured: true,
      server_id: "otakuneko-media",
      ...coreOverrides,
    },
    servers: [server],
    providers: [],
  };
}

const TMDB_TOOLS = [
  "tmdb_search",
  "tmdb_get_work",
  "tmdb_get_season",
  "tmdb_get_episode",
].map((name) => ({
  name,
  title: name,
  description: "TMDB 在线只读",
  read_only: true,
}));

const BASE_TMDB_SOURCE = {
  source_id: "tmdb.api",
  name: "TMDB API",
  registered: true,
  enabled: true,
  available: false,
  status: "needs_configuration",
  reason: "source_needs_configuration",
  capabilities: ["lookup_search", "lookup_detail"],
  detail_path: "/console/settings/data-sources/tmdb.api",
  version: null,
  freshness_seconds: null,
  attribution_text:
    "This product uses the TMDB API but is not endorsed or certified by TMDB.",
};

function tmdbServer(
  sourceOverrides: Record<string, unknown> = {},
  serverOverrides: Record<string, unknown> = {},
) {
  return {
    server_id: "otakuneko-tmdb",
    origin: "builtin",
    status: "connected",
    name: "TMDB MCP",
    description: "TMDB 在线作品资料（只读）",
    version: "1.0.0",
    icon: null,
    tools: TMDB_TOOLS,
    tool_count: TMDB_TOOLS.length,
    sections: [{ id: "tools", title: "工具", type: "mcp_tools" }],
    manifest_invalid: false,
    error_code: null,
    last_success_at: null,
    agent_enabled: true,
    source_dependencies: {
      provider_id: "tmdb",
      provider_name: "TMDB",
      sources: [{ ...BASE_TMDB_SOURCE, ...sourceOverrides }],
      tools: TMDB_TOOLS.map((tool) => ({
        tool_name: tool.name,
        source_ids: ["tmdb.api"],
        available_source_ids: [],
        availability: "unavailable",
      })),
    },
    ...serverOverrides,
  };
}

function renderPage(serverId: string) {
  render(
    <App>
      <McpDetailPage serverId={serverId} />
    </App>,
  );
}

/** Legacy data-source management is only reachable by a confirmed local owner. */
function seedLocalManagement() {
  const entries = [{ id: "data_sources", version: 1, access: "available" as const }];
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries,
      byId: new Map(entries.map((entry) => [entry.id, entry])),
      capabilities: {
        deployment_mode: "local_single_user",
        personal_tmdb: false,
        personal_bangumi: false,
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

describe("McpDetailPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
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
  });

  it("groups Media MCP tools by real local business capability counts", async () => {
    mocks.directory.mockResolvedValue(directory({
      server_id: "otakuneko-media",
      origin: "builtin",
      status: "connected",
      name: "Media MCP",
      description: "本地媒体业务",
      version: "1.0.0",
      icon: null,
      tools: MEDIA_TOOLS,
      tool_count: MEDIA_TOOLS.length,
      sections: [{ id: "tools", title: "工具", type: "mcp_tools" }],
      manifest_invalid: false,
      error_code: null,
      last_success_at: null,
      agent_enabled: true,
    }));

    renderPage("otakuneko-media");

    expect(await screen.findByTestId("mcp-tool-group-catalog")).toBeTruthy();
    expect(screen.getByTestId("mcp-tool-group-catalog").textContent).toContain("5 个工具");
    expect(screen.getByTestId("mcp-tool-group-library").textContent).toContain("4 个工具");
    expect(screen.getByTestId("mcp-tool-group-progress").textContent).toContain("1 个工具");
    expect(screen.getAllByText("只查本地目录").length).toBe(1);
    expect(screen.getByTestId("tool-read-only-media_search").textContent).toBe("只读");
  });

  it("shows archive-only Source state without claiming Bangumi API or community tools can use it", async () => {
    seedLocalManagement();
    mocks.directory.mockResolvedValue(directory({
      server_id: "otakuneko-bangumi",
      origin: "builtin",
      status: "connected",
      name: "Bangumi MCP",
      description: "Bangumi 原生查询",
      version: "1.0.0",
      icon: null,
      tools: [
        { name: "bangumi_api", title: "Bangumi API", description: "公开 API", read_only: true },
        { name: "bangumi_reviews", title: "社区评价", description: "评论和长评", read_only: true },
      ],
      tool_count: 2,
      sections: [{ id: "tools", title: "工具", type: "mcp_tools" }],
      manifest_invalid: false,
      error_code: null,
      last_success_at: null,
      agent_enabled: true,
      source_dependencies: {
        provider_id: "bangumi",
        provider_name: "Bangumi",
        sources: [
          {
            source_id: "bangumi.public",
            name: "公开 API",
            registered: true,
            enabled: false,
            available: false,
            status: "disabled",
            reason: "source_disabled",
            capabilities: ["lookup_search", "lookup_detail"],
            detail_path: "/console/settings/data-sources/bangumi.public",
            version: null,
            freshness_seconds: null,
          },
          {
            source_id: "bangumi.archive",
            name: "Archive",
            registered: true,
            enabled: true,
            available: true,
            status: "available",
            reason: null,
            capabilities: ["lookup_search", "lookup_detail"],
            detail_path: "/console/settings/data-sources/bangumi.archive",
            version: "2026-11-20",
            freshness_seconds: 86400,
          },
        ],
        tools: [
          {
            tool_name: "bangumi_api",
            source_ids: ["bangumi.public"],
            available_source_ids: [],
            availability: "unavailable",
          },
          {
            tool_name: "bangumi_reviews",
            source_ids: ["bangumi.public"],
            available_source_ids: [],
            availability: "unavailable",
          },
        ],
      },
    }));

    renderPage("otakuneko-bangumi");

    const archiveDependency = await screen.findByTestId("mcp-source-dependency-bangumi.archive");
    expect(archiveDependency.textContent).toContain(
      "离线查询 · 版本 2026-11-20",
    );
    expect(screen.getByTestId("mcp-tool-source-support-bangumi_api").textContent).toContain("不可用");
    expect(screen.getByTestId("mcp-tool-source-support-bangumi_reviews").textContent).toContain("不可用");
    expect(screen.getByTestId("mcp-source-manage-bangumi.public").getAttribute("href")).toBe(
      "/console/settings/data-sources/bangumi.public",
    );
  });

  it("labels a TMDB source without token as 缺少 API Token and shows attribution", async () => {
    seedLocalManagement();
    mocks.directory.mockResolvedValue(
      directory(tmdbServer(), { tmdb_mcp_configured: false }),
    );
    renderPage("otakuneko-tmdb");

    const dependency = await screen.findByTestId("mcp-source-dependency-tmdb.api");
    expect(dependency.textContent).toContain("缺少 API Token");
    expect(screen.getByTestId("mcp-tmdb-deployment").textContent).toContain(
      "未开启 Agent 许可",
    );
    expect(screen.getByTestId("mcp-tmdb-source-hint").textContent).toContain(
      "API Token",
    );
    expect(screen.getByTestId("mcp-tmdb-token-hint").textContent).toContain(
      "API Read Access Token",
    );
    expect(screen.getByTestId("mcp-tmdb-attribution").textContent).toBe(
      "This product uses the TMDB API but is not endorsed or certified by TMDB.",
    );
    expect(screen.getByTestId("mcp-agent-toggle-otakuneko-tmdb")).toBeTruthy();
    expect(
      screen.getByTestId("mcp-source-manage-tmdb.api").getAttribute("href"),
    ).toBe("/console/settings/data-sources/tmdb.api");
  });

  it("labels unregistered and unavailable TMDB sources without claiming they work", async () => {
    seedLocalManagement();
    mocks.directory.mockResolvedValue(
      directory(
        tmdbServer({
          registered: false,
          enabled: false,
          available: false,
          status: "not_registered",
          reason: "provider_not_registered",
        }),
      ),
    );
    renderPage("otakuneko-tmdb");

    const dependency = await screen.findByTestId("mcp-source-dependency-tmdb.api");
    expect(dependency.textContent).toContain("未注册");
    expect(screen.getByTestId("mcp-tmdb-source-hint").textContent).toContain(
      "数据源未注册",
    );
    expect(
      screen.getByTestId("mcp-tool-source-support-tmdb_search").textContent,
    ).toContain("不可用");
  });

  it("labels a disabled TMDB source as 未启用", async () => {
    seedLocalManagement();
    mocks.directory.mockResolvedValue(
      directory(
        tmdbServer({
          registered: true,
          enabled: false,
          available: false,
          status: "disabled",
          reason: "source_disabled",
        }),
      ),
    );
    renderPage("otakuneko-tmdb");

    const dependency = await screen.findByTestId("mcp-source-dependency-tmdb.api");
    expect(dependency.textContent).toContain("未启用");
    expect(screen.getByTestId("mcp-tmdb-source-hint").textContent).toContain(
      "数据源未启用",
    );
  });

  it("labels an available TMDB source and allowed deployment", async () => {
    seedLocalManagement();
    mocks.directory.mockResolvedValue(
      directory(
        tmdbServer({
          available: true,
          enabled: true,
          status: "available",
          reason: null,
        }),
        { tmdb_mcp_configured: true },
      ),
    );
    renderPage("otakuneko-tmdb");

    const dependency = await screen.findByTestId("mcp-source-dependency-tmdb.api");
    expect(dependency.textContent).toContain("可用");
    expect(screen.getByTestId("mcp-tmdb-deployment").textContent).toContain(
      "已允许 Agent 访问 TMDB",
    );
    expect(screen.getByTestId("mcp-tmdb-source-hint").textContent).toContain(
      "TMDB 可用",
    );
  });

  it("explains the TMDB deployment and endpoint gate when the server is absent", async () => {
    mocks.directory.mockResolvedValue({
      core: {
        available: true,
        business_mcp_configured: true,
        server_id: "otakuneko-media",
        tmdb_mcp_configured: false,
      },
      servers: [],
      providers: [],
    });
    renderPage("otakuneko-tmdb");

    expect(await screen.findByTestId("mcp-detail-unregistered")).toBeTruthy();
    const hint = screen.getByTestId("mcp-tmdb-unavailable-hint");
    expect(hint.textContent).toContain("部署未开启");
  });

  it("shows read-only personal Bangumi status in cloud mode with a link to data sources and no inline form", async () => {
    useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    useFeatureStore.setState({
      status: "ready",
      error: null,
      snapshot: {
        entries: [],
        byId: new Map(),
        capabilities: {
          deployment_mode: "server_multi_user",
          personal_tmdb: false,
          personal_bangumi: true,
          trial_model: { available: false, paused: false },
          bangumi_sync: { available: true },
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
    const account = {
      provider: "bangumi",
      source_id: "bangumi.account",
      source_enabled: true,
      oauth_available: false,
      oauth_hint: "尚未配置 OAuth 应用",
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
      last_test: { state: "untested", ok: null, error_code: null, message: null, checked_at: null },
    };
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify(account), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const sources = [
      ["bangumi.public", "公开 API"],
      ["bangumi.archive", "Archive"],
    ].map(([source_id, name]) => ({
      source_id,
      name,
      registered: true,
      enabled: true,
      available: true,
      status: "available",
      reason: null,
      capabilities: [],
      detail_path: `/console/settings/data-sources/${source_id}`,
      version: null,
      freshness_seconds: null,
    }));
    mocks.directory.mockResolvedValue(
      directory({
        server_id: "otakuneko-bangumi",
        origin: "builtin",
        status: "connected",
        name: "Bangumi MCP",
        description: "Bangumi 平台查询服务",
        version: "1.0.0",
        icon: "/icons/bangumi-mcp.svg",
        tools: [],
        tool_count: 0,
        sections: [{ id: "tools", title: "工具", type: "mcp_tools" }],
        manifest_invalid: false,
        error_code: null,
        last_success_at: null,
        agent_enabled: true,
        source_dependencies: {
          provider_id: "bangumi",
          provider_name: "Bangumi",
          sources,
          tools: [],
        },
      }),
    );

    renderPage("otakuneko-bangumi");

    await waitFor(() =>
      expect(screen.getByTestId("mcp-personal-source-state").textContent).toBe("未配置"),
    );
    expect(screen.queryByTestId("personal-bangumi-account")).toBeNull();
    expect(screen.queryByLabelText("Bangumi Access Token")).toBeNull();
    expect(screen.getByTestId("mcp-agent-toggle-otakuneko-bangumi")).toBeTruthy();
    const gotoLink = screen.getByTestId("mcp-goto-data-source-config");
    expect(gotoLink.textContent).toContain("前往数据源处管理");
    expect(gotoLink.getAttribute("href")).toBe(
      `/console/settings/data-sources/bangumi.account?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-bangumi?section=tools#mcp-source-dependencies",
      )}`,
    );
    expect(screen.queryByTestId("mcp-source-dependency-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.archive")).toBeNull();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/bangumi/account");
    expect(init.credentials).toBe("same-origin");
  });

  it("shows read-only personal TMDB status in cloud mode with a link to data sources and no inline form", async () => {
    useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    useFeatureStore.setState({
      status: "ready",
      error: null,
      snapshot: {
        entries: [],
        byId: new Map(),
        capabilities: {
          deployment_mode: "server_multi_user",
          personal_tmdb: true,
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
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ configured: false }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    mocks.directory.mockResolvedValue(
      directory(
        tmdbServer(
          {
            available: true,
            enabled: true,
            status: "available",
            reason: null,
          },
          {},
        ),
        { tmdb_mcp_configured: true },
      ),
    );

    renderPage("otakuneko-tmdb");

    await waitFor(() =>
      expect(screen.getByTestId("mcp-personal-source-state").textContent).toBe("未配置"),
    );
    expect(screen.queryByTestId("tmdb-personal-credential")).toBeNull();
    expect(screen.queryByLabelText("TMDB Token")).toBeNull();
    expect(screen.getByTestId("mcp-agent-toggle-otakuneko-tmdb")).toBeTruthy();
    expect(screen.getByTestId("mcp-tmdb-personal-credential-note").textContent).toContain(
      "按账号加密隔离",
    );
    const gotoLink = screen.getByTestId("mcp-goto-data-source-config");
    expect(gotoLink.textContent).toContain("前往数据源处管理");
    expect(gotoLink.getAttribute("href")).toBe(
      `/console/settings/data-sources/tmdb.personal?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-tmdb?section=tools#mcp-source-dependencies",
      )}`,
    );
    expect(screen.queryByTestId("mcp-source-manage-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-token-hint")).toBeNull();
    expect(screen.queryByText(/数据源 → TMDB/)).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/tmdb/credential");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("same-origin");
  });

  it("restores the active MCP section tab when returning with a valid section query parameter", async () => {
    window.history.replaceState(
      null,
      "",
      "/console/integrations/mcp/server/otakuneko-tmdb?section=settings#mcp-source-dependencies",
    );
    try {
      seedLocalManagement();
      mocks.directory.mockResolvedValue(
        directory(
          tmdbServer(
            {},
            {
              sections: [
                { id: "tools", title: "工具", type: "mcp_tools" },
                { id: "settings", title: "设置", type: "connection_settings" },
              ],
            },
          ),
          { tmdb_mcp_configured: true },
        ),
      );

      renderPage("otakuneko-tmdb");

      const settingsTab = await screen.findByTestId("media-tab-settings");
      await waitFor(() =>
        expect(settingsTab.getAttribute("aria-selected")).toBe("true"),
      );
      expect(screen.getByTestId("mcp-goto-data-source-config").getAttribute("href")).toBe(
        `/console/settings/data-sources/tmdb.api?from=${encodeURIComponent(
          "/console/integrations/mcp/server/otakuneko-tmdb?section=settings#mcp-source-dependencies",
        )}`,
      );
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});
