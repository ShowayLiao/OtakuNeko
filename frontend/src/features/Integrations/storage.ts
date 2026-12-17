"use client";

/**
 * 「插件与 MCP」本地草稿的读写与纯函数合并逻辑。
 *
 * 只通过 consoleStorage 操作 localStorage：所有写入失败（隐私模式、配额不足等）
 * 都返回中文错误信息，由页面用 antd message 提示，绝不静默吞掉。
 */

import {
  createConsoleId,
  readConsoleJson,
  writeConsoleJson,
} from "@/features/AIConsole/consoleStorage";
import { INTEGRATIONS_STORAGE_KEY } from "./data";
import type {
  ExternalMCPServerDraft,
  MCPAuthType,
  MCPIntegrationsState,
  MCPToolPreference,
  MCPTransport,
} from "./types";

export const INTEGRATIONS_SCHEMA_VERSION = 1;

export function createEmptyIntegrationsState(): MCPIntegrationsState {
  return {
    schemaVersion: INTEGRATIONS_SCHEMA_VERSION,
    drafts: [],
    toolPreferences: [],
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** 旧草稿把 OAuth 存成 "oauth2"；缺失或未知值按无需认证处理。 */
function normalizeLegacyAuthType(value: unknown): MCPAuthType {
  if (value === "oauth2" || value === "oauth") return "oauth";
  if (value === "bearer") return "bearer";
  if (value === "headers") return "headers";
  return "none";
}

function normalizeDraft(value: unknown): ExternalMCPServerDraft | null {
  if (!isRecord(value)) return null;

  const id = typeof value.id === "string" ? value.id.trim() : "";
  const name = typeof value.name === "string" ? value.name.trim() : "";
  const url = typeof value.url === "string" ? value.url.trim() : "";
  if (!id || !name || !url) return null;

  const authType = normalizeLegacyAuthType(value.authType);
  const createdAt =
    typeof value.createdAt === "string" && value.createdAt
      ? value.createdAt
      : new Date(0).toISOString();
  const updatedAt = typeof value.updatedAt === "string" ? value.updatedAt : createdAt;
  const transport: MCPTransport = "streamable-http";

  return { id, name, url, transport, authType, createdAt, updatedAt };
}

/**
 * 把 localStorage 中的任意 JSON 归一化为合法的模块状态：
 * 丢弃缺字段的草稿、按 id 去重，工具期望状态同名的后写覆盖先写。
 */
export function normalizeIntegrationsState(value: unknown): MCPIntegrationsState {
  if (!isRecord(value)) return createEmptyIntegrationsState();

  const rawDrafts = Array.isArray(value.drafts) ? value.drafts : [];
  const drafts: ExternalMCPServerDraft[] = [];
  const seenDraftIds = new Set<string>();
  for (const rawDraft of rawDrafts) {
    const draft = normalizeDraft(rawDraft);
    if (!draft || seenDraftIds.has(draft.id)) continue;
    seenDraftIds.add(draft.id);
    drafts.push(draft);
  }

  const rawPreferences = Array.isArray(value.toolPreferences) ? value.toolPreferences : [];
  const preferenceMap = new Map<string, boolean>();
  for (const rawPreference of rawPreferences) {
    if (!isRecord(rawPreference) || typeof rawPreference.toolName !== "string") continue;
    const toolName = rawPreference.toolName.trim();
    if (!toolName) continue;
    preferenceMap.set(toolName, rawPreference.enabled !== false);
  }
  const toolPreferences: MCPToolPreference[] = Array.from(preferenceMap.entries()).map(
    ([toolName, enabled]) => ({ toolName, enabled }),
  );

  return {
    schemaVersion: INTEGRATIONS_SCHEMA_VERSION,
    drafts,
    toolPreferences,
  };
}

/** 读取本地草稿；error 非空时页面提示，但不会阻断页面渲染。 */
export function readIntegrationsState(): {
  state: MCPIntegrationsState;
  error: string | null;
} {
  const { value, error } = readConsoleJsonSafely();
  if (error) return { state: createEmptyIntegrationsState(), error };
  return { state: normalizeIntegrationsState(value), error: null };
}

/** 写入本地草稿；失败时返回中文错误信息。 */
export function writeIntegrationsState(state: MCPIntegrationsState): {
  ok: boolean;
  error: string | null;
} {
  return writeConsoleJsonSafely(state);
}

export interface ExternalDraftInput {
  name: string;
  url: string;
  authType: MCPAuthType;
}

/** 生成一条新的第三方 MCP 草稿（id 走壳层 createConsoleId）。 */
export function createExternalDraft(input: ExternalDraftInput): ExternalMCPServerDraft {
  const now = new Date().toISOString();
  return {
    id: createConsoleId("mcp"),
    name: input.name.trim(),
    url: input.url.trim(),
    transport: "streamable-http",
    authType: input.authType,
    createdAt: now,
    updatedAt: now,
  };
}

/** 新增或更新草稿；更新时保留原 createdAt，只刷新 updatedAt。 */
export function upsertDraft(
  state: MCPIntegrationsState,
  draft: ExternalMCPServerDraft,
): MCPIntegrationsState {
  const existing = state.drafts.find((item) => item.id === draft.id);
  if (!existing) {
    return { ...state, drafts: [...state.drafts, draft] };
  }

  const updatedAt = new Date().toISOString();
  return {
    ...state,
    drafts: state.drafts.map((item) =>
      item.id === draft.id ? { ...draft, createdAt: item.createdAt, updatedAt } : item,
    ),
  };
}

export function removeDraft(
  state: MCPIntegrationsState,
  draftId: string,
): MCPIntegrationsState {
  return { ...state, drafts: state.drafts.filter((draft) => draft.id !== draftId) };
}

/** 保存单个工具的前端期望状态（新增或覆盖）。 */
export function setToolPreference(
  state: MCPIntegrationsState,
  toolName: string,
  enabled: boolean,
): MCPIntegrationsState {
  const exists = state.toolPreferences.some(
    (preference) => preference.toolName === toolName,
  );
  return {
    ...state,
    toolPreferences: exists
      ? state.toolPreferences.map((preference) =>
          preference.toolName === toolName ? { ...preference, enabled } : preference,
        )
      : [...state.toolPreferences, { toolName, enabled }],
  };
}

/** 工具默认启用；只有显式保存过期望状态才读取本地值。 */
export function isToolEnabled(state: MCPIntegrationsState, toolName: string): boolean {
  return state.toolPreferences.find((preference) => preference.toolName === toolName)?.enabled ?? true;
}

// 这里只包一层固定 storage key，避免在本模块重复 localStorage 细节。
function readConsoleJsonSafely(): { value: unknown; error: string | null } {
  return readConsoleJson<unknown>(INTEGRATIONS_STORAGE_KEY);
}

function writeConsoleJsonSafely(value: MCPIntegrationsState): {
  ok: boolean;
  error: string | null;
} {
  return writeConsoleJson(INTEGRATIONS_STORAGE_KEY, value);
}
