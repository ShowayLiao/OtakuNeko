import {
  Blocks,
  Cpu,
  Database,
  Eye,
  ExternalLink,
  Globe,
  HardDrive,
  LayoutGrid,
  Palette,
  ShieldCheck,
  Sparkles,
  UserRound,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import type { DeploymentCapabilities, FeatureAccess } from "@/services/v2/features";

/** 自定义设置页面路由前缀：沿用现有 /console 命名空间，避免破坏既有链接与契约。 */
export const SETTINGS_ROOT = "/console";
export const SETTINGS_APPEARANCE_PATH = "/console/appearance";
export const SETTINGS_MEMORY_PATH = "/console/memory";
/** 「通用设置」下的外部链接配置页（纯展示/跳转，非数据源）。 */
export const SETTINGS_EXTERNAL_LINKS_PATH = "/console/settings/external-links";
/** 「通用设置」下的 GenUI 显示偏好（仅前端展示，不含模型能力）。 */
export const SETTINGS_GENUI_PATH = "/console/settings/genui";
/** 「数据与服务」分类下的真实页面路由。 */
export const SETTINGS_DATA_SOURCES_PATH = "/console/settings/data-sources";
/** 「AI 与个性化」下的付费网页检索设置页。 */
export const SETTINGS_WEB_RETRIEVAL_PATH = "/console/settings/web-retrieval";
/** 「账号与隐私」下的只读身份与安全入口页。 */
export const SETTINGS_ACCOUNT_PATH = "/console/settings/account";
/** 「账号与隐私」下的协议与隐私说明页（仅云端多用户模式）。 */
export const SETTINGS_LEGAL_PATH = "/console/settings/legal";

export type SettingsDeploymentScope = "local_single_user" | "server_multi_user";

/**
 * 5 分组设置目录（对齐 RFC-67 §1.1）：
 * 通用设置 / AI 与个性化 / 扩展 / 数据与服务 / 账号与隐私。
 */
export type SettingsGroupId =
  | "general"
  | "ai"
  | "extensions"
  | "data"
  | "account";

/**
 * available 表示前端是否已经实现该设置页面；可选业务功能是否展示还要看
 * `feature` 是否被后端注册，二者相互独立。尚未实现的设置只保留导航名称，
 * 不允许进入路由。
 */
export type SettingsAvailability = "available" | "unavailable";

export interface SettingsSection {
  id: string;
  /** 对应 RFC-67 §1.2 稳定 target_id（唯一共享给导航、对话跳转、工具校验与引导）。 */
  targetId: string;
  label: string;
  group: SettingsGroupId;
  icon: LucideIcon;
  availability: SettingsAvailability;
  /** 已实现页面的入口；未实现页面不提供路由。 */
  href?: string;
  /**
   * 可选业务功能：仅当后端注册了该 feature 时，入口与路由才可用。
   * 基础设置项不设置此字段。
   */
  feature?: string;
  /**
   * 可选部署模式限制：未设置时本地与云端均可见；
   * 设置后仅当已确认的部署模式命中列表时可见且可访问（fail-closed）。
   */
  deploymentScopes?: readonly SettingsDeploymentScope[];
}

export interface SettingsGroup {
  id: SettingsGroupId;
  label: string;
  sections: SettingsSection[];
}

/** 左侧导航的固定分组、名称与顺序（5 组）。 */
export const settingsGroups: SettingsGroup[] = [
  {
    id: "general",
    label: "通用设置",
    sections: [
      {
        id: "appearance",
        targetId: "general.appearance",
        label: "外观",
        group: "general",
        icon: Palette,
        availability: "available",
        href: SETTINGS_APPEARANCE_PATH,
      },
      {
        id: "external-links",
        targetId: "general.external_links",
        label: "外部链接",
        group: "general",
        icon: ExternalLink,
        availability: "available",
        href: SETTINGS_EXTERNAL_LINKS_PATH,
      },
      {
        id: "genui",
        targetId: "general.genui",
        label: "GenUI 显示",
        group: "general",
        icon: LayoutGrid,
        availability: "available",
        href: SETTINGS_GENUI_PATH,
      },
    ],
  },
  {
    id: "ai",
    label: "AI 与个性化",
    sections: [
      {
        id: "models",
        targetId: "ai.models",
        label: "模型管理",
        group: "ai",
        icon: Cpu,
        availability: "available",
        href: "/console/models",
      },
      {
        id: "styles",
        targetId: "ai.styles",
        label: "语气与风格",
        group: "ai",
        icon: Sparkles,
        availability: "available",
        href: "/console/personalization",
      },
      {
        id: "memory",
        targetId: "ai.memory",
        label: "记忆与个性化",
        group: "ai",
        icon: Eye,
        availability: "available",
        href: SETTINGS_MEMORY_PATH,
      },
      {
        id: "web-retrieval",
        targetId: "ai.web_retrieval",
        label: "网页检索",
        group: "ai",
        icon: Globe,
        availability: "available",
        href: SETTINGS_WEB_RETRIEVAL_PATH,
      },
    ],
  },
  {
    id: "extensions",
    label: "扩展",
    sections: [
      {
        id: "integrations",
        targetId: "extensions.integrations",
        label: "插件与 MCP",
        group: "extensions",
        icon: Blocks,
        availability: "available",
        href: "/console/integrations",
      },
      {
        id: "skills",
        targetId: "extensions.skills",
        label: "技能管理",
        group: "extensions",
        icon: Wrench,
        availability: "unavailable",
      },
    ],
  },
  {
    id: "data",
    label: "数据与服务",
    sections: [
      {
        id: "data-sources",
        targetId: "data.sources",
        label: "数据源",
        group: "data",
        icon: Database,
        availability: "available",
        href: SETTINGS_DATA_SOURCES_PATH,
        feature: "data_sources",
      },
      {
        id: "storage",
        targetId: "data.storage",
        label: "存储管理",
        group: "data",
        icon: HardDrive,
        availability: "unavailable",
      },
    ],
  },
  {
    id: "account",
    label: "账号与隐私",
    sections: [
      {
        id: "account-profile",
        targetId: "account.profile",
        label: "账号与安全",
        group: "account",
        icon: UserRound,
        availability: "available",
        href: SETTINGS_ACCOUNT_PATH,
      },
      {
        id: "account-legal",
        targetId: "account.legal",
        label: "协议与隐私说明",
        group: "account",
        icon: ShieldCheck,
        availability: "available",
        href: SETTINGS_LEGAL_PATH,
        deploymentScopes: ["server_multi_user"],
      },
    ],
  },
];

export const settingsSections: SettingsSection[] = settingsGroups.flatMap(
  (group) => group.sections,
);

/**
 * 命中规则取最长前缀，保证 /console/settings/data-sources/* 高亮「数据源」
 * 而不是同样以 /console/settings 开头的其他入口。
 */
export function activeSettingsSection(
  pathname: string | null | undefined,
): string | null {
  if (!pathname) return null;
  let matched: SettingsSection | null = null;
  for (const section of settingsSections) {
    if (!section.href) continue;
    const hit =
      pathname === section.href || pathname.startsWith(`${section.href}/`);
    if (!hit) continue;
    if (!matched || section.href!.length > matched.href!.length) {
      matched = section;
    }
  }
  return matched?.id ?? null;
}

export type FeatureAccessPredicate = (featureId: string) => FeatureAccess | null;

/**
 * 云端多账号模式下，只要新鲜（非 stale）能力快照明确开放了至少一项个人数据源
 * （personal_tmdb 或 personal_bangumi），即允许展示并访问「数据源」入口。
 */
export function hasCloudPersonalDataSources(
  snapshot: { stale: boolean; capabilities: DeploymentCapabilities | null } | null,
): boolean {
  if (!snapshot || snapshot.stale || !snapshot.capabilities) return false;
  return (
    snapshot.capabilities.deployment_mode === "server_multi_user" &&
    (snapshot.capabilities.personal_tmdb === true ||
      snapshot.capabilities.personal_bangumi === true)
  );
}

/**
 * 基础设置项默认可见；未开放占位项（availability === "unavailable"）隐藏；
 * 可选业务功能项必须同时满足：
 * - 后端注册了该 Feature（能力快照中存在）；
 * - 当前身份可发现它（access 为 available 或 authentication_required）。
 *
 * 例外：云端多账号模式下若新鲜快照开放了个人数据源（personal_tmdb / personal_bangumi），
 * 「数据源」入口也对当前登录用户可见（仅展示个人数据源，不暴露管理级源）。
 *
 * forbidden 与「未确认/不存在」一样不渲染入口，避免泄漏功能存在性。
 */
export function isSettingsSectionVisible(
  section: SettingsSection,
  getAccess: FeatureAccessPredicate,
  deploymentMode?: SettingsDeploymentScope | null,
  cloudPersonalDataSources = false,
): boolean {
  if (section.availability === "unavailable") {
    return false;
  }
  if (section.deploymentScopes && section.deploymentScopes.length > 0) {
    if (!deploymentMode || !section.deploymentScopes.includes(deploymentMode)) {
      return false;
    }
  }
  if (!section.feature) return true;
  if (
    section.id === "data-sources" &&
    deploymentMode === "server_multi_user" &&
    cloudPersonalDataSources
  ) {
    return true;
  }
  const access = getAccess(section.feature);
  return access === "available" || access === "authentication_required";
}

/** 过滤导航分组；隐藏可选功能后不保留空分组。 */
export function visibleSettingsGroups(
  groups: SettingsGroup[],
  getAccess: FeatureAccessPredicate,
  deploymentMode?: SettingsDeploymentScope | null,
  cloudPersonalDataSources = false,
): SettingsGroup[] {
  return groups
    .map((group) => ({
      ...group,
      sections: group.sections.filter((section) =>
        isSettingsSectionVisible(
          section,
          getAccess,
          deploymentMode,
          cloudPersonalDataSources,
        ),
      ),
    }))
    .filter((group) => group.sections.length > 0);
}

/**
 * 当前路由所属的部署模式限制（最长前缀匹配）；无限制返回 null。
 */
export function requiredDeploymentScopesForPath(
  pathname: string | null | undefined,
): readonly SettingsDeploymentScope[] | null {
  if (!pathname) return null;
  let matched: SettingsSection | null = null;
  for (const section of settingsSections) {
    if (!section.deploymentScopes || !section.href) continue;
    const hit =
      pathname === section.href || pathname.startsWith(`${section.href}/`);
    if (!hit) continue;
    if (!matched || section.href.length > matched.href!.length) {
      matched = section;
    }
  }
  return matched?.deploymentScopes ?? null;
}

/**
 * 当前路由所属的可选业务功能（最长前缀匹配）；基础路由返回 null。
 * 设置壳层据此统一做路由守卫，页面自身不重复判断功能存在性。
 */
export function requiredFeatureForPath(
  pathname: string | null | undefined,
): string | null {
  if (!pathname) return null;
  let matched: SettingsSection | null = null;
  for (const section of settingsSections) {
    if (!section.feature || !section.href) continue;
    const hit =
      pathname === section.href || pathname.startsWith(`${section.href}/`);
    if (!hit) continue;
    if (!matched || section.href.length > matched.href!.length) {
      matched = section;
    }
  }
  return matched?.feature ?? null;
}
