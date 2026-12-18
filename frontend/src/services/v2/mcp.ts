/**
 * MCP catalog and user-registered server management exposed by the local backend.
 *
 * The backend discovers built-in MCP servers at runtime and also stores servers
 * the user registers through the console. Tool *grants* stay server-side: the
 * backend's trusted Agent identity decides which capabilities reach a Run, so
 * this service never sends capability or scope overrides.
 *
 * Credentials are accepted on the way in (probe / create / patch) but the
 * backend never echoes them back. This module therefore keeps them only in the
 * caller's request body and component memory.
 */

import { request } from "./http";

export type McpServerOrigin = "builtin" | "third_party";

export type McpServerStatus =
  | "connected"
  | "connecting"
  | "disconnected"
  | "error";

/** A tool discovered from a connected MCP server's self-description. */
export interface McpToolView {
  name: string;
  title: string | null;
  description: string | null;
  read_only: boolean;
}

export type McpPageSectionType =
  | "resource_list"
  | "mcp_tools"
  | "connection_settings";

/** One manifest-driven section of a server detail page. */
export interface McpPageSectionView {
  id: string;
  title: string;
  type: McpPageSectionType;
  resource_uri?: string | null;
}

/** One MCP server snapshot in the runtime directory. */
export interface McpCatalogServerView {
  server_id: string;
  origin: McpServerOrigin;
  status: McpServerStatus;
  name: string | null;
  description: string | null;
  version: string | null;
  icon: string | null;
  /** null = 未知（未连接/发现失败/正在连接）。 */
  tools: McpToolView[] | null;
  /** null = 未知；0 = 真实空工具列表。 */
  tool_count: number | null;
  sections: McpPageSectionView[] | null;
  manifest_invalid: boolean;
  error_code: string | null;
  last_success_at: string | null;
  /** null means the server is not a first-party Agent capability or state is unknown. */
  agent_enabled?: boolean | null;
  source_dependencies?: McpSourceDependenciesView | null;
}

export interface McpSourceDependencyView {
  source_id: string;
  name: string;
  registered: boolean;
  enabled: boolean;
  available: boolean;
  status: string;
  reason: string | null;
  capabilities: string[];
  detail_path: string | null;
  version: string | null;
  freshness_seconds: number | null;
  /** 第三方来源署名（TMDB 等）；后端未返回时前端使用内置文案。 */
  attribution_text?: string | null;
}

export interface McpToolSourceSupportView {
  tool_name: string;
  source_ids: string[];
  available_source_ids: string[];
  availability: "available" | "partial" | "unavailable";
}

export interface McpSourceDependenciesView {
  provider_id: string;
  provider_name: string;
  sources: McpSourceDependencyView[];
  tools: McpToolSourceSupportView[];
}

export interface McpDirectoryCoreView {
  available: boolean;
  business_mcp_configured: boolean;
  server_id: string | null;
  /** 部署是否具备可用的 TMDB Agent MCP（Agent 许可 + 端点就绪）；缺失按未知处理。 */
  tmdb_mcp_configured?: boolean;
  /** 部署配置的 TMDB 服务 id；未配置时后端可省略。 */
  tmdb_server_id?: string | null;
}

/**
 * 首方（内置）MCP 服务：拥有 per-owner Agent 开关与来源依赖。
 * 与后端 `_FIRST_PARTY_MCP_IDS` 对应；未列出的内置服务只读展示。
 */
export const FIRST_PARTY_MCP_SERVER_IDS = [
  "otakuneko-media",
  "otakuneko-bangumi",
  "otakuneko-tmdb",
] as const;

export function isFirstPartyMcpServerId(serverId: string): boolean {
  return (FIRST_PARTY_MCP_SERVER_IDS as readonly string[]).includes(serverId);
}

export interface McpProviderSourceView {
  source_id: string;
  label: string;
  kind: "online_api" | "offline_archive";
  capabilities: string[];
  priority: number;
  default_ttl_seconds: number;
}

