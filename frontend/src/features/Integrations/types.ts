/**
 * 「插件与 MCP」模块仅用于读取旧版本本地草稿的类型。
 *
 * 新流程（§14）不再把第三方 MCP 配置写入 localStorage：添加/编辑直接调用
 * 后端注册 API，凭据只存在于组件内存与请求体。这里保留旧草稿结构，仅用于
 * 一次性提示、查看与清理历史数据。
 */

export type MCPTransport = "streamable-http";

export type MCPAuthType = "none" | "bearer" | "headers" | "oauth";

/** 工具启停的前端期望状态，仅保存在本地草稿中。 */
export interface MCPToolPreference {
  toolName: string;
  enabled: boolean;
}

/** 旧版本第三方 MCP 的非敏感配置草稿；不得包含 Token 或 Client Secret。 */
export interface ExternalMCPServerDraft {
  id: string;
  name: string;
  url: string;
  transport: MCPTransport;
  authType: MCPAuthType;
  createdAt: string;
  updatedAt: string;
}

export interface MCPIntegrationsState {
  schemaVersion: 1;
  drafts: ExternalMCPServerDraft[];
  toolPreferences: MCPToolPreference[];
}
