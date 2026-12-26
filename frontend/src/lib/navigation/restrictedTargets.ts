/**
 * Restricted navigation target parser & resolver for chat (`#59` item 09).
 *
 * Strictly mirrors `docs/design/RFC-59-conversation-ui.md` §3 and the
 * implemented, non-destructive `target_id` subset in
 * `docs/design/RFC-67-settings-conversation-onboarding.md` §1.2.
 *
 * Security invariants:
 * - Pure functions with zero DOM, storage, network, or store side effects.
 * - Client owns every label, icon key, and route mapping; untrusted payloads
 *   can only select an allowlisted target plus its validated parameter.
 * - Rejects unknown/extra fields, arbitrary URLs, `javascript:`/`data:`,
 *   account identifiers, redirects, HTML/code injection, and prototype keys.
 * - Clicking a resolved intent never writes drafts, sends messages, saves
 *   settings, or authorizes tool calls.
 */

export const RESTRICTED_NAV_TARGETS = [
  "settings",
  "collection",
  "timeline",
  "searchWorks",
  "addWork",
  "addSchedule",
] as const;

export type RestrictedNavTargetName = (typeof RESTRICTED_NAV_TARGETS)[number];

/**
 * Collection filter categories matching `CollectionHeader.tsx` (`TYPE_OPTIONS`).
 */
export const ALLOWED_COLLECTION_CATEGORIES = [
  "all",
  "anime",
  "tv",
  "movies",
  "books",
  "games",
] as const;

export type CollectionCategory = (typeof ALLOWED_COLLECTION_CATEGORIES)[number];

const COLLECTION_CATEGORY_LABELS: Readonly<Record<CollectionCategory, string>> = {
  all: "查看我的收藏",
  anime: "查看动画收藏",
  tv: "查看剧集收藏",
  movies: "查看电影收藏",
  books: "查看书籍收藏",
  games: "查看游戏收藏",
};

interface SettingsNavEntry {
  readonly href: string;
  readonly label: string;
}

/**
 * Allowlisted `settings` section values.
 *
 * Includes the RFC-59 §3 `"models"` shorthand plus implemented, non-destructive
 * `target_id`s from RFC-67 §1.2. Explicitly excludes `unavailable` items
 * (`extensions.skills`, `data.storage`), unimplemented `account.*` routes,
 * destructive actions (`account.clear_data`, `account.delete`), and
 * parameterized/dialog-only entries that require user context or secrets.
 */
export const SETTINGS_NAV_ROUTE_MAP: Readonly<Record<string, SettingsNavEntry>> = {
  models: { href: "/console/models", label: "前往模型设置" },
  "general.appearance": { href: "/console/appearance", label: "前往外观设置" },
  "general.external_links": {
    href: "/console/settings/external-links",
    label: "前往外部链接设置",
  },
  "general.genui": {
    href: "/console/settings/genui",
    label: "前往 GenUI 显示设置",
  },
  "ai.models": { href: "/console/models", label: "前往模型设置" },
  "ai.styles": { href: "/console/personalization", label: "前往语气与风格" },
  "ai.memory": { href: "/console/memory", label: "前往记忆与个性化" },
  "ai.memory.learning": { href: "/console/memory", label: "前往学习与背景设置" },
  "ai.web_retrieval": {
    href: "/console/settings/web-retrieval",
    label: "前往网页检索设置",
  },
  "extensions.integrations": {
    href: "/console/integrations",
    label: "前往插件与 MCP",
  },
  "data.sources": {
    href: "/console/settings/data-sources",
    label: "前往数据源设置",
  },
  "data.sources.bangumi_public": {
    href: "/console/settings/data-sources/bangumi.public",
    label: "前往 Bangumi 公共数据源",
  },
  "data.sources.bangumi_account": {
    href: "/console/settings/data-sources/bangumi.account",
    label: "前往 Bangumi 账号设置",
  },
  "data.sources.tmdb": {
    href: "/console/settings/data-sources/tmdb.api",
    label: "前往 TMDB 数据源设置",
  },
};

