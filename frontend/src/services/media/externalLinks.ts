"use client";

/**
 * External-link registry, resolver and browser-local settings.
 *
 * An external link is a display/navigation capability only: it never performs
 * metadata retrieval, never syncs a collection and never grants an agent any
 * network or tool permission. This module therefore has no API/backend
 * dependency at all.
 *
 * Security invariants:
 * - every template must be an absolute `https` URL (no `http`, no other
 *   scheme, no protocol-relative/relative URLs, no credentials);
 * - only whitelisted `{variables}` are substituted, and a variable may never
 *   appear in the protocol/host portion of the template;
 * - substituted values are `encodeURIComponent`-encoded, so a title/id can
 *   never change the origin of the resulting link;
 * - executable templates (`javascript:`, expressions, JS evaluation) are
 *   rejected outright — there is no evaluation step, only string substitution;
 * - a link with a missing required variable is not generated at all, unless the
 *   definition declares a search fallback (which renders explicitly as search).
 *
 * Storage: backend `SETTING_KEYS` is a fixed versioned contract without an
 * external-link key, so this user setting lives in a versioned `localStorage`
 * key. It is per-device and is NOT synced across devices; the settings page
 * says so explicitly.
 */

import { useCallback, useSyncExternalStore } from "react";

import { MEDIA_TYPES, type MediaType } from "@/services/v2/types";
import {
  EXTERNAL_LINK_VARIABLES,
  type ExternalLinkContext,
  type ExternalLinkDefinition,
  type ExternalLinkMode,
  type ExternalLinkVariable,
  type ResolvedExternalLink,
} from "./externalLinkTypes";

export const EXTERNAL_LINKS_SCHEMA_VERSION = 1;
export const EXTERNAL_LINKS_STORAGE_KEY = "otakuneko.external-links.v1";
/** Gap between two entries when the list is (re)numbered. */
const ORDER_STEP = 10;

/* ------------------------------------------------------------------ */
/* Built-in platforms                                                  */
/* ------------------------------------------------------------------ */

/**
 * Built-in registry. Only Bilibili and Bangumi are enabled by default; every
 * other platform is shipped disabled so the poster wall stays quiet until the
 * user opts in. Bilibili is the only pinned link (poster hover layer).
 *
 * Bangumi and Steam are `direct` when the catalog carries their id, and fall
 * back to a *search* URL when it does not — never to a fabricated direct hit.
 */
export function createDefaultExternalLinks(): ExternalLinkDefinition[] {
  return [
    {
      id: "builtin:bilibili",
      name: "哔哩哔哩",
      shortLabel: "B站",
      mediaTypes: ["anime", "movie", "tv"],
      enabled: true,
      pinned: true,
      order: 10,
      urlTemplate: "https://search.bilibili.com/all?keyword={title}",
      mode: "search",
    },
    {
      id: "builtin:bangumi",
      name: "Bangumi",
      shortLabel: "BGM",
      mediaTypes: ["anime", "manga", "book", "game", "movie", "tv", "music"],
      enabled: true,
      pinned: false,
      order: 20,
      urlTemplate: "https://bgm.tv/subject/{bangumi_id}",
      mode: "direct",
      searchUrlTemplate: "https://bgm.tv/subject_search/{title}",
    },
    {
      id: "builtin:anilist",
      name: "AniList",
      shortLabel: "AL",
      mediaTypes: ["anime"],
      enabled: false,
      pinned: false,
      order: 30,
      urlTemplate: "https://anilist.co/search/anime?search={title}",
      mode: "search",
    },
    {
      id: "builtin:myanimelist",
      name: "MyAnimeList",
      shortLabel: "MAL",
      mediaTypes: ["anime", "manga"],
      enabled: false,
      pinned: false,
      order: 40,
      urlTemplate: "https://myanimelist.net/search/all?q={title}",
      mode: "search",
    },
    {
      id: "builtin:tmdb",
      name: "TMDB",
      shortLabel: "TMDB",
      mediaTypes: ["movie", "tv"],
      enabled: false,
      pinned: false,
      order: 50,
      // TMDB paths differ between movie/tv, so a multi-search is used instead of
      // guessing a direct detail path from `tmdb_id`.
      urlTemplate: "https://www.themoviedb.org/search?query={title}",
      mode: "search",
    },
    {
      id: "builtin:douban",
      name: "豆瓣",
      shortLabel: "豆瓣",
      mediaTypes: ["movie", "tv", "book", "music", "game"],
      enabled: false,
      pinned: false,
      order: 60,
      urlTemplate: "https://www.douban.com/search?q={title}",
      mode: "search",
    },
    {
      id: "builtin:steam",
      name: "Steam",
      shortLabel: "Steam",
      mediaTypes: ["game"],
      enabled: false,
      pinned: false,
      order: 70,
      urlTemplate: "https://store.steampowered.com/app/{steam_id}",
      mode: "direct",
      searchUrlTemplate: "https://store.steampowered.com/search/?term={title}",
    },
    {
      id: "builtin:vndb",
      name: "VNDB",
      shortLabel: "VNDB",
      mediaTypes: ["game"],
      enabled: false,
      pinned: false,
      order: 80,
      urlTemplate: "https://vndb.org/v?q={title}",
      mode: "search",
    },
    {
      id: "builtin:official",
      name: "官方网站",
      shortLabel: "官网",
      mediaTypes: [...MEDIA_TYPES],
      enabled: false,
      pinned: false,
      order: 90,
      // `{website}` is only valid as the complete template; see the resolver.
      urlTemplate: "{website}",
      mode: "direct",
    },
    {
      id: "builtin:custom-search",
      name: "自定义资源搜索",
      shortLabel: "搜索",
      mediaTypes: [...MEDIA_TYPES],
      enabled: false,
      pinned: false,
      order: 100,
      urlTemplate: "https://www.google.com/search?q={title}",
      mode: "search",
    },
  ];
}

