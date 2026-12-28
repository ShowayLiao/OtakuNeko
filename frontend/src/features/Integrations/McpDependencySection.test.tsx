import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { McpCatalogServerView } from "@/services/v2/mcp";
import type { DeploymentCapabilities, FeatureAccess } from "@/services/v2/features";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

import { FirstPartySourceDependencies } from "./McpDependencySection";
import { TMDB_FALLBACK_ATTRIBUTION } from "./mcpDetailText";

type Mode = "cloud" | "local" | null;

function snapshot(options: {
  mode: Mode;
  personalTmdb?: boolean;
  personalBangumi?: boolean;
  dataSources?: FeatureAccess | null;
  stale?: boolean;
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
          bangumi_sync: { available: false },
          personal_background_learning: { available: false },
          mcp_dynamic_registration: { available: false },
          web_retrieval: { available: false, billing_mode: "user_self_billed" },
          conversation_retention_days: 14,
        };
  const entries =
    options.dataSources === null || options.dataSources === undefined
      ? []
      : [{ id: "data_sources", version: 1, access: options.dataSources }];
  return {
    entries,
    byId: new Map(entries.map((entry) => [entry.id, entry])),
    capabilities,
    backendKey: "http://localhost:3000",
    instanceId: null,
    identityEpoch: 1,
    stale: options.stale ?? false,
  };
}

function features(options: Parameters<typeof snapshot>[0], status: "ready" | "loading" | "error" = "ready") {
  useFeatureStore.setState({ status, snapshot: status === "ready" ? snapshot(options) : null, error: null });
}

const tmdb = {
  server_id: "otakuneko-tmdb",
  tools: [],
  source_dependencies: {
    provider_id: "tmdb",
    provider_name: "TMDB",
    sources: [
      {
        source_id: "tmdb.api",
        name: "TMDB",
        registered: true,
        enabled: true,
        available: false,
        status: "needs_configuration",
        reason: "source_needs_configuration",
        detail_path: "/console/settings/data-sources/tmdb.api",
        attribution_text: "This product uses the TMDB API but is not endorsed or certified by TMDB.",
      },
    ],
    tools: [],
  },
} as unknown as McpCatalogServerView;

const bangumi = {
  server_id: "otakuneko-bangumi",
  tools: [],
  source_dependencies: {
    provider_id: "bangumi",
    provider_name: "Bangumi",
    sources: ["bangumi.public", "bangumi.archive"].map((sourceId) => ({
      source_id: sourceId,
      name: sourceId === "bangumi.public" ? "公开 API" : "Archive",
      registered: true,
      enabled: true,
      available: true,
      status: "available",
      reason: null,
      detail_path: `/console/settings/data-sources/${sourceId}`,
    })),
    tools: [],
  },
} as unknown as McpCatalogServerView;

beforeEach(() => {
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
});

