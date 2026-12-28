/**
 * 「数据源管理」的稳定中文文案与格式化函数。
 *
 * 状态、可用操作与资源口径全部来自后端 `ProviderView`（契约
 * docs/plans/2026-11-25-bangumi-public-account-source-split-contract.md §5/§8）。
 * 这里只做通用映射（availability / kind / action / job phase / 错误码），
 * 不针对某个 provider id 写业务分支。
 */

import { ApiError } from "@/services/v2/http";
import { SETTINGS_DATA_SOURCES_PATH } from "@/features/Settings/nav";
import type {
  ProviderAuthMethod,
  ProviderAuthStatus,
  ProviderAvailability,
  ProviderConnectionTest,
  ProviderCredentialStatus,
  ProviderResourceView,
  ProviderView,
} from "@/services/v2/providers";

/** 「数据与服务 → 数据源」路由；旧路由只做兼容跳转。 */
export const DATA_SOURCES_PATH = SETTINGS_DATA_SOURCES_PATH;

/** Bangumi 公开 API 数据源详情页；旧 `bangumi.api` 深链跳转到这里。 */
export const BANGUMI_PUBLIC_PATH = `${SETTINGS_DATA_SOURCES_PATH}/bangumi.public`;
/** Bangumi 账户 API 数据源详情页；旧「账户与同步」入口跳转到这里。 */
export const BANGUMI_ACCOUNT_PATH = `${SETTINGS_DATA_SOURCES_PATH}/bangumi.account`;
/** 云端多账号模式下的个人 TMDB 检索凭据详情页。 */
export const TMDB_PERSONAL_PATH = `${SETTINGS_DATA_SOURCES_PATH}/tmdb.personal`;
/** 个人 TMDB 凭据接口路径（仅读取/写入当前账号自己的凭据）。 */
export const TMDB_CREDENTIAL_PATH = "/tmdb/credential";

/** 账户认证状态文案（契约 §8.1/§8.3）；已连接时由调用方补 `@username`。 */
export const PROVIDER_AUTH_STATUS_LABELS: Record<ProviderAuthStatus, string> = {
  disconnected: "未连接账户",
  authorizing: "授权中",
  connected: "已连接",
  expired: "授权已过期",
  invalid: "授权无效",
};

/** 凭据状态文案。 */
export const CREDENTIAL_STATUS_LABELS: Record<ProviderCredentialStatus, string> = {
  valid: "有效",
  expired: "已过期",
  missing: "缺失",
};

/** 认证方式文案。 */
export const AUTH_METHOD_LABELS: Record<ProviderAuthMethod, string> = {
  oauth: "OAuth 2.0",
  access_token: "Access Token",
};

/** 账户能力状态文案；未实现的能力永远不会显示为可用。 */
export const ACCOUNT_CAPABILITY_STATE_LABELS: Record<string, string> = {
  available: "可用",
  pending_authorization: "待授权",
  requires_approval: "Agent 操作需审批",
  not_implemented: "尚未实现",
};

export function accountCapabilityStateLabel(state: string): string {
  return ACCOUNT_CAPABILITY_STATE_LABELS[state] ?? state;
}

/**
 * 列表页状态文本（契约 §8.1）：公开源按启用状态、账户源按认证状态、
 * Archive 沿用资源状态；不硬编码具体 provider id。
 */
export function providerStatusText(provider: ProviderView): string {
  const auth = provider.auth;
  if (auth) {
    let authorization: string;
    if (auth.status === "connected") {
      const username = auth.identity?.username;
      authorization = username ? `已授权 @${username}` : "已授权";
    } else {
      authorization = PROVIDER_AUTH_STATUS_LABELS[auth.status] ?? auth.status;
    }
    return `${provider.enabled ? "已启用" : "已停用"} · ${authorization}`;
  }
  if (provider.kind === "local_archive") {
    if (!provider.enabled) return "已停用";
    return resourceStatusLabel(provider.resource) ?? availabilityLabel(provider.availability);
  }
  if (!provider.enabled) return "已停用";
  if (provider.credential_configured === false) return "缺少凭据";
  return "已启用";
}

/** 与 {@link providerStatusText} 对应的语义色调。 */
export function providerStatusTone(provider: ProviderView): StatusTone {
  const auth = provider.auth;
  if (auth) {
    if (!provider.enabled && auth.status === "connected") return "default";
    switch (auth.status) {
      case "connected":
        return "success";
      case "expired":
        return "warning";
      case "invalid":
        return "error";
      default:
        return "default";
    }
  }
  if (provider.kind === "local_archive") {
    if (provider.resource?.last_error_code || provider.availability === "error") return "error";
    if (!provider.enabled) return "default";
    return provider.availability === "available" ? "success" : "default";
  }
  if (!provider.enabled) return "default";
  return provider.credential_configured === false ? "warning" : "success";
}