/** Frozen sample of the built-in registry; use the factory before mutating. */
export const DEFAULT_EXTERNAL_LINKS: ExternalLinkDefinition[] =
  createDefaultExternalLinks();

/** Built-in ids are namespaced; everything else was authored by the user. */
export function isBuiltinExternalLink(definition: ExternalLinkDefinition): boolean {
  return definition.id.startsWith("builtin:");
}

/* ------------------------------------------------------------------ */
/* Template validation                                                 */
/* ------------------------------------------------------------------ */

export interface ExternalLinkTemplateValidation {
  ok: boolean;
  error: string | null;
}

const VARIABLE_TOKEN_SOURCE = /\{([a-z0-9_]+)\}/g;
const HAS_WHITESPACE = /[\s\u0000-\u001f\u007f]/;
const HTTPS_PREFIX = "https://";

function isWhitelistedVariable(name: string): name is ExternalLinkVariable {
  return (EXTERNAL_LINK_VARIABLES as readonly string[]).includes(name);
}

function collectTemplateVariables(template: string): string[] {
  const pattern = new RegExp(VARIABLE_TOKEN_SOURCE.source, "g");
  const names: string[] = [];
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(template)) !== null) names.push(match[1]);
  return names;
}

/**
 * Structural validation of a user-editable template. Resolution performs the
 * same checks again on the final URL, so a stored template that bypassed this
 * validator still cannot produce an off-origin or non-https link.
 */
