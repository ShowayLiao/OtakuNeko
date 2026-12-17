/**
 * 聊天页的会话恢复与草稿持久化。
 *
 * 草稿按「页面作用域 + 身份代次 + Session」隔离：新会话先落到临时作用域，
 * Session 确认后迁移到该 Session 的键；切换身份只清理旧身份代次的键。
 * 旧的单槽纯文本草稿（`otakuneko:chat:draft`，{scope,text}）仍可读取。
 */

import type { ComposerReference } from "./references";

const SESSION_STORAGE_KEY = "otakuneko:chat:active-session";
const DRAFT_STORAGE_KEY = "otakuneko:chat:draft";
const DRAFT_KEY_PREFIX = `${DRAFT_STORAGE_KEY}:`;
const PAGE_SCOPE = Math.random().toString(36).slice(2, 10);

function sessionStore(): Storage | null {
  try {
    if (typeof window === "undefined") return null;
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function readChatSessionId(): string | null {
  try {
    return sessionStore()?.getItem(SESSION_STORAGE_KEY) ?? null;
  } catch {
    return null;
  }
}

export function rememberChatSessionId(sessionId: string | null): void {
  try {
    const store = sessionStore();
    if (!store) return;
    if (sessionId) store.setItem(SESSION_STORAGE_KEY, sessionId);
    else store.removeItem(SESSION_STORAGE_KEY);
  } catch {
    // sessionStorage 不可用时静默降级：草稿只是便利功能。
  }
}

/**
 * 草稿作用域：同一页面生命周期内，身份代次与 Session 共同决定可恢复范围。
 * `sessionId` 为空表示「新会话」的临时作用域。
 */
export function chatDraftScope(principalEpoch: number, sessionId?: string | null): string {
  return `${PAGE_SCOPE}:${principalEpoch}:${sessionId ?? "new"}`;
}

export interface StoredChatDraft {
  text: string;
  references: ComposerReference[];
}

export const EMPTY_CHAT_DRAFT: StoredChatDraft = { text: "", references: [] };

function parseDraft(raw: string | null, expectedScope: string | null): StoredChatDraft {
  if (!raw) return EMPTY_CHAT_DRAFT;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return EMPTY_CHAT_DRAFT;
    const record = parsed as {
      scope?: unknown;
      text?: unknown;
      references?: unknown;
    };
    if (record.text !== undefined && typeof record.text !== "string") {
      return EMPTY_CHAT_DRAFT;
    }
    // 旧单槽草稿：{scope,text}，只对匹配的作用域生效。
    if (record.references === undefined) {
      if (typeof record.scope !== "string") return EMPTY_CHAT_DRAFT;
      if (expectedScope && record.scope !== expectedScope) return EMPTY_CHAT_DRAFT;
      return { text: (record.text as string | undefined) ?? "", references: [] };
    }
    if (!Array.isArray(record.references)) return EMPTY_CHAT_DRAFT;
    return {
      text: (record.text as string | undefined) ?? "",
      references: record.references as ComposerReference[],
    };
  } catch {
    return EMPTY_CHAT_DRAFT;
  }
}

export function readChatDraft(scope: string): StoredChatDraft {
  const store = sessionStore();
  if (!store) return EMPTY_CHAT_DRAFT;
  try {
    const keyed = store.getItem(`${DRAFT_KEY_PREFIX}${scope}`);
    if (keyed !== null) return parseDraft(keyed, scope);
    const legacy = store.getItem(DRAFT_STORAGE_KEY);
    if (legacy !== null) return parseDraft(legacy, scope);
  } catch {
    return EMPTY_CHAT_DRAFT;
  }
  return EMPTY_CHAT_DRAFT;
}

function isEmptyDraft(draft: StoredChatDraft): boolean {
  return draft.text.length === 0 && draft.references.length === 0;
}

export function rememberChatDraft(scope: string, draft: StoredChatDraft): void {
  const store = sessionStore();
  if (!store) return;
  try {
    // 一旦写入按作用域区分的键，旧版单槽草稿即失效，避免回退到过时文本。
    store.removeItem(DRAFT_STORAGE_KEY);
    if (isEmptyDraft(draft)) {
      store.removeItem(`${DRAFT_KEY_PREFIX}${scope}`);
      return;
    }
    store.setItem(
      `${DRAFT_KEY_PREFIX}${scope}`,
      JSON.stringify({ scope, text: draft.text, references: draft.references }),
    );
  } catch {
    // 配额不足时放弃持久化，不影响当前输入。
  }
}

/** 新会话确认后把临时草稿迁移到 Session 键，避免输入丢失。 */
export function migrateChatDraft(fromScope: string, toScope: string): void {
  if (fromScope === toScope) return;
  const draft = readChatDraft(fromScope);
  if (isEmptyDraft(draft)) return;
  rememberChatDraft(toScope, draft);
  clearChatDraft(fromScope);
}

export function clearChatDraft(scope: string): void {
  const store = sessionStore();
  if (!store) return;
  try {
    store.removeItem(`${DRAFT_KEY_PREFIX}${scope}`);
    const legacy = store.getItem(DRAFT_STORAGE_KEY);
    if (legacy) {
      const parsed = parseDraft(legacy, null);
      if (parsed.text.length === 0) store.removeItem(DRAFT_STORAGE_KEY);
    }
  } catch {
    // ignore
  }
}

/** 身份切换时清理旧代次的全部草稿（含临时 Session 作用域）。 */
export function clearChatDraftsForEpoch(principalEpoch: number): void {
  const store = sessionStore();
  if (!store) return;
  try {
    const marker = `${PAGE_SCOPE}:${principalEpoch}:`;
    for (let index = store.length - 1; index >= 0; index -= 1) {
      const key = store.key(index);
      if (key?.startsWith(DRAFT_KEY_PREFIX) && key.slice(DRAFT_KEY_PREFIX.length).startsWith(marker)) {
        store.removeItem(key);
      }
    }
    const legacy = store.getItem(DRAFT_STORAGE_KEY);
    if (legacy) {
      try {
        const parsed = JSON.parse(legacy) as { scope?: unknown };
        if (typeof parsed.scope === "string" && parsed.scope.startsWith(marker)) {
          store.removeItem(DRAFT_STORAGE_KEY);
        }
      } catch {
        // ignore
      }
    }
  } catch {
    // ignore
  }
}
