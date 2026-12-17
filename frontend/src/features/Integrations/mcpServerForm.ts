/**
 * 添加/编辑 MCP 服务的表单状态、校验与请求体构造。
 *
 * 凭据只存在于组件状态和请求体：这里不读写 localStorage，也不把凭据写进
 * 任何日志。添加页与详情页共用同一套表单，保证 probe/create/patch 的字段
 * 形状一致。
 */

import type {
  McpAuthType,
  McpRegisteredServerView,
  McpServerCandidate,
  McpServerPatch,
} from "@/services/v2/mcp";
import { validateMcpServerUrl } from "./validation";

export interface McpHeaderRow {
  name: string;
  value: string;
}

export interface McpServerFormState {
  displayName: string;
  endpoint: string;
  authType: McpAuthType;
  bearerToken: string;
  headers: McpHeaderRow[];
  /** null = 使用后端默认超时（10 秒）。 */
  timeoutSeconds: number | null;
}

export interface McpServerFormErrors {
  displayName: string | null;
  endpoint: string | null;
  bearerToken: string | null;
  headers: string | null;
  timeoutSeconds: string | null;
}

export interface McpServerFormOptions {
  /** 新建/更换凭据时必须填写；编辑时留空表示保留已存凭据。 */
  credentialRequired: boolean;
  /** 编辑时 PATCH 的 display_name 不能为空（后端要求 1..120）。 */
  displayNameRequired?: boolean;
}

export const EMPTY_MCP_SERVER_FORM: McpServerFormState = {
  displayName: "",
  endpoint: "",
  authType: "none",
  bearerToken: "",
  headers: [{ name: "", value: "" }],
  timeoutSeconds: null,
};

export const EMPTY_MCP_SERVER_FORM_ERRORS: McpServerFormErrors = {
  displayName: null,
  endpoint: null,
  bearerToken: null,
  headers: null,
  timeoutSeconds: null,
};

export function createMcpServerForm(
  state?: Partial<McpServerFormState>,
): McpServerFormState {
  return {
    ...EMPTY_MCP_SERVER_FORM,
    ...state,
    headers:
      state?.headers && state.headers.length > 0
        ? state.headers.map((row) => ({ ...row }))
        : EMPTY_MCP_SERVER_FORM.headers.map((row) => ({ ...row })),
  };
}

function hasPartialHeaderRow(rows: McpHeaderRow[]): boolean {
  return rows.some(
    (row) => (row.name.trim() !== "") !== (row.value.trim() !== ""),
  );
}

/** 过滤空行并生成请求头对象；同名 Header 后者覆盖前者。 */
export function headersToRecord(rows: McpHeaderRow[]): Record<string, string> {
  const headers: Record<string, string> = {};
  for (const row of rows) {
    const name = row.name.trim();
    const value = row.value.trim();
    if (!name || !value) continue;
    headers[name] = value;
  }
  return headers;
}

export function validateMcpServerForm(
  state: McpServerFormState,
  options: McpServerFormOptions,
): McpServerFormErrors {
  const displayName = state.displayName.trim();
  const timeoutSeconds = state.timeoutSeconds;
  const headerRows = state.headers.map((row) => ({
    name: row.name.trim(),
    value: row.value.trim(),
  }));
  const hasCompleteHeader = headerRows.some((row) => row.name && row.value);

  let headersError: string | null = null;
  if (authTypeUsesHeaders(state.authType)) {
    if (hasPartialHeaderRow(state.headers)) {
      headersError = "Header 名称与值都需要填写。";
    } else if (options.credentialRequired && !hasCompleteHeader) {
      headersError = "至少填写一组自定义 Header。";
    }
  }

  return {
    displayName:
      options.displayNameRequired && !displayName
        ? "请输入服务名称。"
        : displayName.length > 120
          ? "服务名称最多 120 个字符。"
          : null,
    endpoint: validateMcpServerUrl(state.endpoint),
    bearerToken:
      state.authType === "bearer" &&
      options.credentialRequired &&
      !state.bearerToken.trim()
        ? "请输入 Bearer Token。"
        : null,
    headers: headersError,
    timeoutSeconds:
      timeoutSeconds === null
        ? null
        : !Number.isFinite(timeoutSeconds) ||
            timeoutSeconds < 1 ||
            timeoutSeconds > 120
          ? "超时时间必须是 1 到 120 之间的秒数。"
          : null,
  };
}

export function hasMcpServerFormErrors(errors: McpServerFormErrors): boolean {
  return (
    errors.displayName !== null ||
    errors.endpoint !== null ||
    errors.bearerToken !== null ||
    errors.headers !== null ||
    errors.timeoutSeconds !== null
  );
}

function authTypeUsesHeaders(authType: McpAuthType): boolean {
  return authType === "headers";
}

/** 构造 `POST /mcp/servers[/probe]` 的请求体。 */
export function buildMcpServerCandidate(
  state: McpServerFormState,
): McpServerCandidate {
  const candidate: McpServerCandidate = {
    endpoint: state.endpoint.trim(),
    transport: "streamable_http",
    auth_type: state.authType,
  };

  const displayName = state.displayName.trim();
  if (displayName) candidate.display_name = displayName;

  if (state.authType === "bearer") {
    const token = state.bearerToken.trim();
    if (token) candidate.credential = { kind: "bearer", token };
  }

  if (authTypeUsesHeaders(state.authType)) {
    const headers = headersToRecord(state.headers);
    if (Object.keys(headers).length > 0) candidate.headers = headers;
  }

  if (state.timeoutSeconds !== null) {
    candidate.timeout_seconds = state.timeoutSeconds;
  }

  return candidate;
}

/**
 * 构造 `PATCH /mcp/servers/{id}` 的请求体。
 *
 * 凭据/Header 留空时不发送，后端会保留已存值；切换认证方式时由后端负责
 * 清理旧凭据。`expected_config_revision` 用于 409 乐观并发保护。
 */
export function buildMcpServerPatch(
  state: McpServerFormState,
  server: McpRegisteredServerView,
  enabled: boolean,
): McpServerPatch {
  const patch: McpServerPatch = {
    display_name: state.displayName.trim(),
    endpoint: state.endpoint.trim(),
    auth_type: state.authType,
    expected_config_revision: server.config_revision,
  };

  if (state.authType === "bearer") {
    const token = state.bearerToken.trim();
    if (token) patch.credential = { kind: "bearer", token };
  }

  if (authTypeUsesHeaders(state.authType)) {
    const headers = headersToRecord(state.headers);
    if (Object.keys(headers).length > 0) patch.headers = headers;
  }

  if (enabled !== server.enabled) patch.enabled = enabled;

  return patch;
}

/** 把已注册服务映射回编辑表单（凭据与 Header 原始值不可回读，留空表示保留）。 */
export function formFromRegisteredServer(
  server: McpRegisteredServerView,
): McpServerFormState {
  return createMcpServerForm({
    displayName: server.display_name,
    endpoint: server.endpoint,
    authType: server.auth_type,
    bearerToken: "",
    headers: [{ name: "", value: "" }],
    timeoutSeconds: null,
  });
}
