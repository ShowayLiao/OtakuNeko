import {
  SETTINGS_ACCOUNT_PATH,
  SETTINGS_APPEARANCE_PATH,
  SETTINGS_DATA_SOURCES_PATH,
  SETTINGS_EXTERNAL_LINKS_PATH,
  SETTINGS_GENUI_PATH,
  SETTINGS_LEGAL_PATH,
  SETTINGS_MEMORY_PATH,
  SETTINGS_WEB_RETRIEVAL_PATH,
  type SettingsAvailability,
  type SettingsDeploymentScope,
  type SettingsGroupId,
} from "./nav";

/**
 * RFC-67 §1.2 设置目录与稳定 `target_id` 注册表。
 *
 * 格式：`<group>.<section>[.<detail_or_dialog>]`（仅小写字母、数字、点号、下划线与连字符）。
 * 供以下四处唯一共享：
 * 1. #60 设置中心侧栏导航、二级详情与返回定位；
 * 2. #59 对话受限跳转按钮目标解析（仅暴露白名单子集）；
 * 3. #62 `open_settings` / `edit_settings` 目标校验；
 * 4. #58 新手引导五步映射。
 *
 * 注意：本文件仅描述前端目录与展示元数据，不构成授权依据；
 * 权限、部署模式、feature 与工具策略一律由服务端独立校验。
 */
export const TARGET_ID_PATTERN = /^[a-z0-9]+(?:\.[a-z0-9_-]+)+$/;

export const SETTINGS_TARGET_IDS = {
  // 通用（general）
  GENERAL_APPEARANCE: "general.appearance",
  GENERAL_EXTERNAL_LINKS: "general.external_links",
  GENERAL_EXTERNAL_LINKS_EDITOR: "general.external_links.editor",
  GENERAL_GENUI: "general.genui",

  // AI 与个性化（ai）
  AI_MODELS: "ai.models",
  AI_MODELS_PROVIDER: "ai.models.provider",
  AI_MODELS_ADD_PICKER: "ai.models.add_picker",
  AI_MODELS_TRIAL: "ai.models.trial",
  AI_STYLES: "ai.styles",
  AI_STYLES_EDITOR: "ai.styles.editor",
  AI_MEMORY: "ai.memory",
  AI_MEMORY_LEARNING: "ai.memory.learning",
  AI_WEB_RETRIEVAL: "ai.web_retrieval",
  AI_WEB_RETRIEVAL_KEY_DIALOG: "ai.web_retrieval.key_dialog",

  // 扩展（extensions）
  EXTENSIONS_INTEGRATIONS: "extensions.integrations",
  EXTENSIONS_MCP_DETAIL: "extensions.mcp.detail",
  EXTENSIONS_MCP_ADD: "extensions.mcp.add",
  EXTENSIONS_SKILLS: "extensions.skills",

  // 数据与服务（data）
  DATA_SOURCES: "data.sources",
  DATA_SOURCES_BANGUMI_PUBLIC: "data.sources.bangumi_public",
  DATA_SOURCES_BANGUMI_ACCOUNT: "data.sources.bangumi_account",
  DATA_SOURCES_TMDB: "data.sources.tmdb",
  DATA_STORAGE: "data.storage",

  // 账号与隐私（account）
  ACCOUNT_PROFILE: "account.profile",
  ACCOUNT_LEGAL: "account.legal",
  ACCOUNT_CLEAR_DATA: "account.clear_data",
  ACCOUNT_DELETE: "account.delete",
} as const;

export type SettingsTargetId =
  (typeof SETTINGS_TARGET_IDS)[keyof typeof SETTINGS_TARGET_IDS];

export type SettingsTargetKind = "section" | "detail" | "dialog" | "card";

/**
 * AI 协助边界（RFC-67 §1.2 & §3）：
 * - `none`：尚未开放或禁止唤起；
 * - `open_only`：仅可唤起定位展示（严禁 AI 编辑草稿，例如凭据/绑定/删除）；
 * - `draft_fields`：仅在用户显式点击「让 AI 帮我调整」并获有效 Grant 后，
 *   可编辑 `aiEditableFields` 白名单内的非敏感草稿字段；**任何项均无 AI 保存工具**。
 */
export type SettingsAiEditMode = "none" | "open_only" | "draft_fields";

export type { SettingsDeploymentScope };

