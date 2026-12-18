/**
 * 数据源（Provider）管理的 API 类型与请求封装。
 *
 * 契约：docs/plans/2026-11-25-bangumi-public-account-source-split-contract.md §5/§6。
 * 列表与详情返回同一个 `ProviderView` 形状；状态、可用操作与资源口径全部由
 * 后端计算，前端只负责展示与触发动作，不根据 provider id 推导业务分支。
 */

import { request } from "./http";

/** 数据源整体可用性（契约 §2）。 */
export type ProviderAvailability =
  | "available"
  | "not_ready"
  | "needs_configuration"
  | "unavailable"
  | "error"
  | "disabled";

/** 本地数据集（Archive）的资源状态；在线数据源为 null。 */
export interface ProviderResourceView {
  installed: boolean;
  imported: boolean;
  version: string | null;
  record_count: number | null;
  freshness_seconds: number | null;
  active_dataset: string | null;
  last_error_code: string | null;
  update_available: boolean | null;
  latest_version: string | null;
  /** 已激活索引占用的磁盘字节数；后端未提供时为 undefined。 */
  size_bytes?: number | null;
}

/** 配置字段类型（契约 §8 的 configuration_schema 元素）。 */
export type ProviderConfigurationFieldType =
  | "string"
  | "secret"
  | "boolean"
  | "integer"
  | "enum";

/**
 * 后端声明的可编辑配置字段。全部按可选字段容错：后端未返回的字段
 * 前端不猜测、不补造，只渲染后端明确声明的内容。
 */
export interface ProviderConfigurationField {
  key: string;
  label: string;
  type: ProviderConfigurationFieldType;
  required?: boolean;
  default?: unknown;
  description?: string;
  /** 仅 enum 类型使用。 */
  choices?: string[];
  /** 部署锁定：只读展示，不提交修改。 */
  locked?: boolean;
  /** secret：后端不回传当前值，留空表示保持不变。 */
  secret?: boolean;
  /** secret：后端是否已保存该字段（不回传值）。 */
  configured?: boolean;
  minimum?: number;
  maximum?: number;
}

/** 连接测试状态：`untested` 表示尚无记录，GET 不会触发探测（契约 §5）。 */
export type ProviderConnectionTestState = "untested" | "testing" | "success" | "failed";

/** 后端持久化的最近一次显式连接测试结果；GET 不会触发探测。 */
export interface ProviderConnectionTest {
  state: ProviderConnectionTestState;
  ok: boolean | null;
  error_code: string | null;
  message: string | null;
  checked_at: string | null;
}

/** 账户源认证状态（契约 §5）。 */
export type ProviderAuthStatus =
  | "disconnected"
  | "authorizing"
  | "connected"
  | "expired"
  | "invalid";

/** 账户源支持的认证方式。 */
export type ProviderAuthMethod = "oauth" | "access_token";

/** 已保存凭据的状态。 */
export type ProviderCredentialStatus = "valid" | "expired" | "missing";

/** 账户能力可用性：未实现的能力不得展示为可用。 */
export type ProviderAccountCapabilityState =
  | "available"
  | "pending_authorization"
  | "requires_approval"
  | "not_implemented";

/** 账户能力条目，完全由后端 auth.capabilities 渲染。 */
export interface ProviderAccountCapability {
  id: string;
  label: string;
  state: ProviderAccountCapabilityState;
  note: string | null;
}

/** 授权成功后由后端持久化的账户身份（非凭据，可为 null）。 */
export interface ProviderAuthIdentity {
  display_name: string;
  username: string;
  avatar_url: string | null;
  external_account_id: string;
}

/** 账户源专属的认证视图；其他数据源为 null（契约 §5）。 */
export interface ProviderAuthView {
  required: boolean;
  status: ProviderAuthStatus;
  methods: ProviderAuthMethod[];
  oauth_available: boolean;
  oauth_hint: string | null;
  binding_id: string | null;
  identity: ProviderAuthIdentity | null;
  method: ProviderAuthMethod | null;
  credential_status: ProviderCredentialStatus;
  credential_expires_at: string | null;
  last_checked_at: string | null;
  capabilities: ProviderAccountCapability[];
}

/** 当前未终态任务摘要（契约 §2）。 */
export interface ProviderJobView {
  job_id: string;
  status: string;
  phase: string | null;
  progress: Record<string, unknown> | null;
  error_code: string | null;
}

export interface ProviderView {
  id: string;
  name: string;
  kind: string;
  /** Backend display grouping; absent only on older API snapshots. */
  provider_name?: string;
  /** Backend display label for this channel, such as "公开 API" or "Archive". */
  source_name?: string;
  builtin: boolean;
  registered: boolean;
  enabled: boolean;
  configured: boolean;
  /** 凭据（secret 配置字段）是否已保存；旧后端不返回时按 `configured` 处理。 */
  credential_configured?: boolean;
  availability: ProviderAvailability;
  summary: string;
  capabilities: string[];
  /** 旧运行动作集合，保留兼容；新页面优先使用 `actions`。 */
  available_actions: string[];
  resource: ProviderResourceView | null;
  job: ProviderJobView | null;
  detail_path: string;
  /** 后端 Provider 标识（如 `bangumi`）；旧后端未返回时按可选处理。 */
  provider_id?: string;
  /** 后端注册的 Source 标识（如 `bangumi.public` / `bangumi.account` / `bangumi.archive`）。 */
  source_id?: string;
  description?: string;
  /** 可编辑配置字段声明；后端未提供时为 undefined。 */
  configuration_schema?: ProviderConfigurationField[];
  /** 当前非敏感配置值。 */
  configuration?: Record<string, unknown>;
  /** 真实可执行的管理动作（启用/停用/保存/测试连接/Archive 生命周期）。 */
  actions?: string[];
  /** 持久化配置版本，用于保存/启停的乐观并发。 */
  revision?: number;
  /** 最近一次连接测试结果；后端未测试过时为 null/undefined。 */
  last_test?: ProviderConnectionTest | null;
  /** 账户源的认证状态；其他数据源为 null（契约 §5）。 */
  auth?: ProviderAuthView | null;
}

