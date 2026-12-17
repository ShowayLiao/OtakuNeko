"use client";

/**
 * 「个性化与回复风格」的本地持久化与可订阅快照。
 *
 * 只保存风格偏好，不包含 API Key、Token 等凭据。读取时对损坏数据
 * 回退默认配置并给出可展示提示；写入失败由调用方提示且不改变界面状态。
 */

import {
  readConsoleJson,
  writeConsoleJson,
  type ConsoleStorageWrite,
} from "../AIConsole/consoleStorage";
import {
  DEFAULT_STYLE_PROFILE_ID,
  STYLE_SCHEMA_VERSION,
  getBuiltinStyleProfile,
  isStyleDepth,
  isStyleTone,
  type StylePreferences,
  type StyleProfile,
} from "./types";

export const STYLE_PREFERENCES_KEY = "otakuneko.style-preferences.v1";

const CORRUPTED_DATA_ERROR = "本地数据格式异常，已回退到默认配置。";

export function createDefaultStylePreferences(): StylePreferences {
  return {
    schemaVersion: STYLE_SCHEMA_VERSION,
    activeProfileId: DEFAULT_STYLE_PROFILE_ID,
    customProfiles: [],
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function sanitizeStyleProfile(value: unknown): StyleProfile | null {
  if (!isRecord(value)) return null;
  const id = typeof value.id === "string" ? value.id.trim() : "";
  const name = typeof value.name === "string" ? value.name.trim() : "";
  // 自定义风格不能覆盖内置风格 ID，空 ID/名称为无效条目。
  if (!id || !name || getBuiltinStyleProfile(id)) return null;
  const createdAt = typeof value.createdAt === "string" ? value.createdAt : "";
  return {
    id,
    name,
    description: typeof value.description === "string" ? value.description : "",
    tone: isStyleTone(value.tone) ? value.tone : "natural",
    depth: isStyleDepth(value.depth) ? value.depth : "normal",
    customInstructions:
      typeof value.customInstructions === "string" ? value.customInstructions : "",
    rawOnly: value.rawOnly === true,
    createdAt,
    updatedAt: typeof value.updatedAt === "string" ? value.updatedAt : createdAt,
  };
}

function sanitizeStylePreferences(value: unknown): StylePreferences {
  if (!isRecord(value)) return createDefaultStylePreferences();

  const customProfiles: StyleProfile[] = [];
  const seenIds = new Set<string>();
  if (Array.isArray(value.customProfiles)) {
    for (const item of value.customProfiles) {
      const profile = sanitizeStyleProfile(item);
      if (!profile || seenIds.has(profile.id)) continue;
      seenIds.add(profile.id);
      customProfiles.push(profile);
    }
  }

  const activeProfileId =
    typeof value.activeProfileId === "string" &&
    (getBuiltinStyleProfile(value.activeProfileId) !== undefined ||
      seenIds.has(value.activeProfileId))
      ? value.activeProfileId
      : DEFAULT_STYLE_PROFILE_ID;

  return {
    schemaVersion: STYLE_SCHEMA_VERSION,
    activeProfileId,
    customProfiles,
  };
}

export interface StylePreferencesSnapshot {
  preferences: StylePreferences;
  /** 本地数据损坏时的可展示提示；数据正常时为 null。 */
  error: string | null;
}

const DEFAULT_SNAPSHOT: StylePreferencesSnapshot = {
  preferences: createDefaultStylePreferences(),
  error: null,
};

function buildSnapshot(): StylePreferencesSnapshot {
  const read = readConsoleJson<unknown>(STYLE_PREFERENCES_KEY);
  if (read.error) {
    return { preferences: createDefaultStylePreferences(), error: read.error };
  }
  if (read.value === null) return DEFAULT_SNAPSHOT;

  const validShape =
    isRecord(read.value) &&
    read.value.schemaVersion === STYLE_SCHEMA_VERSION &&
    Array.isArray(read.value.customProfiles) &&
    typeof read.value.activeProfileId === "string";

  return {
    preferences: sanitizeStylePreferences(read.value),
    error: validShape ? null : CORRUPTED_DATA_ERROR,
  };
}

let cachedSnapshot: StylePreferencesSnapshot = DEFAULT_SNAPSHOT;
let cachedRaw: string | null = null;
let hasCachedSnapshot = false;

/**
 * 供 useSyncExternalStore 使用的客户端快照。
 * 只有 localStorage 原始字符串变化时才重建对象，保证快照引用稳定。
 */
export function getStylePreferencesSnapshot(): StylePreferencesSnapshot {
  if (typeof window === "undefined") return DEFAULT_SNAPSHOT;

  let raw: string | null;
  try {
    raw = window.localStorage.getItem(STYLE_PREFERENCES_KEY);
  } catch {
    // 无法读取本地存储时也要缓存结果，避免每次渲染返回新对象。
    if (!hasCachedSnapshot) {
      hasCachedSnapshot = true;
      cachedRaw = null;
      cachedSnapshot = buildSnapshot();
    }
    return cachedSnapshot;
  }

  if (hasCachedSnapshot && raw === cachedRaw) return cachedSnapshot;

  cachedRaw = raw;
  hasCachedSnapshot = true;
  cachedSnapshot = buildSnapshot();
  return cachedSnapshot;
}

/** 服务端/水合阶段使用的稳定快照，避免读取 localStorage 造成水合不一致。 */
export function getServerStylePreferencesSnapshot(): StylePreferencesSnapshot {
  return DEFAULT_SNAPSHOT;
}

const listeners = new Set<() => void>();

export function subscribeStylePreferences(listener: () => void): () => void {
  listeners.add(listener);
  if (typeof window === "undefined") {
    return () => {
      listeners.delete(listener);
    };
  }

  const handleStorage = (event: StorageEvent) => {
    if (event.key !== null && event.key !== STYLE_PREFERENCES_KEY) return;
    hasCachedSnapshot = false;
    listener();
  };
  window.addEventListener("storage", handleStorage);

  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", handleStorage);
  };
}

function notifyStylePreferencesChanged(): void {
  hasCachedSnapshot = false;
  for (const listener of listeners) listener();
}

/** 一次性读取当前配置；读取失败时回退默认配置并返回提示。 */
export function loadStylePreferences(): StylePreferencesSnapshot {
  return buildSnapshot();
}

/** 持久化配置；成功后通知订阅者。失败时返回错误，由调用方提示。 */
export function saveStylePreferences(
  preferences: StylePreferences,
): ConsoleStorageWrite {
  const write = writeConsoleJson(STYLE_PREFERENCES_KEY, preferences);
  if (write.ok) notifyStylePreferencesChanged();
  return write;
}