export interface McpProviderView {
  provider: string;
  version: string;
  enabled: boolean;
  capabilities: string[];
  sources: McpProviderSourceView[];
}

export interface McpDirectoryView {
  core: McpDirectoryCoreView;
  servers: McpCatalogServerView[];
  providers: McpProviderView[];
}

/* ------------------------------------------------------------ registered servers */

/** A user-registered server's connection state (contract §14.2). */
export type McpRegisteredServerStatus =
  | "pending_verification"
  | "connecting"
  | "available"
  | "degraded"
  | "reauth_required"
  | "disabled"
  | "error";

export type McpAuthType = "none" | "bearer" | "headers" | "oauth";

export type McpAuthStatus =
  | "not_configured"
  | "configured"
  | "authorized"
  | "reauth_required";

export type McpServerTransport = "streamable_http";

/** Public tool metadata of a registered server; never contains credentials. */
export interface McpRegisteredToolView {
  tool_name: string;
  capability_id: string;
  capability_version: string;
  title: string | null;
  description: string;
  input_schema: Record<string, unknown>;
  read_only_hint: boolean | null;
}

/** A user-registered server plus its currently discovered tools. */
export interface McpRegisteredServerView {
  server_id: string;
  display_name: string;
  origin: "user_registered";
  endpoint: string;
  transport: string;
  auth_type: McpAuthType;
  auth_status: McpAuthStatus;
  auth_configured: boolean;
  enabled: boolean;
  status: McpRegisteredServerStatus;
  tool_count: number;
  tools: McpRegisteredToolView[];
  last_error_code: string | null;
  last_checked_at: string | null;
  last_success_at: string | null;
  config_revision: number;
  discovery_revision: number;
  created_at: string;
  updated_at: string;
}

/** `GET /mcp/servers` response: built-in catalog + registered servers. */
export interface McpServersView extends McpDirectoryView {
  registered_servers: McpRegisteredServerView[];
  dynamic_registration: { available: boolean };
}

/* ------------------------------------------------------------------- candidates */

/** Wire credential accepted by probe/create/patch; never persisted client-side. */
export type McpServerCredential =
  | { kind: "bearer"; token: string }
  | { kind: "headers"; headers: Record<string, string> };

/** Body of `POST /mcp/servers[/probe]`; unknown fields are rejected upstream. */
export interface McpServerCandidate {
  display_name?: string;
  endpoint: string;
  transport: McpServerTransport;
  auth_type: McpAuthType;
  credential?: McpServerCredential;
  headers?: Record<string, string>;
  timeout_seconds?: number;
}

/** Body of `PATCH /mcp/servers/{id}`; an absent credential keeps the stored one. */
export interface McpServerPatch {
  display_name?: string;
  endpoint?: string;
  auth_type?: McpAuthType;
  credential?: McpServerCredential | null;
  headers?: Record<string, string>;
  timeout_seconds?: number;
  enabled?: boolean;
  expected_config_revision?: number;
}

/** Result of `POST /mcp/servers/probe`; nothing is stored by the backend. */
export interface McpProbeServerView {
  display_name: string;
  origin: "user_registered";
  endpoint: string;
  transport: string;
  auth_type: McpAuthType;
  auth_status: "configured";
  auth_configured: boolean;
  enabled: boolean;
  status: "available";
  server_name: string | null;
  server_version: string | null;
  protocol_version: string | null;
}

export interface McpProbeResultView {
  server: McpProbeServerView;
  tools: McpRegisteredToolView[];
  tool_count: number;
}

/** `GET /mcp/servers/{id}/tools` response. */
export interface McpServerToolsView {
  server_id: string;
  tool_count: number;
  tools: McpRegisteredToolView[];
}

/** `POST /mcp/servers/{id}/authorize` response: start of an OAuth flow. */
export interface McpAuthorizationStartView {
  server_id: string;
  authorization_url: string;
  state: string;
  expires_at: string;
}

/** One item of a `resource_list` page section returned by a server. */
export interface McpResourceItemView {
  id: string;
  title: string;
  description?: string;
  status?: string;
  href?: string;
  details: { label: string; value: string }[];
}