/** 连接测试状态文案（契约 §8.2）；失败时给出后端 message。 */
export function connectionTestText(
  test: ProviderConnectionTest | null | undefined,
): string {
  if (!test || test.state === "untested") return "尚未进行连接测试";
  if (test.state === "testing") return "检查中…";
  if (test.state === "success") return "连接正常";
  const detail = test.message || errorCodeMessage(test.error_code) || "未知错误";
  return `连接失败：${detail}`;
}

/** 语义色调：页面据此从 antd token 里取具体颜色。 */
export type StatusTone = "success" | "warning" | "error" | "default";

/** 数据源整体状态文案（契约 §5）。 */
export const PROVIDER_AVAILABILITY_LABELS: Record<ProviderAvailability, string> = {
  available: "可用",
  not_ready: "未就绪",
  needs_configuration: "需要配置",
  unavailable: "不可用",
  error: "异常",
  disabled: "已停用",
};

export function availabilityLabel(value: string): string {
  return PROVIDER_AVAILABILITY_LABELS[value as ProviderAvailability] ?? value;
}

export function availabilityTone(value: string): StatusTone {
  switch (value) {
    case "available":
      return "success";
    case "not_ready":
    case "needs_configuration":
      return "warning";
    case "error":
      return "error";
    default:
      return "default";
  }
}

/** 数据源类型文案；未知类型直接展示后端值。 */
export const PROVIDER_KIND_LABELS: Record<string, string> = {
  local_archive: "本地数据集",
  online_api: "在线数据源",
};

export function providerKindLabel(kind: string): string {
  return PROVIDER_KIND_LABELS[kind] ?? kind;
}

/** 资源状态文案：未下载 / 待导入 / 可用 / 更新可用 / 下载失败 / 导入失败。 */
export function resourceStatusLabel(
  resource: ProviderResourceView | null,
): string | null {
  if (!resource) return null;
  if (resource.last_error_code) {
    return resource.installed ? "导入失败" : "下载失败";
  }
  if (resource.imported) {
    return resource.update_available ? "更新可用" : "可用";
  }
  if (resource.installed) return "待导入";
  return "未下载";
}

/** 动作文案：只渲染后端声明可执行的动作。 */
export const ACTION_LABELS: Record<string, string> = {
  configure: "配置",
  authorize: "登录授权",
  download: "下载",
  import: "激活",
  update: "更新",
  retry: "重试",
  cancel: "取消",
  check_update: "检查更新",
  test_connection: "测试连接",
  apply: "保存",
  enable: "启用",
  disable: "停用",
  uninstall: "卸载",
};

/** 任务终态：到达后停止轮询并重新读取 Provider（契约 §3.2/§5）。 */
export function isTerminalJobStatus(status: string): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

export const JOB_STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  running: "进行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

export function jobStatusLabel(status: string): string {
  return JOB_STATUS_LABELS[status] ?? status;
}

/** Archive 任务的执行阶段（后端 archive_datasets 记录的 phase 值）。 */
export const JOB_PHASE_LABELS: Record<string, string> = {
  verify: "校验中",
  download: "下载中",
  staged: "已暂存",
  building: "构建索引中",
  ready: "索引就绪",
  activating: "启用中",
  activated: "已启用",
};

export function jobPhaseLabel(phase: string | null | undefined): string | null {
  if (!phase) return null;
  return JOB_PHASE_LABELS[phase] ?? phase;
}

/** 记录数：千分位 + 单位；未知值用破折号。 */
export function formatRecordCount(count: number | null | undefined): string {
  if (typeof count !== "number" || !Number.isFinite(count)) return "—";
  return `${count.toLocaleString("zh-CN")} 条记录`;
}

/** 最近成功时间：后端给的是距今秒数。 */
export function formatFreshness(seconds: number | null | undefined): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
    return "—";
  }
  if (seconds < 60) return "刚刚";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
  return `${Math.floor(seconds / 86400)} 天前`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  const digits = unitIndex === 0 || value >= 100 ? 0 : 1;
  return `${value.toFixed(digits)} ${units[unitIndex]}`;
}

/**
 * 任务进度文案：下载阶段展示字节数与百分比，构建阶段展示已处理记录数。
 * progress 形状来自后端任务记录，未知形状返回 null（不猜字段）。
 */