describe("FirstPartySourceDependencies permission combinations", () => {
  it("shows read-only TMDB status and link to personal data source page in Cloud without admin links", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ configured: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    features({ mode: "cloud", personalTmdb: true, dataSources: "forbidden" });
    render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured activeSectionId="tools" />);

    expect(await screen.findByText("已配置")).toBeTruthy();
    expect(screen.getByTestId("mcp-tmdb-personal-credential-note").textContent).toContain("按账号加密隔离");
    expect(screen.getByTestId("mcp-tmdb-attribution").textContent).toBe(TMDB_FALLBACK_ATTRIBUTION);
    expect(screen.getByTestId("mcp-tmdb-attribution").textContent).toContain("not endorsed or certified by TMDB");
    const gotoLink = screen.getByTestId("mcp-goto-data-source-config");
    expect(gotoLink.textContent).toContain("前往数据源处管理");
    expect(gotoLink.getAttribute("href")).toBe(
      `/console/settings/data-sources/tmdb.personal?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-tmdb?section=tools#mcp-source-dependencies",
      )}`,
    );
    expect(screen.queryByTestId("mcp-source-dependency-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-token-hint")).toBeNull();
    expect(screen.queryByTestId("mcp-personal-credential-unavailable")).toBeNull();
    expect(screen.queryByLabelText("TMDB Token")).toBeNull();
  });

  it.each([
    ["disabled", false],
    ["field absent", undefined],
  ])("hides TMDB configuration and explains unavailability when Cloud personal capability is %s", (_name, personalTmdb) => {
    features({ mode: "cloud", personalTmdb, dataSources: "forbidden" });
    render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured />);
    expect(screen.getByTestId("mcp-personal-credential-unavailable").textContent).toContain("未开放个人 TMDB 凭据配置");
    expect(screen.getByTestId("mcp-tmdb-attribution").textContent).toBe(TMDB_FALLBACK_ATTRIBUTION);
    expect(screen.queryByTestId("mcp-source-dependency-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-token-hint")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-personal-credential-note")).toBeNull();
    expect(screen.getByRole("region", { name: "数据源依赖" }).textContent).toContain("不可用");
  });

  it("never falls back to Cloud data-source management links even if data_sources is reported available", () => {
    features({ mode: "cloud", personalTmdb: false, dataSources: "available" });
    render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured />);
    expect(screen.getByTestId("mcp-personal-credential-unavailable")).toBeTruthy();
    expect(screen.queryByTestId("mcp-source-manage-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-token-hint")).toBeNull();
  });

  it("does not show management links before the capability snapshot loads", () => {
    features({ mode: null, dataSources: null }, "loading");
    render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured />);
    expect(screen.queryByTestId("mcp-source-manage-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-token-hint")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-personal-credential-note")).toBeNull();
    expect(screen.queryByTestId("mcp-personal-credential-unavailable")).toBeNull();
    expect(screen.getByRole("region", { name: "数据源依赖" }).textContent).toContain("正在确认数据源管理权限");
  });

  it("does not treat a stale snapshot as permission to manage data sources", () => {
    features({ mode: "local", personalTmdb: false, dataSources: "available", stale: true });
    render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured={false} />);
    expect(screen.queryByTestId("mcp-source-manage-tmdb.api")).toBeNull();
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
    expect(screen.queryByTestId("mcp-tmdb-token-hint")).toBeNull();
    expect(screen.getByRole("region", { name: "数据源依赖" }).textContent).toContain("正在确认数据源管理权限");
  });

  it("keeps the existing local owner TMDB and Bangumi data-source management paths", () => {
    features({ mode: "local", personalTmdb: false, personalBangumi: false, dataSources: "available" });
    const view = render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured={false} />);
    expect(screen.getByTestId("mcp-source-manage-tmdb.api").getAttribute("href")).toBe("/console/settings/data-sources/tmdb.api");
    expect(screen.getByTestId("mcp-tmdb-token-hint").textContent).toContain("数据源 → TMDB");
    expect(screen.getByTestId("mcp-tmdb-deployment")).toBeTruthy();
    expect(screen.queryByTestId("mcp-personal-credential-unavailable")).toBeNull();
    view.unmount();

    render(<FirstPartySourceDependencies server={bangumi} />);
    expect(screen.getByTestId("mcp-source-manage-bangumi.public").getAttribute("href")).toBe("/console/settings/data-sources/bangumi.public");
    expect(screen.getByTestId("mcp-source-manage-bangumi.archive").getAttribute("href")).toBe("/console/settings/data-sources/bangumi.archive");
    expect(screen.queryByTestId("mcp-personal-credential-unavailable")).toBeNull();
  });

  it("shows read-only personal Bangumi status and link to data source page in Cloud without admin/public sources", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          provider: "bangumi",
          source_id: "bangumi.account",
          source_enabled: true,
          oauth_available: false,
          oauth_hint: null,
          auth: {
            required: true,
            status: "disconnected",
            methods: ["oauth", "access_token"],
            oauth_available: false,
            oauth_hint: null,
            binding_id: null,
            identity: null,
            method: null,
            credential_status: "missing",
            credential_expires_at: null,
            last_checked_at: null,
            capabilities: [],
          },
          last_test: { state: "untested", ok: null, error_code: null, message: null, checked_at: null },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    features({ mode: "cloud", personalBangumi: true, dataSources: "forbidden" });
    render(<FirstPartySourceDependencies server={bangumi} activeSectionId="settings" />);

    expect(screen.getByRole("region", { name: "数据源依赖" }).textContent).toContain("个人账户在「数据源」页面管理");
    await waitFor(() => expect(screen.getByTestId("mcp-personal-source-state").textContent).toBe("未配置"));
    const gotoLink = screen.getByTestId("mcp-goto-data-source-config");
    expect(gotoLink.textContent).toContain("前往数据源处管理");
    expect(gotoLink.getAttribute("href")).toBe(
      `/console/settings/data-sources/bangumi.account?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-bangumi?section=settings#mcp-source-dependencies",
      )}`,
    );
    expect(screen.queryByTestId("mcp-source-dependency-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-dependency-bangumi.archive")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.archive")).toBeNull();
    expect(screen.queryByTestId("mcp-personal-credential-unavailable")).toBeNull();
    expect(screen.queryByLabelText("Bangumi Access Token")).toBeNull();
  });

  it.each([
    ["disabled", false],
    ["field absent", undefined],
  ])("hides Bangumi account management and explains unavailability when Cloud personal capability is %s", (_name, personalBangumi) => {
    features({ mode: "cloud", personalBangumi, dataSources: "forbidden" });
    render(<FirstPartySourceDependencies server={bangumi} />);
    expect(screen.getByTestId("mcp-personal-credential-unavailable").textContent).toContain("未开放个人 Bangumi 账户绑定");
    expect(screen.queryByTestId("mcp-source-dependency-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.archive")).toBeNull();
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
  });

  it("does not show Bangumi management links while loading or without data_sources permission locally", () => {
    features({ mode: null, dataSources: null }, "loading");
    const pending = render(<FirstPartySourceDependencies server={bangumi} />);
    expect(screen.queryByTestId("mcp-source-manage-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.archive")).toBeNull();
    pending.unmount();

    features({ mode: "local", personalBangumi: false, dataSources: "forbidden" });
    render(<FirstPartySourceDependencies server={bangumi} />);
    expect(screen.getByTestId("mcp-source-dependency-bangumi.public")).toBeTruthy();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.public")).toBeNull();
    expect(screen.queryByTestId("mcp-source-manage-bangumi.archive")).toBeNull();
    expect(screen.getByRole("region", { name: "数据源依赖" }).textContent).toContain("当前账号无权管理数据源");
  });

  it("provides unified goto data source link with safe return location in local and enabled cloud personal modes", async () => {
    features({ mode: "local", personalTmdb: false, personalBangumi: false, dataSources: "available" });
    const bangumiView = render(
      <FirstPartySourceDependencies server={bangumi} activeSectionId="settings" />,
    );
    const bangumiGoto = screen.getByTestId("mcp-goto-data-source-config");
    expect(bangumiGoto.textContent).toContain("前往数据源配置");
    expect(bangumiGoto.getAttribute("href")).toBe(
      `/console/settings/data-sources/bangumi.account?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-bangumi?section=settings#mcp-source-dependencies",
      )}`,
    );
    const boundary = screen.getByTestId("mcp-source-permission-boundary");
    expect(boundary.textContent).toContain("配置数据源不会自动授权 AI 调用对应 MCP 工具");
    expect(boundary.textContent).toContain("关闭插件或停用 Agent 启用会保留已保存的数据源配置");
    expect(boundary.textContent).toContain("个人权限与公共资源权限分离");
    bangumiView.unmount();

    const tmdbView = render(
      <FirstPartySourceDependencies server={tmdb} tmdbConfigured activeSectionId="tools" />,
    );
    const tmdbGoto = screen.getByTestId("mcp-goto-data-source-config");
    expect(tmdbGoto.getAttribute("href")).toBe(
      `/console/settings/data-sources/tmdb.api?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-tmdb?section=tools#mcp-source-dependencies",
      )}`,
    );
    tmdbView.unmount();

    // Cloud personal enabled links to personal source detail page only.
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ configured: false }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    features({ mode: "cloud", personalTmdb: true, dataSources: "forbidden" });
    const cloudView = render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured />);
    expect(screen.getByTestId("mcp-goto-data-source-config").getAttribute("href")).toBe(
      `/console/settings/data-sources/tmdb.personal?from=${encodeURIComponent(
        "/console/integrations/mcp/server/otakuneko-tmdb#mcp-source-dependencies",
      )}`,
    );
    expect(screen.getByTestId("mcp-source-permission-boundary").textContent).toContain(
      "云端多账号模式下",
    );
    await waitFor(() => expect(screen.getByTestId("mcp-personal-source-state").textContent).toBe("未配置"));
    cloudView.unmount();

    // Cloud personal disabled and stale snapshots never expose data-source links.
    features({ mode: "cloud", personalTmdb: false, dataSources: "forbidden" });
    const cloudDisabledView = render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured />);
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
    cloudDisabledView.unmount();

    features({ mode: "local", personalTmdb: false, dataSources: "available", stale: true });
    render(<FirstPartySourceDependencies server={tmdb} tmdbConfigured />);
    expect(screen.queryByTestId("mcp-goto-data-source-config")).toBeNull();
  });
});