export type SettingsOnboardingStepId =
  | "appearance"
  | "bangumi"
  | "tmdb"
  | "web_search"
  | "memory";

export type SettingsRolloutStage = "P1" | "P2" | "P3" | "P5" | "future";

export interface SettingsRegistryEntry {
  targetId: SettingsTargetId;
  group: SettingsGroupId;
  /** 对应 `nav.ts` 中所属一级侧栏导航项的 `id`。 */
  sectionId: string;
  label: string;
  kind: SettingsTargetKind;
  /** 一级页或详情页入口路由；弹窗/占位项无独立路由。 */
  route?: string;
  /** 动态路由或多路由映射（供定位与覆盖审计）。 */
  routePatterns?: readonly string[];
  parentTargetId?: SettingsTargetId;
  availability: SettingsAvailability;
  feature?: string;
  deploymentScopes?: readonly SettingsDeploymentScope[];
  helpTopicId?: string;
  onboardingStep?: SettingsOnboardingStepId;
  aiEditMode: SettingsAiEditMode;
  aiEditableFields?: readonly string[];
  /** 仅限本人表单/点击完成的操作（凭据、授权、删除、最终确认应用）。 */
  userOnlyActions?: readonly string[];
  stage: SettingsRolloutStage;
}

/**
 * 全量设置目录注册表（严格对照 RFC-67 §1.2）。
 * 新增可路由设置页、二级详情或设置弹窗时必须在此登记。
 */