export const ALLOWED_SETTINGS_NAV_SECTIONS: readonly string[] = Object.freeze(
  Object.keys(SETTINGS_NAV_ROUTE_MAP),
);

export type ModalNavAction = "searchWorks" | "addWork" | "addSchedule";

const MODAL_NAV_LABELS: Readonly<Record<ModalNavAction, string>> = {
  searchWorks: "搜索作品",
  addWork: "添加作品",
  addSchedule: "添加日程",
};

const REAL_DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
const TOP_LEVEL_KEYS = new Set(["type", "target", "params"]);
const DANGEROUS_KEYS = new Set(["__proto__", "constructor", "prototype"]);

export type RestrictedNavErrorCode =
  | "invalid_payload"
  | "invalid_type"
  | "unknown_target"
  | "extra_field"
  | "invalid_params"
  | "invalid_section"
  | "invalid_category"
  | "invalid_date";

export interface RestrictedNavRouteTarget {
  readonly kind: "route";
  readonly target: "settings" | "collection" | "timeline";
  readonly href: string;
  readonly label: string;
  readonly section?: string;
  readonly category?: CollectionCategory;
  readonly date?: string;
}

export interface RestrictedNavModalTarget {
  readonly kind: "modal";
  readonly target: ModalNavAction;
  readonly action: ModalNavAction;
  readonly label: string;
}

export type ResolvedRestrictedNavTarget =
  | RestrictedNavRouteTarget
  | RestrictedNavModalTarget;

export interface RestrictedNavReturnContext {
  readonly sessionId: string | null;
  readonly scrollTop?: number;
  readonly fromPath?: string;
}

export type RestrictedNavParseResult =
  | { readonly ok: true; readonly value: ResolvedRestrictedNavTarget }
  | { readonly ok: false; readonly code: RestrictedNavErrorCode };