export interface McpResourceListView {
  schema_version: number;
  items: McpResourceItemView[];
}

export interface McpResourceView {
  server_id: string;
  uri: string;
  resource: McpResourceListView;
}

let pendingDirectory: Promise<McpServersView> | null = null;

export const mcpService = {
  /**
   * Reads the runtime directory and the caller's registered servers.
   *
   * Concurrent callers share one in-flight request. React StrictMode runs
   * mount effects twice in development, and two overlapping directory reads
   * would make the later one observe the backend's transient `connecting`
   * snapshot (its discovery lock is held) instead of the known-good catalog.
   * Sharing the request also avoids a duplicate discovery round-trip.
   */
  directory(): Promise<McpServersView> {
    if (pendingDirectory === null) {
      pendingDirectory = request<McpServersView>("/mcp/servers").finally(() => {
        pendingDirectory = null;
      });
    }
    return pendingDirectory;
  },
  /** Side-effect-free discovery used before registering a new server. */
  probe(candidate: McpServerCandidate): Promise<McpProbeResultView> {
    return request<McpProbeResultView>("/mcp/servers/probe", {
      method: "POST",
      body: candidate,
    });
  },
  createServer(candidate: McpServerCandidate): Promise<McpRegisteredServerView> {
    return request<McpRegisteredServerView>("/mcp/servers", {
      method: "POST",
      body: candidate,
    });
  },
  getServer(serverId: string): Promise<McpRegisteredServerView> {
    return request<McpRegisteredServerView>(
      `/mcp/servers/${encodeURIComponent(serverId)}`,
    );
  },
  updateServer(
    serverId: string,
    patch: McpServerPatch,
  ): Promise<McpRegisteredServerView> {
    return request<McpRegisteredServerView>(
      `/mcp/servers/${encodeURIComponent(serverId)}`,
      { method: "PATCH", body: patch },
    );
  },
  deleteServer(serverId: string): Promise<void> {
    return request<void>(`/mcp/servers/${encodeURIComponent(serverId)}`, {
      method: "DELETE",
    });
  },
  /** Re-runs discovery against the stored configuration. */
  refreshServer(serverId: string): Promise<McpRegisteredServerView> {
    return request<McpRegisteredServerView>(
      `/mcp/servers/${encodeURIComponent(serverId)}/refresh`,
      { method: "POST" },
    );
  },

  setAgentEnabled(
    serverId: string,
    enabled: boolean,
  ): Promise<{ server_id: string; agent_enabled: boolean }> {
    return request<{ server_id: string; agent_enabled: boolean }>(
      `/mcp/servers/${encodeURIComponent(serverId)}/agent`,
      { method: "PATCH", body: { enabled } },
    );
  },
  /** Starts the OAuth authorization-code flow for a registered server. */
  authorizeServer(serverId: string): Promise<McpAuthorizationStartView> {
    return request<McpAuthorizationStartView>(
      `/mcp/servers/${encodeURIComponent(serverId)}/authorize`,
      { method: "POST" },
    );
  },
  /** Drops the stored OAuth token; the server then requires reauthorization. */
  revokeServer(serverId: string): Promise<McpRegisteredServerView> {
    return request<McpRegisteredServerView>(
      `/mcp/servers/${encodeURIComponent(serverId)}/revoke`,
      { method: "POST" },
    );
  },
  probeServer(serverId: string): Promise<McpRegisteredServerView> {
    return request<McpRegisteredServerView>(
      `/mcp/servers/${encodeURIComponent(serverId)}/probe`,
      { method: "POST" },
    );
  },
  serverTools(serverId: string): Promise<McpServerToolsView> {
    return request<McpServerToolsView>(
      `/mcp/servers/${encodeURIComponent(serverId)}/tools`,
    );
  },
  readResource(serverId: string, uri: string): Promise<McpResourceView> {
    return request<McpResourceView>(
      `/mcp/servers/${encodeURIComponent(serverId)}/resources?uri=${encodeURIComponent(uri)}`,
    );
  },
};
