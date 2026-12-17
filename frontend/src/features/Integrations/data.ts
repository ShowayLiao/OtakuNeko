/**
 * 「插件与 MCP」的稳定中文文案。
 *
 * 内置 MCP 的服务、工具、数据源与详情页结构全部来自后端运行时目录，
 * 前端不再保存 Media MCP 的 fixture。用户添加的 MCP 服务由注册 API 返回，
 * 这里只负责展示文案与错误码到中文的映射。
 */

import { ApiError } from "@/services/v2/http";
import type {
  McpAuthStatus,
  McpAuthType,
  McpRegisteredServerStatus,
  McpServerOrigin,
  McpServerStatus,
  McpServerTransport,
} from "@/services/v2/mcp";
import type { MCPAuthType, MCPTransport } from "./types";

/** 本地存储 key：只用于读取旧版本草稿并在用户确认后清理。 */
export const INTEGRATIONS_STORAGE_KEY = "otakuneko.mcp-integrations.v1";

export const INTEGRATIONS_ADD_PATH = "/console/integrations/add";

export const MEDIA_MCP_PATH = "/console/integrations/mcp/media";

/** 旧草稿的传输方式文案（历史值 streamable-http）。 */
export const MCP_TRANSPORT_LABELS: Record<MCPTransport, string> = {
  "streamable-http": "Streamable HTTP",
};

/** 认证方式文案，覆盖旧草稿与注册 API 的 auth_type 取值。 */
export const MCP_AUTH_LABELS: Record<McpAuthType, string> = {
  none: "无需认证",
  bearer: "Bearer Token",
  headers: "自定义 Header",
  oauth: "OAuth 2.0",
};

/**
 * 添加页可选的认证方式。
 *
 * OAuth 服务无法在添加前完成访问探测：先保存注册（待授权），再在详情页
 * 发起浏览器授权，授权成功后由后端重新发现工具。
 */
export const MCP_PROBE_AUTH_TYPE_OPTIONS: { value: MCPAuthType; label: string }[] = [
  { value: "none", label: MCP_AUTH_LABELS.none },
  { value: "bearer", label: MCP_AUTH_LABELS.bearer },
  { value: "headers", label: MCP_AUTH_LABELS.headers },
  { value: "oauth", label: MCP_AUTH_LABELS.oauth },
];

/** OAuth 授权回调 `error_code` → 面向用户的中文说明，未知码使用通用提示。 */
export const MCP_OAUTH_ERROR_MESSAGES: Record<string, string> = {
  oauth_configuration_invalid: "OAuth 配置无效，请联系管理员检查服务配置。",
  oauth_not_supported: "该 MCP 服务未提供 OAuth 授权能力。",
  oauth_metadata_unavailable: "无法读取 OAuth 授权服务信息，请稍后重试。",
  oauth_registration_failed: "OAuth 客户端注册失败，请稍后重试。",
  oauth_state_invalid: "授权请求已失效，请重新发起授权。",
  oauth_transaction_expired: "授权请求已过期，请重新发起授权。",
  oauth_authorization_denied: "授权已被取消。",
  oauth_token_exchange_failed: "授权令牌交换失败，请重新授权。",
  oauth_reauth_required: "授权已失效，请重新授权。",
  oauth_refresh_failed: "授权刷新失败，请重新授权。",
};

/** 把 OAuth 回调失败码转换成中文提示，不展示原始错误或凭据。 */
export function mcpAuthorizationErrorMessage(errorCode: string | null): string {
  if (errorCode === null) return "授权失败，请重试。";
  return MCP_OAUTH_ERROR_MESSAGES[errorCode] ?? "授权失败，请重试。";
}

export const EXTERNAL_DRAFT_STATUS_LABEL = "未连接 · 本地草稿";

/** 后端运行时目录里的内置服务连接状态文案。 */
export const MCP_SERVER_STATUS_LABELS: Record<McpServerStatus, string> = {
  connected: "已连接",
  connecting: "连接中",
  disconnected: "未连接",
  error: "连接异常",
};

/** 内置目录服务的来源文案。 */
export const MCP_SERVER_ORIGIN_LABELS: Record<McpServerOrigin, string> = {
  builtin: "内置服务",
  third_party: "第三方服务",
};

/** 用户注册服务的连接状态文案（契约 §14.3）。 */
export const MCP_REGISTERED_STATUS_LABELS: Record<McpRegisteredServerStatus, string> = {
  pending_verification: "正在连接",
  connecting: "正在连接",
  available: "可用",
  degraded: "连接异常",
  reauth_required: "需要重新授权",
  disabled: "已停用",
  error: "连接异常",
};

/** 用户注册服务的认证状态文案。 */
export const MCP_AUTH_STATUS_LABELS: Record<McpAuthStatus, string> = {
  not_configured: "未配置认证",
  configured: "已配置认证",
  authorized: "已授权",
  reauth_required: "需要重新授权",
};

export const MCP_SERVER_TRANSPORT_LABELS: Record<McpServerTransport, string> = {
  streamable_http: "Streamable HTTP",
};

export const MCP_REGISTERED_ORIGIN_LABEL = "用户添加";

export const REGISTERED_SERVERS_EMPTY_HINT = "还没有添加 MCP 服务。";

export const DYNAMIC_REGISTRATION_UNAVAILABLE_HINT =
  "动态注册不可用：后端未启用 MCP 运行时，暂时无法添加或管理服务。";

/** 后端错误码 → 面向用户的中文说明；不包含响应原文。 */
export const MCP_ERROR_MESSAGES: Record<string, string> = {
  invalid_arguments: "请求内容不合法，请检查表单。",
  invalid_request: "请求参数不合法，请检查后重试。",
  invalid_endpoint: "服务器地址不合法。",
  endpoint_not_allowed: "该服务器地址不被出站策略允许。",
  invalid_headers: "自定义 Header 不合法。",
  invalid_credential: "凭据不合法或缺失。",
  authentication_required: "该服务需要 OAuth 授权，请在详情页完成授权。",
  network_error: "无法连接 MCP 服务，请检查地址与网络。",
  timeout: "连接 MCP 服务超时，请稍后重试。",
  protocol_error: "MCP 服务返回了无法识别的协议响应。",
  schema_invalid: "MCP 服务的工具定义不合法。",
  too_many_tools: "MCP 服务暴露的工具数量超出上限。",
  response_too_large: "MCP 服务响应超出大小限制。",
  not_found: "未找到该 MCP 服务。",
  stale_config_revision: "配置已被修改，请刷新后重试。",
  credential_unavailable: "服务凭据不可用，请重新填写。",
  internal_error: "服务端处理失败，请稍后重试。",
  permission_denied: "没有权限执行该操作。",
  csrf_rejected: "请求来源不被信任，请从控制台页面重试。",
  secure_transport_required: "当前连接不是安全传输。",
  local_setup_loopback_only: "本地设置仅允许从回环地址访问。",
  http_error: "请求失败，请稍后重试。",
};

/** 把注册 API 错误转换成简洁中文提示，绝不透出响应原文或凭据。 */
export function mcpErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return MCP_ERROR_MESSAGES[error.code] ?? "请求失败，请稍后重试。";
  }
  return "网络请求失败，请稍后重试。";
}