export const SETTINGS_REGISTRY: readonly SettingsRegistryEntry[] = [
  // ---- 通用（general） ----
  {
    targetId: SETTINGS_TARGET_IDS.GENERAL_APPEARANCE,
    group: "general",
    sectionId: "appearance",
    label: "外观",
    kind: "section",
    route: SETTINGS_APPEARANCE_PATH,
    availability: "available",
    helpTopicId: "help.appearance",
    onboardingStep: "appearance",
    aiEditMode: "draft_fields",
    aiEditableFields: ["appearance", "primaryColor"],
    userOnlyActions: ["最终确认应用"],
    stage: "P2",
  },
  {
    targetId: SETTINGS_TARGET_IDS.GENERAL_EXTERNAL_LINKS,
    group: "general",
    sectionId: "external-links",
    label: "外部链接",
    kind: "section",
    route: SETTINGS_EXTERNAL_LINKS_PATH,
    availability: "available",
    helpTopicId: "help.external_links",
    aiEditMode: "draft_fields",
    aiEditableFields: ["items[].enabled", "items[].pinned", "items_order", "items_draft"],
    userOnlyActions: ["删除", "恢复默认", "最终确认应用"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.GENERAL_EXTERNAL_LINKS_EDITOR,
    group: "general",
    sectionId: "external-links",
    label: "外部链接编辑器",
    kind: "dialog",
    parentTargetId: SETTINGS_TARGET_IDS.GENERAL_EXTERNAL_LINKS,
    availability: "available",
    helpTopicId: "help.external_links",
    aiEditMode: "draft_fields",
    aiEditableFields: ["name", "mode", "urlTemplate", "mediaTypes"],
    userOnlyActions: ["确认保存", "删除"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.GENERAL_GENUI,
    group: "general",
    sectionId: "genui",
    label: "GenUI 显示",
    kind: "section",
    route: SETTINGS_GENUI_PATH,
    availability: "available",
    helpTopicId: "help.genui",
    aiEditMode: "draft_fields",
    aiEditableFields: [
      "enabled",
      "displayMode",
      "density",
      "images",
      "defaultLayout",
      "animations",
    ],
    userOnlyActions: ["确认应用"],
    stage: "P5",
  },

  // ---- AI 与个性化（ai） ----
  {
    targetId: SETTINGS_TARGET_IDS.AI_MODELS,
    group: "ai",
    sectionId: "models",
    label: "模型管理",
    kind: "section",
    route: "/console/models",
    availability: "available",
    helpTopicId: "help.models",
    aiEditMode: "open_only",
    userOnlyActions: ["选择或切换付费模型", "邀请码兑换", "触发真实连通性探测"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_MODELS_PROVIDER,
    group: "ai",
    sectionId: "models",
    label: "模型服务商配置",
    kind: "detail",
    route: "/console/models/[provider]",
    routePatterns: ["/console/models/[provider]"],
    parentTargetId: SETTINGS_TARGET_IDS.AI_MODELS,
    availability: "available",
    helpTopicId: "help.models_provider",
    aiEditMode: "draft_fields",
    aiEditableFields: ["enabled", "contextWindow", "maxOutputTokens", "baseUrl"],
    userOnlyActions: ["API Key 输入/清除", "连接测试", "启用高成本模型", "确认保存"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_MODELS_ADD_PICKER,
    group: "ai",
    sectionId: "models",
    label: "添加模型服务商",
    kind: "dialog",
    parentTargetId: SETTINGS_TARGET_IDS.AI_MODELS,
    availability: "available",
    helpTopicId: "help.models",
    aiEditMode: "open_only",
    userOnlyActions: ["选择服务商进入配置页"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_MODELS_TRIAL,
    group: "ai",
    sectionId: "models",
    label: "官方体验模型",
    kind: "card",
    parentTargetId: SETTINGS_TARGET_IDS.AI_MODELS,
    availability: "available",
    helpTopicId: "help.models_trial",
    aiEditMode: "open_only",
    userOnlyActions: ["输入并提交邀请码", "重测连接"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_STYLES,
    group: "ai",
    sectionId: "styles",
    label: "语气与风格",
    kind: "section",
    route: "/console/personalization",
    availability: "available",
    helpTopicId: "help.styles",
    aiEditMode: "draft_fields",
    aiEditableFields: ["preset_id"],
    userOnlyActions: ["确认应用", "删除自定义风格"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_STYLES_EDITOR,
    group: "ai",
    sectionId: "styles",
    label: "自定义风格编辑器",
    kind: "detail",
    route: "/console/personalization/new",
    routePatterns: [
      "/console/personalization/new",
      "/console/personalization/[id]/edit",
    ],
    parentTargetId: SETTINGS_TARGET_IDS.AI_STYLES,
    availability: "available",
    helpTopicId: "help.styles",
    aiEditMode: "draft_fields",
    aiEditableFields: ["name", "tone", "length"],
    userOnlyActions: ["确认保存", "删除"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_MEMORY,
    group: "ai",
    sectionId: "memory",
    label: "记忆与个性化",
    kind: "section",
    route: SETTINGS_MEMORY_PATH,
    availability: "available",
    helpTopicId: "help.memory",
    onboardingStep: "memory",
    aiEditMode: "draft_fields",
    aiEditableFields: [
      "privacy.memory",
      "privacy.activity",
      "privacy.analytics",
    ],
    userOnlyActions: ["新增或删除个人偏好/便签", "后台模型授权", "确认应用"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_MEMORY_LEARNING,
    group: "ai",
    sectionId: "memory",
    label: "记忆学习与后台设置",
    kind: "detail",
    route: SETTINGS_MEMORY_PATH,
    parentTargetId: SETTINGS_TARGET_IDS.AI_MEMORY,
    availability: "available",
    helpTopicId: "help.memory",
    aiEditMode: "draft_fields",
    aiEditableFields: ["learning.enabled", "learning.frequency"],
    userOnlyActions: ["后台模型授权", "确认应用"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL,
    group: "ai",
    sectionId: "web-retrieval",
    label: "网页检索",
    kind: "section",
    route: SETTINGS_WEB_RETRIEVAL_PATH,
    availability: "available",
    helpTopicId: "help.web_retrieval",
    onboardingStep: "web_search",
    aiEditMode: "draft_fields",
    aiEditableFields: [
      "allow_paid_calls",
      "confirm_each_call",
      "max_calls_per_run",
      "default_search_results",
    ],
    userOnlyActions: ["API Key 新增/更换/移除", "启用付费调用", "确认应用"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL_KEY_DIALOG,
    group: "ai",
    sectionId: "web-retrieval",
    label: "网页检索密钥管理",
    kind: "dialog",
    parentTargetId: SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL,
    availability: "available",
    helpTopicId: "help.web_retrieval",
    aiEditMode: "open_only",
    userOnlyActions: ["全部密钥操作均限本人表单输入"],
    stage: "P3",
  },

  // ---- 扩展（extensions） ----
  {
    targetId: SETTINGS_TARGET_IDS.EXTENSIONS_INTEGRATIONS,
    group: "extensions",
    sectionId: "integrations",
    label: "插件与 MCP",
    kind: "section",
    route: "/console/integrations",
    availability: "available",
    helpTopicId: "help.integrations",
    aiEditMode: "open_only",
    userOnlyActions: ["启用/停用/删除"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.EXTENSIONS_MCP_DETAIL,
    group: "extensions",
    sectionId: "integrations",
    label: "MCP 服务详情",
    kind: "detail",
    route: "/console/integrations/mcp/[id]",
    routePatterns: [
      "/console/integrations/mcp/[id]",
      "/console/integrations/mcp/media",
      "/console/integrations/mcp/server/[id]",
    ],
    parentTargetId: SETTINGS_TARGET_IDS.EXTENSIONS_INTEGRATIONS,
    availability: "available",
    helpTopicId: "help.mcp",
    aiEditMode: "draft_fields",
    aiEditableFields: ["enabled", "allowedTools"],
    userOnlyActions: ["连接凭据/地址变更", "确认保存", "删除外部 MCP"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.EXTENSIONS_MCP_ADD,
    group: "extensions",
    sectionId: "integrations",
    label: "添加外部 MCP 服务",
    kind: "detail",
    route: "/console/integrations/add",
    parentTargetId: SETTINGS_TARGET_IDS.EXTENSIONS_INTEGRATIONS,
    availability: "available",
    helpTopicId: "help.mcp",
    aiEditMode: "draft_fields",
    aiEditableFields: ["name", "description"],
    userOnlyActions: ["地址与凭据提交", "确认注册"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.EXTENSIONS_SKILLS,
    group: "extensions",
    sectionId: "skills",
    label: "技能管理",
    kind: "section",
    availability: "unavailable",
    aiEditMode: "none",
    stage: "future",
  },

  // ---- 数据与服务（data） ----
  {
    targetId: SETTINGS_TARGET_IDS.DATA_SOURCES,
    group: "data",
    sectionId: "data-sources",
    label: "数据源",
    kind: "section",
    route: SETTINGS_DATA_SOURCES_PATH,
    availability: "available",
    feature: "data_sources",
    helpTopicId: "help.data_sources",
    aiEditMode: "open_only",
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_PUBLIC,
    group: "data",
    sectionId: "data-sources",
    label: "Bangumi 公共数据源",
    kind: "detail",
    route: `${SETTINGS_DATA_SOURCES_PATH}/bangumi.public`,
    parentTargetId: SETTINGS_TARGET_IDS.DATA_SOURCES,
    availability: "available",
    feature: "data_sources",
    deploymentScopes: ["local_single_user"],
    helpTopicId: "help.bangumi",
    aiEditMode: "open_only",
    userOnlyActions: ["公共配置与测试"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT,
    group: "data",
    sectionId: "data-sources",
    label: "Bangumi 个人账户",
    kind: "detail",
    route: `${SETTINGS_DATA_SOURCES_PATH}/bangumi.account`,
    parentTargetId: SETTINGS_TARGET_IDS.DATA_SOURCES,
    availability: "available",
    feature: "data_sources",
    helpTopicId: "help.bangumi",
    onboardingStep: "bangumi",
    aiEditMode: "open_only",
    userOnlyActions: [
      "OAuth 授权",
      "Token 绑定/重授权/断开",
      "连接测试",
      "收藏同步",
    ],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB,
    group: "data",
    sectionId: "data-sources",
    label: "个人 TMDB 凭据",
    kind: "detail",
    route: `${SETTINGS_DATA_SOURCES_PATH}/[id]`,
    routePatterns: [`${SETTINGS_DATA_SOURCES_PATH}/[id]`],
    parentTargetId: SETTINGS_TARGET_IDS.DATA_SOURCES,
    availability: "available",
    feature: "data_sources",
    helpTopicId: "help.tmdb",
    onboardingStep: "tmdb",
    aiEditMode: "open_only",
    userOnlyActions: ["API Read Access Token 填写/替换/移除", "连接测试"],
    stage: "P3",
  },
  {
    targetId: SETTINGS_TARGET_IDS.DATA_STORAGE,
    group: "data",
    sectionId: "storage",
    label: "存储管理",
    kind: "section",
    availability: "unavailable",
    aiEditMode: "none",
    stage: "future",
  },

  // ---- 账号与隐私（account） ----
  {
    targetId: SETTINGS_TARGET_IDS.ACCOUNT_PROFILE,
    group: "account",
    sectionId: "account-profile",
    label: "账号与安全",
    kind: "section",
    route: SETTINGS_ACCOUNT_PATH,
    availability: "available",
    helpTopicId: "help.account",
    aiEditMode: "open_only",
    userOnlyActions: ["修改密码", "恢复码", "退出"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.ACCOUNT_LEGAL,
    group: "account",
    sectionId: "account-legal",
    label: "协议与隐私说明",
    kind: "section",
    route: SETTINGS_LEGAL_PATH,
    availability: "available",
    deploymentScopes: ["server_multi_user"],
    helpTopicId: "help.legal",
    aiEditMode: "open_only",
    userOnlyActions: ["阅读确认"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.ACCOUNT_CLEAR_DATA,
    group: "account",
    sectionId: "account-profile",
    label: "清除个人数据",
    kind: "dialog",
    parentTargetId: SETTINGS_TARGET_IDS.ACCOUNT_PROFILE,
    availability: "available",
    deploymentScopes: ["server_multi_user"],
    helpTopicId: "help.account_delete",
    aiEditMode: "open_only",
    userOnlyActions: ["身份复核", "二次确认", "单次凭证"],
    stage: "P5",
  },
  {
    targetId: SETTINGS_TARGET_IDS.ACCOUNT_DELETE,
    group: "account",
    sectionId: "account-profile",
    label: "注销账号",
    kind: "dialog",
    parentTargetId: SETTINGS_TARGET_IDS.ACCOUNT_PROFILE,
    availability: "available",
    deploymentScopes: ["server_multi_user"],
    helpTopicId: "help.account_delete",
    aiEditMode: "open_only",
    userOnlyActions: ["身份复核", "二次确认", "撤销全会话"],
    stage: "P5",
  },
];

/** RFC-67 §1.1 旧路由兼容映射（仅重定向参考，不新增第二套表单）。 */
export const SETTINGS_LEGACY_REDIRECTS: ReadonlyArray<{
  from: string;
  to: string;
}> = [
  { from: "/settings", to: SETTINGS_APPEARANCE_PATH },
  { from: "/settings/personal", to: SETTINGS_MEMORY_PATH },
  {
    from: "/console/settings/accounts",
    to: `${SETTINGS_DATA_SOURCES_PATH}/bangumi.account`,
  },
  {
    from: "/console/data",
    to: `${SETTINGS_DATA_SOURCES_PATH}/bangumi.account`,
  },
  {
    from: `${SETTINGS_DATA_SOURCES_PATH}/bangumi.api`,
    to: `${SETTINGS_DATA_SOURCES_PATH}/bangumi.public`,
  },
];

export const SETTINGS_REGISTRY_BY_ID: ReadonlyMap<string, SettingsRegistryEntry> =
  new Map(SETTINGS_REGISTRY.map((entry) => [entry.targetId, entry]));

export function getSettingsTarget(
  targetId: string | null | undefined,
): SettingsRegistryEntry | null {
  if (!targetId) return null;
  return SETTINGS_REGISTRY_BY_ID.get(targetId) ?? null;
}

export function isRegisteredTargetId(
  targetId: string | null | undefined,
): targetId is SettingsTargetId {
  return Boolean(targetId && SETTINGS_REGISTRY_BY_ID.has(targetId));
}

export function canAiDraftEdit(entry: SettingsRegistryEntry): boolean {
  return (
    entry.aiEditMode === "draft_fields" &&
    Array.isArray(entry.aiEditableFields) &&
    entry.aiEditableFields.length > 0
  );
}

export function getRegistryEntryForSection(
  sectionId: string,
): SettingsRegistryEntry | null {
  return (
    SETTINGS_REGISTRY.find(
      (entry) => entry.kind === "section" && entry.sectionId === sectionId,
    ) ?? null
  );
}

export function getRegistryEntriesForGroup(
  groupId: SettingsGroupId,
): readonly SettingsRegistryEntry[] {
  return SETTINGS_REGISTRY.filter((entry) => entry.group === groupId);
}

export function getOpenableSettingsTargetIds(): readonly SettingsTargetId[] {
  return SETTINGS_REGISTRY.filter(
    (entry) => entry.availability === "available" && entry.aiEditMode !== "none",
  ).map((entry) => entry.targetId);
}
