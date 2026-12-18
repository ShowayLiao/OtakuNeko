/**
 * sessionStorage boundary for the L2 lab.
 *
 * Only declared data is persisted: the per-message/per-block/per-control
 * selections, the committed snapshots and the theme. Free-form composer notes
 * are stripped from committed snapshots before writing, so nothing the user
 * types is ever stored. Everything lives in the `nkn:lab-genui:v1:` namespace;
 * each (mock session, scenario) pair has its own key so switching the fixture
 * neither reads nor overwrites the other combination's state.
 *
 * Legacy payloads written before this partition carry no `scenarioId` and
 * cannot be attributed safely: they are rejected on read and can be removed
 * with the lab's 「清空本地存储」 control.
 */

import type { Theme } from "../spec/schema";
import type {
  CommittedDraft,
  LabChatState,
  LabMessage,
  SelectionMap,
} from "../state/reducer";

export const STORAGE_NAMESPACE = "nkn:lab-genui:v1:";
export const SESSION_KEY_PREFIX = `${STORAGE_NAMESPACE}session:`;
export const THEME_KEY = `${STORAGE_NAMESPACE}theme`;

export const sessionStorageKey = (sessionId: string, scenarioId: string) =>
  `${SESSION_KEY_PREFIX}${encodeURIComponent(sessionId)}::${encodeURIComponent(scenarioId)}`;

/** Every scenario partition that belongs to one mock session. */
const sessionKeyPrefix = (sessionId: string) =>
  `${SESSION_KEY_PREFIX}${encodeURIComponent(sessionId)}::`;

export interface PersistedSession {
  version: 1;
  sessionId: string;
  /** Mock scenario the data belongs to; selecting another fixture must not restore it. */
  scenarioId: string;
  theme: Theme;
  selections: SelectionMap;
  committed: Record<string, CommittedDraft>;
}

export interface RestoredSession {
  selections: SelectionMap;
  committed: Record<string, CommittedDraft>;
  theme: Theme | null;
}

/** Snapshot of committed drafts without the free-form note. */
const serializeCommitted = (
  committed: Record<string, CommittedDraft>,
): Record<string, CommittedDraft> => {
  const result: Record<string, CommittedDraft> = {};
  for (const [id, draft] of Object.entries(committed)) {
    result[id] = {
      id: draft.id,
      items: draft.items.map((item) => ({ ...item })),
      note: "",
      committedAt: draft.committedAt,
    };
  }
  return result;
};

/** Extract the declared selections from ready blocks in the current chat.
 *
 * The persisted candidate map is the base: while the scripted stream is only
 * partially replayed, blocks that have not arrived yet (or are still pending)
 * keep their stored values instead of being silently dropped by the next save.
 * A block that finished replaying is authoritative — including an explicit
 * clear, which removes its entry so an old value cannot be resurrected.
 */
export function extractSelections(
  chat: LabChatState,
  restored: SelectionMap = chat.restoredSelections,
): SelectionMap {
  const selections: SelectionMap = {};
  for (const [messageId, blocks] of Object.entries(restored)) {
    const copied: Record<string, Record<string, string[]>> = {};
    for (const [blockId, values] of Object.entries(blocks)) {
      copied[blockId] = Object.fromEntries(
        Object.entries(values).map(([controlId, list]) => [controlId, [...list]]),
      );
    }
    if (Object.keys(copied).length > 0) selections[messageId] = copied;
  }
  for (const message of chat.messages) {
    if (message.role !== "assistant") continue;
    for (const segment of message.segments) {
      if (segment.kind !== "block") continue;
      const block = segment.block;
      if (block.status !== "ready" || block.controls.length === 0) continue;
      const values: Record<string, string[]> = {};
      for (const control of block.controls) {
        const selected = block.values[control.id];
        if (selected && selected.length > 0) values[control.id] = [...selected];
      }
      const messageEntry = selections[message.id] ?? {};
      // Ready block overrides whatever was restored: current state wins.
      delete messageEntry[block.instanceId];
      if (Object.keys(values).length > 0) messageEntry[block.instanceId] = values;
      if (Object.keys(messageEntry).length > 0) {
        selections[message.id] = messageEntry;
      } else if (selections[message.id]) {
        delete selections[message.id];
      }
    }
  }
  return selections;
}

const isStringArrayRecord = (value: unknown): value is Record<string, string[]> => {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  return Object.values(value).every(
    (item) => Array.isArray(item) && item.every((entry) => typeof entry === "string"),
  );
};