/** 在线数据源的认证状态；本地数据集为 null。 */
export interface ProviderConfigurationAuth {
  kind: string;
  configured: boolean;
  authorized: boolean | null;
}

/** 配置页只读视图；fields 目前为空，前端不渲染可写密钥表单（契约 §3.1）。 */
export interface ProviderConfiguration {
  type: string;
  summary: string;
  fields: unknown[];
  auth: ProviderConfigurationAuth | null;
  actions: string[];
}

export interface ProviderConfigurationView {
  provider_id: string;
  configuration: ProviderConfiguration;
}

/** 动作请求体：全部可选，由具体动作决定使用哪些字段（契约 §3.2）。 */
export interface ProviderActionBody {
  archive_url?: string;
  version?: string;
  job_id?: string;
  /** `apply` 动作提交的完整非敏感配置。 */
  configuration?: Record<string, unknown>;
  /** `apply` / `enable` / `disable` 的乐观并发版本。 */
  expected_revision?: number;
}

/**
 * 动作响应：不同动作返回不同字段（202 任务、取消、检查更新、连接测试）。
 * 用可选字段承载全部契约形状，调用方按实际存在的字段分支处理。
 */
export interface ProviderActionResult {
  provider_id?: string;
  action?: string;
  status?: string;
  job_id?: string;
  job?: ProviderJobView;
  dataset?: unknown;
  ok?: boolean;
  update_available?: boolean | null;
  active_version?: string | null;
  latest_version?: string | null;
  checked_at?: string | null;
  error_code?: string | null;
  /** `authorize` 动作返回的第三方授权页地址；前端跳转后由回调完成绑定。 */
  authorization_url?: string;
}

export const providerService = {
  list(): Promise<{ items: ProviderView[] }> {
    return request<{ items: ProviderView[] }>("/catalog/providers");
  },

  get(providerId: string): Promise<ProviderView> {
    return request<ProviderView>(
      `/catalog/providers/${encodeURIComponent(providerId)}`,
    );
  },

  configuration(providerId: string): Promise<ProviderConfigurationView> {
    return request<ProviderConfigurationView>(
      `/catalog/providers/${encodeURIComponent(providerId)}/configuration`,
    );
  },

  runAction(
    providerId: string,
    action: string,
    body: ProviderActionBody = {},
  ): Promise<ProviderActionResult> {
    return request<ProviderActionResult>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/${encodeURIComponent(action)}`,
      { method: "POST", body },
    );
  },

  /**
   * 保存非敏感配置：后端校验 Schema → 构建新注册快照 → revision CAS 持久化
   * → 原子发布；返回最新 ProviderView（含新 revision）。
   */
  applyConfiguration(
    providerId: string,
    update: { configuration: Record<string, unknown>; expected_revision?: number },
  ): Promise<ProviderView> {
    return request<ProviderView>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/apply`,
      { method: "POST", body: update },
    );
  },

  /** 启用/停用一个已注册的 Source；返回最新 ProviderView。 */
  setEnabled(
    providerId: string,
    enabled: boolean,
    expectedRevision?: number,
  ): Promise<ProviderView> {
    return request<ProviderView>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/${enabled ? "enable" : "disable"}`,
      {
        method: "POST",
        body: expectedRevision === undefined ? {} : { expected_revision: expectedRevision },
      },
    );
  },

  /** 显式连接测试；后端同时持久化该数据源的最近一次测试结果。 */
  testConnection(providerId: string): Promise<ProviderConnectionTest> {
    return request<ProviderConnectionTest>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/test_connection`,
      { method: "POST", body: {} },
    );
  },

  /**
   * 用 Access Token 认证账户数据源：凭据只随本次请求头传递，不落任何前端存储。
   * 成功时后端返回含真实 identity 的最新视图。
   */
  authenticate(
    providerId: string,
    token: string,
    expectedRevision?: number,
  ): Promise<ProviderView> {
    return request<ProviderView>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/authenticate`,
      {
        method: "POST",
        body: expectedRevision === undefined ? {} : { expected_revision: expectedRevision },
        headers: { "x-provider-credential": token },
      },
    );
  },

  /** 解除账户连接：撤销后端绑定并清除凭据与身份档案。 */
  disconnect(providerId: string): Promise<ProviderView> {
    return request<ProviderView>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/disconnect`,
      { method: "POST", body: {} },
    );
  },

  /** 开始 OAuth 授权；后端未配置 OAuth 应用时返回 409 action_unavailable。 */
  startAuthorization(providerId: string): Promise<{ authorize_url: string }> {
    return request<{ authorize_url: string }>(
      `/catalog/providers/${encodeURIComponent(providerId)}/actions/authorize`,
      { method: "POST", body: {} },
    );
  },
};