export function validateExternalLinkTemplate(
  template: string,
): ExternalLinkTemplateValidation {
  const raw = typeof template === "string" ? template.trim() : "";
  if (!raw) return { ok: false, error: "链接模板不能为空。" };
  if (HAS_WHITESPACE.test(raw)) {
    return { ok: false, error: "链接模板不能包含空白或控制字符。" };
  }
  // The official-site URL is a complete, validated URL on its own.
  if (raw === "{website}") return { ok: true, error: null };
  if (!raw.toLowerCase().startsWith(HTTPS_PREFIX)) {
    return { ok: false, error: "链接模板必须以 https:// 开头，不支持 http 或其他协议。" };
  }

  const authority = raw.slice(HTTPS_PREFIX.length).split(/[/?#]/, 1)[0] ?? "";
  if (!authority) return { ok: false, error: "链接模板缺少主机名。" };
  if (authority.includes("{") || authority.includes("}")) {
    return { ok: false, error: "变量不能出现在协议或主机部分。" };
  }
  if (authority.includes("@")) {
    return { ok: false, error: "链接模板不能包含用户名或密码。" };
  }
  if (authority.includes("\\")) {
    return { ok: false, error: "链接模板包含非法的转义字符。" };
  }

  const leftover = raw.replace(VARIABLE_TOKEN_SOURCE, "");
  if (leftover.includes("{") || leftover.includes("}")) {
    return { ok: false, error: "链接模板存在未闭合或非法的变量占位符。" };
  }

  for (const name of collectTemplateVariables(raw)) {
    if (!isWhitelistedVariable(name)) {
      return { ok: false, error: `不支持变量 {${name}}。` };
    }
    if (name === "website") {
      return { ok: false, error: "变量 {website} 只能单独作为完整链接模板。" };
    }
  }

  // Parse a placeholder-substituted skeleton to reject malformed URLs.
  let parsed: URL;
  try {
    parsed = new URL(raw.replace(VARIABLE_TOKEN_SOURCE, "x"));
  } catch {
    return { ok: false, error: "链接模板不是合法的 https URL。" };
  }
  if (parsed.protocol !== "https:") {
    return { ok: false, error: "链接模板必须以 https:// 开头，不支持 http 或其他协议。" };
  }
  if (parsed.username || parsed.password) {
    return { ok: false, error: "链接模板不能包含用户名或密码。" };
  }

  return { ok: true, error: null };
}

/* ------------------------------------------------------------------ */
/* Resolution                                                          */
/* ------------------------------------------------------------------ */

type TemplateResolution =
  | { kind: "resolved"; href: string }
  | { kind: "missing"; variables: ExternalLinkVariable[] }
  | { kind: "invalid" };

function nonEmptyString(value: string | null | undefined): string | null {
  const text = typeof value === "string" ? value.trim() : "";
  return text.length > 0 ? text : null;
}

function externalId(ctx: ExternalLinkContext, ...keys: string[]): string | null {
  for (const key of keys) {
    const value = nonEmptyString(ctx.externalIds[key]);
    if (value) return value;
  }
  return null;
}

function contextVariableValue(
  ctx: ExternalLinkContext,
  variable: ExternalLinkVariable,
): string | null {
  switch (variable) {
    case "title":
      return nonEmptyString(ctx.title);
    case "title_original":
      return nonEmptyString(ctx.titleOriginal);
    case "title_cn":
      return nonEmptyString(ctx.titleLocalized);
    case "title_en":
      return nonEmptyString(ctx.titleEnglish);
    case "year":
      return typeof ctx.year === "number" && Number.isFinite(ctx.year) && ctx.year > 0
        ? String(Math.trunc(ctx.year))
        : null;
    case "bangumi_id":
      return externalId(ctx, "bangumi", "bangumi_id");
    case "tmdb_id":
      return externalId(ctx, "tmdb", "tmdb_id");
    case "imdb_id":
      return externalId(ctx, "imdb", "imdb_id");
    case "steam_id":
      return externalId(ctx, "steam", "steam_id");
    case "website":
      return externalId(ctx, "website", "official", "url");
    default:
      return null;
  }
}

/** Absolute `https` URL with no credentials, or `null` when unusable. */
function safeHttpsUrl(value: string): string | null {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  if (url.protocol !== "https:") return null;
  if (!url.hostname) return null;
  if (url.username || url.password) return null;
  return url.href;
}

function templateOrigin(template: string): string | null {
  try {
    return new URL(template.replace(VARIABLE_TOKEN_SOURCE, "x")).origin;
  } catch {
    return null;
  }
}

function resolveTemplate(
  template: string,
  ctx: ExternalLinkContext,
): TemplateResolution {
  const validation = validateExternalLinkTemplate(template);
  if (!validation.ok) return { kind: "invalid" };

  const raw = template.trim();
  if (raw === "{website}") {
    const website = contextVariableValue(ctx, "website");
    if (!website) return { kind: "missing", variables: ["website"] };
    const href = safeHttpsUrl(website);
    return href ? { kind: "resolved", href } : { kind: "invalid" };
  }

  const names = collectTemplateVariables(raw) as ExternalLinkVariable[];
  const values = new Map<string, string>();
  const missing: ExternalLinkVariable[] = [];
  for (const name of names) {
    const value = contextVariableValue(ctx, name);
    if (value === null) missing.push(name);
    else values.set(name, value);
  }
  if (missing.length > 0) return { kind: "missing", variables: missing };

  // Every substituted value is percent-encoded: a title/id can only add path or
  // query data, never authority/port/protocol characters.
  const href = raw.replace(VARIABLE_TOKEN_SOURCE, (token: string) => {
    const name = token.slice(1, -1);
    const value = values.get(name);
    return value === undefined ? token : encodeURIComponent(value);
  });

  const expectedOrigin = templateOrigin(raw);
  let parsed: URL;
  try {
    parsed = new URL(href);
  } catch {
    return { kind: "invalid" };
  }
  if (parsed.protocol !== "https:") return { kind: "invalid" };
  if (parsed.username || parsed.password) return { kind: "invalid" };
  if (expectedOrigin !== null && parsed.origin !== expectedOrigin) {
    return { kind: "invalid" };
  }

  return { kind: "resolved", href: parsed.href };
}

function toResolvedLink(
  definition: ExternalLinkDefinition,
  href: string,
  mode: ExternalLinkMode,
): ResolvedExternalLink {
  return {
    id: definition.id,
    name: definition.name,
    shortLabel: definition.shortLabel,
    href,
    mode,
  };
}

function resolveDefinition(
  definition: ExternalLinkDefinition,
  ctx: ExternalLinkContext,
): ResolvedExternalLink | null {
  const primary = resolveTemplate(definition.urlTemplate, ctx);
  if (primary.kind === "resolved") {
    return toResolvedLink(definition, primary.href, definition.mode);
  }
  // A direct link with a missing id degrades to an explicit search — never to a
  // fabricated direct hit.
  if (primary.kind === "missing" && definition.searchUrlTemplate) {
    const fallback = resolveTemplate(definition.searchUrlTemplate, ctx);
    if (fallback.kind === "resolved") {
      return toResolvedLink(definition, fallback.href, "search");
    }
  }
  return null;
}

function matchesMediaType(
  definition: ExternalLinkDefinition,
  mediaType: MediaType,
): boolean {
  return (
    definition.mediaTypes.length === 0 || definition.mediaTypes.includes(mediaType)
  );
}

/**
 * Resolve every usable link for one work:
 * enabled → mediaTypes → ascending `order` (stable on input order).
 */
export function resolveExternalLinks(
  ctx: ExternalLinkContext,
  definitions: readonly ExternalLinkDefinition[],
): ResolvedExternalLink[] {
  const candidates = definitions
    .map((definition, index) => ({ definition, index }))
    .filter(
      ({ definition }) =>
        definition.enabled && matchesMediaType(definition, ctx.mediaType),
    )
    .sort(
      (a, b) =>
        a.definition.order - b.definition.order || a.index - b.index,
    );

  const links: ResolvedExternalLink[] = [];
  for (const { definition } of candidates) {
    const link = resolveDefinition(definition, ctx);
    if (link) links.push(link);
  }
  return links;
}

/**
 * Resolve one definition for the settings preview. Ignores `enabled`,
 * `mediaTypes` and `order`; still enforces every template/URL safety rule.
 */
export function previewExternalLink(
  definition: ExternalLinkDefinition,
  ctx: ExternalLinkContext,
): ResolvedExternalLink | null {
  return resolveDefinition(definition, ctx);
}

/**
 * Sample work used by the settings live preview. It is deliberately a real,
 * fully populated context so every template variable resolves.
 */
export const EXTERNAL_LINK_PREVIEW_CONTEXT: ExternalLinkContext = {
  mediaId: "preview",
  mediaType: "anime",
  title: "孤独摇滚！",
  titleOriginal: "ぼっち・ざ・ろっく！",
  titleLocalized: "孤独摇滚！",
  titleEnglish: "Bocchi the Rock!",
  year: 2022,
  externalIds: {
    bangumi: "401942",
    tmdb: "12345",
    imdb: "tt1234567",
    steam: "1234560",
    website: "https://bocchi.rocks/",
  },
};

/* ------------------------------------------------------------------ */
/* Browser-local persistence                                           */
/* ------------------------------------------------------------------ */

export interface ExternalLinksState {
  schemaVersion: number;
  links: ExternalLinkDefinition[];
}

export function createDefaultExternalLinksState(): ExternalLinksState {
  return {
    schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION,
    links: createDefaultExternalLinks(),
  };
}

export interface ExternalLinksReadResult {
  state: ExternalLinksState;
  error: string | null;
}

export interface ExternalLinksWriteResult {
  ok: boolean;
  error: string | null;
}

function browserStorage(): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage ?? null;
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function normalizeMediaTypes(value: unknown): MediaType[] {
  if (!Array.isArray(value)) return [];
  const types: MediaType[] = [];
  for (const entry of value) {
    if (
      typeof entry === "string" &&
      (MEDIA_TYPES as readonly string[]).includes(entry) &&
      !types.includes(entry as MediaType)
    ) {
      types.push(entry as MediaType);
    }
  }
  return types;
}

function normalizeDefinition(
  value: unknown,
  fallbackOrder: number,
): ExternalLinkDefinition | null {
  if (!isRecord(value)) return null;
  const id = typeof value.id === "string" ? value.id.trim() : "";
  const name = typeof value.name === "string" ? value.name.trim() : "";
  if (!id || !name) return null;

  const shortLabel =
    typeof value.shortLabel === "string" && value.shortLabel.trim()
      ? value.shortLabel.trim()
      : undefined;
  const fallbackTemplate =
    typeof value.searchUrlTemplate === "string" && value.searchUrlTemplate.trim()
      ? value.searchUrlTemplate
      : undefined;
  const order =
    typeof value.order === "number" && Number.isFinite(value.order)
      ? value.order
      : fallbackOrder;

  return {
    id,
    name,
    shortLabel,
    mediaTypes: normalizeMediaTypes(value.mediaTypes),
    enabled: value.enabled !== false,
    pinned: value.pinned === true,
    order,
    urlTemplate: typeof value.urlTemplate === "string" ? value.urlTemplate : "",
    mode: value.mode === "direct" ? "direct" : "search",
    ...(fallbackTemplate ? { searchUrlTemplate: fallbackTemplate } : {}),
  };
}

function normalizeDefinitionList(
  links: readonly ExternalLinkDefinition[],
): ExternalLinkDefinition[] {
  const normalized: ExternalLinkDefinition[] = [];
  const seen = new Set<string>();
  links.forEach((link, index) => {
    const definition = normalizeDefinition(link, index * ORDER_STEP);
    if (definition && !seen.has(definition.id)) {
      seen.add(definition.id);
      normalized.push(definition);
    }
  });
  return normalized;
}

/**
 * Coerce arbitrary stored JSON into a valid state. Unknown schema versions,
 * corrupt payloads and missing entries all fall back to the built-in registry;
 * an explicitly stored empty list is respected (the user removed every link).
 */
export function normalizeExternalLinksState(value: unknown): ExternalLinksState {
  if (
    !isRecord(value) ||
    value.schemaVersion !== EXTERNAL_LINKS_SCHEMA_VERSION ||
    !Array.isArray(value.links)
  ) {
    return createDefaultExternalLinksState();
  }
  return {
    schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION,
    links: normalizeDefinitionList(value.links as ExternalLinkDefinition[]),
  };
}

interface ExternalLinksSnapshot {
  state: ExternalLinksState;
  /** Raw payload currently stored, used to detect changes without re-parsing. */
  raw: string | null;
  error: string | null;
}

const SERVER_SNAPSHOT: ExternalLinksSnapshot = {
  state: createDefaultExternalLinksState(),
  raw: null,
  error: null,
};

let snapshotCache: ExternalLinksSnapshot | null = null;
const snapshotListeners = new Set<() => void>();

function readSnapshot(): ExternalLinksSnapshot {
  const storage = browserStorage();
  if (!storage) {
    return { state: createDefaultExternalLinksState(), raw: null, error: null };
  }

  let raw: string | null;
  try {
    raw = storage.getItem(EXTERNAL_LINKS_STORAGE_KEY);
  } catch {
    return {
      state: createDefaultExternalLinksState(),
      raw: null,
      error: "无法读取浏览器本地存储，已使用默认外部链接。",
    };
  }
  if (raw === null) {
    return { state: createDefaultExternalLinksState(), raw, error: null };
  }

  try {
    return { state: normalizeExternalLinksState(JSON.parse(raw)), raw, error: null };
  } catch {
    return {
      state: createDefaultExternalLinksState(),
      raw,
      error: "本地外部链接配置格式异常，已回退到默认配置。",
    };
  }
}

/**
 * Stable snapshot for `useSyncExternalStore`: unchanged storage yields the same
 * object, so React never sees a spurious update.
 */
function getSnapshot(): ExternalLinksSnapshot {
  const next = readSnapshot();
  if (snapshotCache && snapshotCache.raw === next.raw) return snapshotCache;
  snapshotCache = next;
  return next;
}

function getServerSnapshot(): ExternalLinksSnapshot {
  return SERVER_SNAPSHOT;
}

function subscribe(listener: () => void): () => void {
  snapshotListeners.add(listener);
  return () => {
    snapshotListeners.delete(listener);
  };
}

function publishChange(): void {
  snapshotCache = null;
  snapshotListeners.forEach((listener) => listener());
}

export function readExternalLinks(): ExternalLinksReadResult {
  const { state, error } = readSnapshot();
  return { state, error };
}

export function writeExternalLinks(
  state: ExternalLinksState,
): ExternalLinksWriteResult {
  const storage = browserStorage();
  if (!storage) {
    return {
      ok: false,
      error: "当前浏览器不支持本地存储，外部链接配置未能保存。",
    };
  }
  try {
    storage.setItem(
      EXTERNAL_LINKS_STORAGE_KEY,
      JSON.stringify({
        schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION,
        links: state.links,
      }),
    );
    return { ok: true, error: null };
  } catch {
    return { ok: false, error: "本地存储写入失败，外部链接配置未能保存。" };
  }
}

export function clearExternalLinks(): ExternalLinksWriteResult {
  const storage = browserStorage();
  if (!storage) return { ok: true, error: null };
  try {
    storage.removeItem(EXTERNAL_LINKS_STORAGE_KEY);
    return { ok: true, error: null };
  } catch {
    return { ok: false, error: "本地存储清理失败，请手动清除浏览器数据。" };
  }
}

export function createExternalLinkId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `custom:${crypto.randomUUID()}`;
  }
  return `custom:${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/* ------------------------------------------------------------------ */
/* Settings hook                                                       */
/* ------------------------------------------------------------------ */

export interface ExternalLinkDraft {
  name: string;
  mediaTypes: MediaType[];
  mode: ExternalLinkMode;
  urlTemplate: string;
  searchUrlTemplate?: string;
}

export interface ExternalLinkMutationResult {
  ok: boolean;
  error: string | null;
}

export interface UseExternalLinksResult {
  links: ExternalLinkDefinition[];
  /** Storage read/write error, surfaced by the settings page. */
  error: string | null;
  add(draft: ExternalLinkDraft): ExternalLinkMutationResult;
  update(
    id: string,
    patch: Partial<ExternalLinkDefinition>,
  ): ExternalLinkMutationResult;
  remove(id: string): ExternalLinkMutationResult;
  reorder(orderedIds: readonly string[]): ExternalLinkMutationResult;
  toggle(id: string, enabled?: boolean): ExternalLinkMutationResult;
  resetDefaults(): ExternalLinkMutationResult;
  save(links: readonly ExternalLinkDefinition[]): ExternalLinkMutationResult;
  resolved(ctx: ExternalLinkContext): ResolvedExternalLink[];
}

function invalidTemplate(
  result: ExternalLinkTemplateValidation,
): ExternalLinkMutationResult | null {
  return result.ok ? null : { ok: false, error: result.error ?? "链接模板无效。" };
}

/**
 * Read/write the per-device external-link settings and resolve links for a
 * work. SSR-safe: the server render uses the built-in registry and the browser
 * value is adopted by `useSyncExternalStore` once hydrated.
 */
export function useExternalLinks(): UseExternalLinksResult {
  const snapshot = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);

  const commit = useCallback(
    (links: readonly ExternalLinkDefinition[]): ExternalLinkMutationResult => {
      const write = writeExternalLinks({
        schemaVersion: EXTERNAL_LINKS_SCHEMA_VERSION,
        links: normalizeDefinitionList(links),
      });
      if (write.ok) publishChange();
      return { ok: write.ok, error: write.error };
    },
    [],
  );

  const save = useCallback(
    (links: readonly ExternalLinkDefinition[]): ExternalLinkMutationResult =>
      commit(links),
    [commit],
  );

  const add = useCallback(
    (draft: ExternalLinkDraft): ExternalLinkMutationResult => {
      const name = draft.name.trim();
      if (!name) return { ok: false, error: "平台名称不能为空。" };
      const templateError = invalidTemplate(
        validateExternalLinkTemplate(draft.urlTemplate),
      );
      if (templateError) return templateError;
      const fallbackTemplate = draft.searchUrlTemplate?.trim() ?? "";
      if (fallbackTemplate) {
        const fallbackError = invalidTemplate(
          validateExternalLinkTemplate(fallbackTemplate),
        );
        if (fallbackError) return fallbackError;
      }

      const current = readSnapshot().state.links;
      const maxOrder = current.reduce((max, link) => Math.max(max, link.order), 0);
      const definition: ExternalLinkDefinition = {
        id: createExternalLinkId(),
        name,
        mediaTypes: [...draft.mediaTypes],
        enabled: true,
        pinned: false,
        order: maxOrder + ORDER_STEP,
        urlTemplate: draft.urlTemplate.trim(),
        mode: draft.mode,
        ...(fallbackTemplate ? { searchUrlTemplate: fallbackTemplate } : {}),
      };
      return commit([...current, definition]);
    },
    [commit],
  );

  const update = useCallback(
    (
      id: string,
      patch: Partial<ExternalLinkDefinition>,
    ): ExternalLinkMutationResult => {
      const current = readSnapshot().state.links;
      if (!current.some((link) => link.id === id)) {
        return { ok: false, error: "未找到要更新的外部链接。" };
      }
      if (patch.urlTemplate !== undefined) {
        const templateError = invalidTemplate(
          validateExternalLinkTemplate(patch.urlTemplate),
        );
        if (templateError) return templateError;
      }
      if (patch.searchUrlTemplate) {
        const fallbackError = invalidTemplate(
          validateExternalLinkTemplate(patch.searchUrlTemplate),
        );
        if (fallbackError) return fallbackError;
      }

      return commit(
        current.map((link) =>
          link.id === id ? { ...link, ...patch, id: link.id } : link,
        ),
      );
    },
    [commit],
  );

  const remove = useCallback(
    (id: string): ExternalLinkMutationResult => {
      const current = readSnapshot().state.links;
      if (!current.some((link) => link.id === id)) {
        return { ok: false, error: "未找到要删除的外部链接。" };
      }
      return commit(current.filter((link) => link.id !== id));
    },
    [commit],
  );

  const reorder = useCallback(
    (orderedIds: readonly string[]): ExternalLinkMutationResult => {
      const current = readSnapshot().state.links;
      const byId = new Map(current.map((link) => [link.id, link]));
      const ordered: ExternalLinkDefinition[] = [];
      for (const id of orderedIds) {
        const link = byId.get(id);
        if (!link) continue;
        ordered.push(link);
        byId.delete(id);
      }
      // Ids omitted from `orderedIds` keep their place at the end.
      for (const link of byId.values()) ordered.push(link);
      return commit(
        ordered.map((link, index) => ({
          ...link,
          order: (index + 1) * ORDER_STEP,
        })),
      );
    },
    [commit],
  );

  const toggle = useCallback(
    (id: string, enabled?: boolean): ExternalLinkMutationResult => {
      const current = readSnapshot().state.links;
      const target = current.find((link) => link.id === id);
      if (!target) return { ok: false, error: "未找到要切换的外部链接。" };
      return commit(
        current.map((link) =>
          link.id === id ? { ...link, enabled: enabled ?? !link.enabled } : link,
        ),
      );
    },
    [commit],
  );

  const resetDefaults = useCallback((): ExternalLinkMutationResult => {
    const cleared = clearExternalLinks();
    if (cleared.ok) publishChange();
    return { ok: cleared.ok, error: cleared.error };
  }, []);

  const resolved = useCallback(
    (ctx: ExternalLinkContext): ResolvedExternalLink[] =>
      resolveExternalLinks(ctx, snapshot.state.links),
    [snapshot.state.links],
  );

  return {
    links: snapshot.state.links,
    error: snapshot.error,
    add,
    update,
    remove,
    reorder,
    toggle,
    resetDefaults,
    save,
    resolved,
  };
}
