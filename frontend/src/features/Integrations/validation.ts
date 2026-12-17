/**
 * 「插件与 MCP」表单校验。
 *
 * 只做前端可确定的基础校验：服务名称非空、服务器地址为 http(s) URL。
 * 真实 MCP 连通性、认证与权限校验全部由后端接入后负责。
 */

export interface DraftFormErrors {
  name: string | null;
  url: string | null;
}

export interface DraftFormValues {
  name: string;
  url: string;
}

export const EMPTY_DRAFT_FORM_ERRORS: DraftFormErrors = {
  name: null,
  url: null,
};

export function validateMcpServerName(value: string): string | null {
  return value.trim().length > 0 ? null : "请输入服务名称。";
}

export function validateMcpServerUrl(value: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return "请输入服务器地址。";

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return "请输入有效的服务器地址，例如 https://example.com/mcp。";
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "服务器地址必须以 http:// 或 https:// 开头。";
  }

  return null;
}

export function validateDraftForm(values: DraftFormValues): DraftFormErrors {
  return {
    name: validateMcpServerName(values.name),
    url: validateMcpServerUrl(values.url),
  };
}

export function hasDraftFormErrors(errors: DraftFormErrors): boolean {
  return errors.name !== null || errors.url !== null;
}