function hasOwn(obj: object, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(obj, key);
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function rejectDangerousOrExtraKeys(
  record: Record<string, unknown>,
  allowedKeys: ReadonlySet<string>,
): boolean {
  for (const key of Object.keys(record)) {
    if (DANGEROUS_KEYS.has(key) || !allowedKeys.has(key)) {
      return true;
    }
  }
  return false;
}

/**
 * Validates that `value` is a real Gregorian calendar day formatted strictly
 * as `YYYY-MM-DD` (handles leap years and rejects rollover dates like
 * `2026-02-29` or `2026-04-31`).
 */
export function isRealCalendarDate(value: string): boolean {
  if (!REAL_DATE_PATTERN.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  if (year < 1970 || year > 2100) return false;
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

export function isAllowedSettingsNavSection(section: string): boolean {
  return hasOwn(SETTINGS_NAV_ROUTE_MAP, section);
}

export function isAllowedCollectionCategory(
  value: string,
): value is CollectionCategory {
  return (ALLOWED_COLLECTION_CATEGORIES as readonly string[]).includes(value);
}

function isRestrictedNavTargetName(
  value: string,
): value is RestrictedNavTargetName {
  return (RESTRICTED_NAV_TARGETS as readonly string[]).includes(value);
}

/**
 * Parses and strictly validates an untrusted navigation payload into a
 * client-owned route or modal intent.
 */
export function parseRestrictedNavIntent(raw: unknown): RestrictedNavParseResult {
  if (!isPlainRecord(raw)) {
    return { ok: false, code: "invalid_payload" };
  }

  if (rejectDangerousOrExtraKeys(raw, TOP_LEVEL_KEYS)) {
    return { ok: false, code: "extra_field" };
  }

  if (hasOwn(raw, "type") && raw.type !== undefined && raw.type !== "Navigate") {
    return { ok: false, code: "invalid_type" };
  }

  const target = raw.target;
  if (typeof target !== "string" || !isRestrictedNavTargetName(target)) {
    return { ok: false, code: "unknown_target" };
  }

  let params: Record<string, unknown> = {};
  if (hasOwn(raw, "params") && raw.params !== undefined) {
    if (!isPlainRecord(raw.params)) {
      return { ok: false, code: "invalid_params" };
    }
    params = raw.params;
  }

  switch (target) {
    case "settings": {
      if (rejectDangerousOrExtraKeys(params, new Set(["section"]))) {
        return { ok: false, code: "extra_field" };
      }
      if (!hasOwn(params, "section") || params.section === undefined) {
        return {
          ok: true,
          value: {
            kind: "route",
            target: "settings",
            href: "/console",
            label: "前往设置",
          },
        };
      }
      if (
        typeof params.section !== "string" ||
        !isAllowedSettingsNavSection(params.section)
      ) {
        return { ok: false, code: "invalid_section" };
      }
      const entry = SETTINGS_NAV_ROUTE_MAP[params.section];
      return {
        ok: true,
        value: {
          kind: "route",
          target: "settings",
          section: params.section,
          href: entry.href,
          label: entry.label,
        },
      };
    }

    case "collection": {
      if (rejectDangerousOrExtraKeys(params, new Set(["category"]))) {
        return { ok: false, code: "extra_field" };
      }
      if (!hasOwn(params, "category") || params.category === undefined) {
        return {
          ok: true,
          value: {
            kind: "route",
            target: "collection",
            href: "/collections",
            label: COLLECTION_CATEGORY_LABELS.all,
          },
        };
      }
      if (
        typeof params.category !== "string" ||
        !isAllowedCollectionCategory(params.category)
      ) {
        return { ok: false, code: "invalid_category" };
      }
      const category = params.category;
      return {
        ok: true,
        value: {
          kind: "route",
          target: "collection",
          category,
          href:
            category === "all"
              ? "/collections"
              : `/collections?category=${encodeURIComponent(category)}`,
          label: COLLECTION_CATEGORY_LABELS[category],
        },
      };
    }

    case "timeline": {
      if (rejectDangerousOrExtraKeys(params, new Set(["date"]))) {
        return { ok: false, code: "extra_field" };
      }
      if (!hasOwn(params, "date") || params.date === undefined) {
        return {
          ok: true,
          value: {
            kind: "route",
            target: "timeline",
            href: "/Timetable",
            label: "查看时间条",
          },
        };
      }
      if (typeof params.date !== "string" || !isRealCalendarDate(params.date)) {
        return { ok: false, code: "invalid_date" };
      }
      const date = params.date;
      return {
        ok: true,
        value: {
          kind: "route",
          target: "timeline",
          date,
          href: `/Timetable?date=${encodeURIComponent(date)}`,
          label: `查看 ${date} 时间条`,
        },
      };
    }

    case "searchWorks":
    case "addWork":
    case "addSchedule": {
      if (Object.keys(params).length > 0) {
        return { ok: false, code: "extra_field" };
      }
      return {
        ok: true,
        value: {
          kind: "modal",
          target,
          action: target,
          label: MODAL_NAV_LABELS[target],
        },
      };
    }

    default:
      return { ok: false, code: "unknown_target" };
  }
}

/**
 * Creates a sanitized, read-only return-location value object so callers can
 * restore the conversation and scroll offset after returning from a page jump.
 * Never persists to storage or mutates router state.
 */
export function createNavReturnContext(input: {
  sessionId?: string | null;
  scrollTop?: number;
  fromPath?: string;
}): RestrictedNavReturnContext {
  const sessionId =
    typeof input.sessionId === "string" && input.sessionId.trim().length > 0
      ? input.sessionId
      : null;
  const scrollTop =
    typeof input.scrollTop === "number" &&
    Number.isFinite(input.scrollTop) &&
    input.scrollTop >= 0
      ? input.scrollTop
      : undefined;
  const fromPath =
    typeof input.fromPath === "string" &&
    input.fromPath.startsWith("/") &&
    !input.fromPath.startsWith("//")
      ? input.fromPath
      : undefined;
  return {
    sessionId,
    ...(scrollTop === undefined ? {} : { scrollTop }),
    ...(fromPath === undefined ? {} : { fromPath }),
  };
}