const isSelectionMap = (value: unknown): value is SelectionMap => {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  return Object.values(value).every(
    (blocks) =>
      typeof blocks === "object" &&
      blocks !== null &&
      !Array.isArray(blocks) &&
      Object.values(blocks).every(isStringArrayRecord),
  );
};

const isCommittedMap = (value: unknown): value is Record<string, CommittedDraft> => {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  return Object.values(value).every((entry) => {
    if (typeof entry !== "object" || entry === null) return false;
    const draft = entry as Partial<CommittedDraft>;
    return (
      typeof draft.id === "string" &&
      Array.isArray(draft.items) &&
      draft.items.every(
        (item) =>
          typeof item === "object" &&
          item !== null &&
          typeof (item as { label?: unknown }).label === "string" &&
          typeof (item as { value?: unknown }).value === "string",
      )
    );
  });
};

const getStorage = (): Storage | null => {
  try {
    if (typeof window === "undefined") return null;
    return window.sessionStorage;
  } catch {
    return null;
  }
};

export function readTheme(): Theme | null {
  const storage = getStorage();
  if (!storage) return null;
  try {
    const raw = storage.getItem(THEME_KEY);
    return raw === "dark" || raw === "light" ? raw : null;
  } catch {
    return null;
  }
}

export function writeTheme(theme: Theme): void {
  const storage = getStorage();
  if (!storage) return;
  try {
    storage.setItem(THEME_KEY, theme);
  } catch {
    /* storage unavailable / quota; the lab degrades to in-memory only */
  }
}

export function readSession(
  sessionId: string,
  scenarioId: string,
): RestoredSession | null {
  const storage = getStorage();
  if (!storage) return null;
  try {
    const raw = storage.getItem(sessionStorageKey(sessionId, scenarioId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PersistedSession>;
    if (
      typeof parsed !== "object" ||
      parsed === null ||
      parsed.version !== 1 ||
      parsed.sessionId !== sessionId ||
      // Legacy payloads have no scenarioId and are explicitly rejected instead
      // of being guessed into the default fixture.
      parsed.scenarioId !== scenarioId
    ) {
      return null;
    }
    const selections = isSelectionMap(parsed.selections) ? parsed.selections : {};
    const committed = isCommittedMap(parsed.committed) ? parsed.committed : {};
    const theme = parsed.theme === "dark" || parsed.theme === "light" ? parsed.theme : null;
    return { selections, committed, theme };
  } catch {
    return null;
  }
}

export function writeSession(
  sessionId: string,
  chat: LabChatState,
  theme: Theme,
  scenarioId: string,
): PersistedSession | null {
  const storage = getStorage();
  const payload: PersistedSession = {
    version: 1,
    sessionId,
    scenarioId,
    theme,
    selections: extractSelections(chat),
    committed: serializeCommitted(chat.committed),
  };
  if (!storage) return payload;
  try {
    storage.setItem(sessionStorageKey(sessionId, scenarioId), JSON.stringify(payload));
  } catch {
    /* ignore quota errors — the lab still works in memory */
  }
  return payload;
}

/** Reset one mock session: drop every scenario partition of that session. */
export function clearSession(sessionId: string): void {
  const storage = getStorage();
  if (!storage) return;
  try {
    const prefix = sessionKeyPrefix(sessionId);
    for (const key of allNamespaceKeys(storage)) {
      if (key.startsWith(prefix)) storage.removeItem(key);
    }
  } catch {
    /* ignore */
  }
}

export function clearAll(): void {
  const storage = getStorage();
  if (!storage) return;
  try {
    storage.removeItem(THEME_KEY);
    for (const key of allNamespaceKeys(storage)) storage.removeItem(key);
  } catch {
    /* ignore */
  }
}

/** Debug-panel helper: current keys inside the lab namespace. */
export function listStorageKeys(): string[] {
  const storage = getStorage();
  if (!storage) return [];
  try {
    return allNamespaceKeys(storage).sort();
  } catch {
    return [];
  }
}

function allNamespaceKeys(storage: Storage): string[] {
  const keys: string[] = [];
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index);
    if (key && key.startsWith(STORAGE_NAMESPACE)) keys.push(key);
  }
  return keys;
}

/** Test/severity aid: which messages have declared selections. */
export function selectionSummary(chat: LabChatState): Array<{ messageId: string; blocks: number }> {
  return Object.entries(extractSelections(chat)).map(([messageId, blocks]) => ({
    messageId,
    blocks: Object.keys(blocks).length,
  }));
}

export type { LabMessage };