export function formatJobProgress(
  progress: Record<string, unknown> | null | undefined,
): string | null {
  if (!progress) return null;
  const bytes = progress.bytes;
  const total = progress.total;
  if (typeof bytes === "number" && typeof total === "number" && total > 0) {
    const percent = Math.min(100, Math.round((bytes / total) * 100));
    return `${formatBytes(bytes)} / ${formatBytes(total)}（${percent}%）`;
  }
  if (typeof bytes === "number" && bytes > 0) return formatBytes(bytes);
  const recordCount = progress.record_count;
  if (typeof recordCount === "number") {
    return `已处理 ${recordCount.toLocaleString("zh-CN")} 条记录`;
  }
  return null;
}

/**
 * 任务进度百分比：只有后端给出确定的 bytes/total 时才返回数字，
 * 不确定进度不画进度条（不制造假进度）。
 */
export function jobProgressPercent(
  progress: Record<string, unknown> | null | undefined,
): number | null {
  if (!progress) return null;
  const bytes = progress.bytes;
  const total = progress.total;
  if (
    typeof bytes === "number" &&
    typeof total === "number" &&
    Number.isFinite(bytes) &&
    Number.isFinite(total) &&
    total > 0
  ) {
    return Math.min(100, Math.max(0, Math.round((bytes / total) * 100)));
  }
  return null;
}

/** 后端返回的 ISO 时间（如 checked_at）→ 本地可读时间；缺失返回破折号。 */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", { hour12: false });
}

/** 后端错误码 → 面向用户的中文说明；未知码展示错误码本身。 */
export const PROVIDER_ERROR_MESSAGES: Record<string, string> = {
  authentication_required: "需要登录认证后才能操作数据源。",
  permission_denied: "没有权限执行该操作。",
  not_found: "未找到该数据源。",
  invalid_action: "该数据源不支持此操作。",
  invalid_request: "请求参数不合法，请检查后重试。",
  conflict: "当前状态无法执行该操作，请刷新后重试。",
  action_unavailable: "当前状态下该操作不可用。",
  provider_unavailable: "数据源暂时不可用，请稍后重试。",
  check_failed: "检查更新失败，请稍后重试。",
  internal_error: "服务端处理失败，请稍后重试。",
  http_error: "请求失败，请稍后重试。",
  archive_url_missing: "未配置 Archive 下载地址。",
  invalid_archive_url: "Archive 下载地址不合法。",
  checksum_mismatch: "Archive 校验失败，文件可能已损坏。",
  checksum_unavailable: "无法获取 Archive 校验信息。",
  download_failed: "Archive 下载失败，请稍后重试。",
  payload_too_large: "Archive 文件超出大小限制。",
  too_many_redirects: "Archive 下载重定向次数过多。",
  invalid_archive: "Archive 文件格式不合法。",
  index_verification_failed: "Archive 索引校验失败。",
  insufficient_storage: "磁盘空间不足，无法安装数据集。",
  unsupported: "当前环境不支持该操作。",
  cancelled: "操作已取消。",
  deployment_locked: "此部署未开启该数据源的读取许可。",
  deployment_not_allowed: "此部署未开启该数据源的读取许可。",
  source_deployment_locked: "此部署未开启该数据源的读取许可。",
  source_disabled: "该数据源尚未启用。",
  source_needs_configuration: "数据源缺少必要配置，请先填写后重试。",
  rate_limited: "上游请求过于频繁，请稍后重试。",
  upstream_auth_failed: "上游凭据无效或已过期，请更新后重试。",
  upstream_unavailable: "上游服务暂时不可用，请稍后重试。",
  upstream_timeout: "上游服务响应超时，请稍后重试。",
  timeout: "连接测试超时：上游服务响应超时，请检查网络或稍后重试。",
  provider_timeout: "连接测试超时：上游服务响应超时，请检查网络或稍后重试。",
  unavailable: "无法连接上游服务，请检查出站网络、DNS、TLS 或稍后重试。",
  proxy_error: "上游代理连接失败，请检查部署的出站代理配置。",
  invalid_response: "上游返回了无法识别的响应，请稍后重试。",
  unauthorized: "上游拒绝了当前凭据，请检查凭据或授权状态。",
  upstream_not_found: "上游服务接口不可用，请稍后重试。",
};

/** 把 API 错误转换成简洁中文提示，不透出响应原文。 */
export function providerErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return PROVIDER_ERROR_MESSAGES[error.code] ?? "请求失败，请稍后重试。";
  }
  return "网络请求失败，请稍后重试。";
}

/** 单个错误码的文案（用于任务/资源上记录的错误码）。 */
export function errorCodeMessage(code: string | null | undefined): string {
  if (!code) return "";
  return PROVIDER_ERROR_MESSAGES[code] ?? `错误码：${code}`;
}
