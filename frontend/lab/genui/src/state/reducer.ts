/**
 * Pure chat-state reducer for the L2 lab.
 *
 * A streamed answer is a sequence of segments (text / pending block / ready
 * block / text). Everything the user does — selecting a choice, staging the
 * composer draft, committing — is expressed as reducer events, so the real
 * component tree is exercised by the app and by the tests (no test-only
 * reimplementation).
 *
 * Invariants:
 * - replaying an already-applied stream eventId is a no-op (dedupe);
 * - a block is validated when its event arrives and becomes interactive only
 *   after its block-ready event;
 * - selections are lifted to (messageId, blockId, controlId) and are never
 *   re-initialised by later text/block events, replay or zoom;
 * - a committed draft is an immutable snapshot: later edits only touch the
 *   uncommitted composer draft.
 */

import {
  isDateInDeclaredRange,
  resolveActionItems,
  type ActionName,
  type ButtonNode,
  type ControlDeclaration,
  type LabNode,
  type SpecError,
} from "../spec/schema";
import { validateBlockSpec } from "../spec/validate";
import type { StreamMessage } from "../stream/events";

export const DRAFT_NOTE_LIMIT = 300;
/**
 * Dedupe ledger window. Keys are (answer/turn, event) pairs, so the previous
 * answer cannot swallow a reused eventId of the next one; only the newest 400
 * pairs are remembered (an old, already-rendered event no longer re-applies).
 */
export const EVENT_LEDGER_LIMIT = 400;
const INTERACTION_LIMIT = 120;

export interface LabBlock {
  instanceId: string;
  status: "pending" | "ready" | "error";
  /** Raw payload, kept for the debug panel. */
  payload: unknown;
  /** Normalised tree when status === "ready". */
  root: LabNode | null;
  controls: ControlDeclaration[];
  values: Record<string, string[]>;
  errors: SpecError[];
  receivedAt: string;
}

export type LabSegment =
  | { kind: "text"; text: string }
  | { kind: "block"; blockId: string; block: LabBlock };

export interface CommittedChip {
  controlId: string;
  value: string;
  label: string;
  kind: "choice" | "date";
}

export type DraftChip = CommittedChip;

export interface LabUserMessage {
  id: string;
  role: "user";
  text: string;
  chips: CommittedChip[];
  committedDraftId: string;
}

export interface LabAssistantMessage {
  id: string;
  role: "assistant";
  segments: LabSegment[];
}

export type LabMessage = LabUserMessage | LabAssistantMessage;

/** One block's contribution to the pending draft, keyed by (message, block). */
export interface DraftContribution {
  messageId: string;
  blockId: string;
  items: DraftChip[];
}

export interface PendingDraft {
  id: string;
  sourceMessageId: string;
  blockId: string;
  action: ActionName;
  sources: string[];
  /** Flattened union of every contribution; this is what the composer renders. */
  items: DraftChip[];
  /**
   * Per-source contributions: staging one block again replaces only that
   * block's items, so independent blocks merge into the same draft while
   * same-source re-selection updates in place.
   */
  contributions: DraftContribution[];
  /** Serialised item list; lets the debug panel show why a re-stage replaced the draft. */
  itemFingerprint: string;
  /** In-memory only; never serialised into sessionStorage. */
  note: string;
}

export interface CommittedDraft {
  id: string;
  items: CommittedChip[];
  note: string;
  committedAt: string;
}

export type InteractionKind =
  | "block-engage"
  | "draft-stage"
  | "draft-remove"
  | "draft-note"
  | "draft-commit"
  | "draft-clear"
  | "zoom-open"
  | "zoom-close"
  | "reset";

export interface InteractionLogEntry {
  id: string;
  kind: InteractionKind;
  detail: string;
  at: string;
}

export type SelectionMap = Record<string, Record<string, Record<string, string[]>>>;

export interface LabChatState {
  messages: LabMessage[];
  openTurnId: string | null;
  pendingDraft: PendingDraft | null;
  committed: Record<string, CommittedDraft>;
  /** Restored selections: messageId -> blockId -> controlId -> values. */
  restoredSelections: SelectionMap;
  interactions: InteractionLogEntry[];
  appliedEventIds: string[];
  scrollTick: number;
}

export type LabChatAction =
  | { type: "chat/replay"; message: StreamMessage }
  | { type: "chat/reset" }
  | { type: "block/engage"; messageId: string; blockId: string; controlId: string; values: string[] }
  | {
      type: "draft/stage";
      request: { messageId: string; blockId: string; action: ActionName; sources: string[] };
    }
  | { type: "draft/removeItem"; index: number }
  | { type: "draft/setNote"; note: string }
  | { type: "draft/clear" }
  | { type: "draft/commit" };

let clockCounter = 0;

/** Deterministic fake clock: good enough for logs and test snapshots. */
export const nextStamp = () => {
  clockCounter += 1;
  return `T${clockCounter}`;
};

export function logInteraction(
  state: LabChatState,
  kind: InteractionKind,
  detail: string,
): InteractionLogEntry[] {
  return [...state.interactions, { id: `i-${nextStamp()}`, kind, detail, at: nextStamp() }].slice(
    -INTERACTION_LIMIT,
  );
}

export function initialChatState(restoredSelections: SelectionMap = {}): LabChatState {
  return {
    messages: [],
    openTurnId: null,
    pendingDraft: null,
    committed: {},
    restoredSelections,
    interactions: [],
    appliedEventIds: [],
    scrollTick: 0,
  };
}

const initialValues = (controls: ControlDeclaration[]): Record<string, string[]> => {
  const values: Record<string, string[]> = {};
  for (const control of controls) {
    const declared = control.defaultValue;
    if (!declared) continue;
    // DatePicker declares defaultValue as a single string, ChoiceGroup as array.
    const list = Array.isArray(declared) ? declared : [declared];
    if (list.length > 0) values[control.id] = [...list];
  }
  return values;
};

const sanitizeValues = (
  control: ControlDeclaration | undefined,
  values: unknown,
): string[] | null => {
  if (!control || !Array.isArray(values)) return null;
  const declared = new Set((control.options ?? []).map((option) => option.value));
  const result: string[] = [];
  for (const raw of values) {
    if (typeof raw !== "string") return null;
    if (control.kind === "choice") {
      if (!declared.has(raw)) return null;
    } else if (!isDateInDeclaredRange(raw, control.min, control.max)) {
      // Restored/persisted dates are re-checked against the declaration:
      // a stale value outside min/max is rejected instead of leaking into a
      // draft, and the UI/restore/commit paths all share this one check.
      return null;
    }
    if (!result.includes(raw)) result.push(raw);
  }
  if (control.kind === "date" && result.length > 1) return null;
  // A single-select (radio) control accepts at most one value: restored or
  // manually engaged multi-values fall back to the declared default/empty, so
  // restore, manual input, staging and commit all share this rule.
  if (control.kind === "choice" && control.multiple !== true && result.length > 1) return null;
  return result;
};

const makeBlock = (instanceId: string, payload: unknown): LabBlock => {
  const base: LabBlock = {
    instanceId,
    status: "pending",
    payload,
    root: null,
    controls: [],
    values: {},
    errors: [],
    receivedAt: nextStamp(),
  };
  const result = validateBlockSpec(payload);
  if (!result.ok) {
    return { ...base, status: "error", errors: result.errors };
  }
  return {
    ...base,
    root: result.root,
    controls: result.controls,
    values: initialValues(result.controls),
  };
};

export const findBlock = (
  state: LabChatState,
  messageId: string,
  blockId: string,
): LabBlock | undefined => {
  const message = state.messages.find((item) => item.id === messageId);
  if (!message || message.role !== "assistant") return undefined;
  const segment = message.segments.find(
    (item): item is Extract<LabSegment, { kind: "block" }> =>
      item.kind === "block" && item.blockId === blockId,
  );
  return segment?.block;
};

const replaceBlock = (
  state: LabChatState,
  messageId: string,
  blockId: string,
  next: LabBlock,
): LabChatState => ({
  ...state,
  messages: state.messages.map((message) => {
    if (message.id !== messageId || message.role !== "assistant") return message;
    return {
      ...message,
      segments: message.segments.map((segment) =>
        segment.kind === "block" && segment.blockId === blockId
          ? { ...segment, block: next }
          : segment,
      ),
    };
  }),
});

const mergeRestoredValues = (
  block: LabBlock,
  state: LabChatState,
  messageId: string,
): LabBlock => {
  const restored = state.restoredSelections[messageId]?.[block.instanceId];
  if (!restored || block.status === "error") return block;
  const merged: Record<string, string[]> = { ...block.values };
  const controls = new Map(block.controls.map((control) => [control.id, control]));
  for (const [controlId, values] of Object.entries(restored)) {
    const sanitized = sanitizeValues(controls.get(controlId), values);
    if (sanitized) merged[controlId] = sanitized;
  }
  return { ...block, values: merged };
};

const appendAssistantText = (
  state: LabChatState,
  turnId: string,
  text: string,
): LabChatState => {
  const messageId = `a-${turnId}`;
  const existing = state.messages.find((message) => message.id === messageId);
  if (!existing) {
    return {
      ...state,
      openTurnId: turnId,
      messages: [
        ...state.messages,
        { id: messageId, role: "assistant", segments: [{ kind: "text", text }] },
      ],
    };
  }
  return {
    ...state,
    messages: state.messages.map((message) => {
      if (message.id !== messageId || message.role !== "assistant") return message;
      const last = message.segments[message.segments.length - 1];
      if (last && last.kind === "text") {
        return {
          ...message,
          segments: [
            ...message.segments.slice(0, -1),
            { kind: "text", text: last.text + text },
          ],
        };
      }
      return { ...message, segments: [...message.segments, { kind: "text", text }] };
    }),
  };
};

const appendBlock = (
  state: LabChatState,
  turnId: string,
  blockId: string,
  payload: unknown,
): LabChatState => {
  const messageId = `a-${turnId}`;
  const existingMessage = state.messages.find((message) => message.id === messageId);
  if (
    existingMessage &&
    existingMessage.role === "assistant" &&
    existingMessage.segments.some(
      (segment) => segment.kind === "block" && segment.blockId === blockId,
    )
  ) {
    return state;
  }
  const block = mergeRestoredValues(makeBlock(blockId, payload), state, messageId);
  if (!existingMessage) {
    return {
      ...state,
      openTurnId: turnId,
      messages: [
        ...state.messages,
        {
          id: messageId,
          role: "assistant",
          segments: [{ kind: "block", blockId, block }],
        },
      ],
    };
  }
  return {
    ...state,
    messages: state.messages.map((message) => {
      if (message.id !== messageId || message.role !== "assistant") return message;
      return { ...message, segments: [...message.segments, { kind: "block", blockId, block }] };
    }),
  };
};

const markBlockReady = (state: LabChatState, turnId: string, blockId: string): LabChatState => {
  const messageId = `a-${turnId}`;
  const block = findBlock(state, messageId, blockId);
  if (!block || block.status !== "pending" || !block.root) return state;
  return replaceBlock(state, messageId, blockId, { ...block, status: "ready" });
};

/**
 * Dedupe/order key for a stream event. A bare eventId is not unique across
 * answers: two turns may legitimately reuse "1". The identity is the
 * (kind, answer/turn, event) tuple, JSON-encoded so delimiters inside either
 * field cannot collide ("r:1","2" vs "r","1:2") and ignored events keep a
 * separate namespace from rendered ones.
 */
export const streamEventKey = (message: StreamMessage): string =>
  JSON.stringify(
    message.kind === "ignored"
      ? ["ignored", message.eventId]
      : ["msg", message.turnId, message.eventId],
  );

const applyStreamMessage = (state: LabChatState, message: StreamMessage): LabChatState => {
  const key = streamEventKey(message);
  if (state.appliedEventIds.includes(key)) return state;
  const appliedEventIds = [...state.appliedEventIds, key].slice(-EVENT_LEDGER_LIMIT);
  const withLedger: LabChatState = { ...state, appliedEventIds };
  switch (message.kind) {
    case "ignored":
      return withLedger;
    case "text":
      return { ...appendAssistantText(withLedger, message.turnId, message.text), scrollTick: state.scrollTick + 1 };
    case "block":
      return {
        ...appendBlock(withLedger, message.turnId, message.blockId, message.payload),
        scrollTick: state.scrollTick + 1,
      };
    case "block-ready":
      return {
        ...markBlockReady(withLedger, message.turnId, message.blockId),
        scrollTick: state.scrollTick + 1,
      };
    default:
      return withLedger;
  }
};

/**
 * Allocate the next snapshot id from the session's own committed keys. The
 * previous implementation used a module-level clock, so a page reload (fresh
 * module instance, old IDs restored) produced the same ID again and the new
 * commit overwrote the old snapshot. Deriving the suffix from the restored
 * keys keeps the sequence stable and collision-free without mutable state.
 */
const allocateSnapshotId = (state: LabChatState, draftId: string): string => {
  const prefix = `${draftId}#`;
  let next = 1;
  for (const id of Object.keys(state.committed)) {
    if (!id.startsWith(prefix)) continue;
    const suffix = Number.parseInt(id.slice(prefix.length), 10);
    if (Number.isFinite(suffix) && suffix >= next) next = suffix + 1;
  }
  let candidate = `${prefix}${next}`;
  while (Object.prototype.hasOwnProperty.call(state.committed, candidate)) {
    next += 1;
    candidate = `${prefix}${next}`;
  }
  return candidate;
};

const commitDraft = (state: LabChatState): LabChatState => {
  const draft = state.pendingDraft;
  if (!draft || draft.items.length === 0) return state;
  // Snapshot ids must be unique per commit: the same card can be committed
  // repeatedly, and earlier committed snapshots are immutable.
  const snapshot: CommittedDraft = {
    id: allocateSnapshotId(state, draft.id),
    items: draft.items.map((item) => ({ ...item })),
    note: draft.note.trim(),
    committedAt: nextStamp(),
  };
  const message: LabUserMessage = {
    id: `u-${snapshot.id}-${state.messages.length}`,
    role: "user",
    text: snapshot.note,
    chips: snapshot.items.map((item) => ({ ...item })),
    committedDraftId: snapshot.id,
  };
  return {
    ...state,
    pendingDraft: null,
    committed: { ...state.committed, [snapshot.id]: snapshot },
    messages: [...state.messages, message],
    interactions: logInteraction(
      state,
      "draft-commit",
      `提交草稿 ${snapshot.id}（${snapshot.items.length} 项）`,
    ),
    scrollTick: state.scrollTick + 1,
  };
};

export function labChatReducer(state: LabChatState, action: LabChatAction): LabChatState {
  switch (action.type) {
    case "chat/replay":
      return applyStreamMessage(state, action.message);

    case "chat/reset":
      return {
        ...initialChatState(),
        interactions: logInteraction(state, "reset", "重置本地模拟会话"),
      };

    case "block/engage": {
      const block = findBlock(state, action.messageId, action.blockId);
      if (!block || block.status !== "ready") return state;
      const control = block.controls.find((item) => item.id === action.controlId);
      const sanitized = sanitizeValues(control, action.values);
      if (!sanitized) return state;
      const previous = block.values[action.controlId] ?? [];
      if (
        previous.length === sanitized.length &&
        previous.every((value, index) => value === sanitized[index])
      ) {
        return state;
      }
      const next: LabBlock = {
        ...block,
        values: { ...block.values, [action.controlId]: sanitized },
      };
      const label = control?.label ?? action.controlId;
      return {
        ...replaceBlock(state, action.messageId, action.blockId, next),
        interactions: logInteraction(
          state,
          "block-engage",
          `${label} → ${sanitized.length > 0 ? sanitized.join("、") : "（清空）"}`,
        ),
      };
    }

    case "draft/stage": {
      const { messageId, blockId, action: actionName, sources } = action.request;
      const block = findBlock(state, messageId, blockId);
      if (!block || block.status !== "ready") return state;
      const button: ButtonNode = { type: "Button", label: "", action: actionName, sources };
      const controlIndex = new Map(block.controls.map((control) => [control.id, control]));
      const resolved = resolveActionItems(button, controlIndex, block.values);
      // Illegal actions (sources that are not declared controls) are refused.
      // A declared source with an empty current selection is a legal clear of
      // that source only: it removes this block's contribution and keeps the
      // other blocks plus the user's note.
      if (resolved.error) return state;
      const previous = state.pendingDraft;
      const previousContributions = previous?.contributions ?? [];
      const sameSource = previousContributions.some(
        (contribution) =>
          contribution.messageId === messageId && contribution.blockId === blockId,
      );
      const keptContributions = previousContributions.filter(
        (contribution) =>
          !(contribution.messageId === messageId && contribution.blockId === blockId),
      );
      // One block owns one contribution: re-staging it replaces that block's
      // items (so dropping a source does not resurrect it), while other blocks
      // keep their items and the user's note survives every merge.
      const contributions =
        resolved.items.length > 0
          ? [
              ...keptContributions,
              {
                messageId,
                blockId,
                items: resolved.items.map((item) => ({ ...item })),
              },
            ]
          : keptContributions;
      if (contributions.length === 0 && !previous) return state;
      const items = contributions.flatMap((contribution) => contribution.items);
      const itemFingerprint = items
        .map((item) => `${item.controlId}=${item.value}`)
        .join("&");
      const draft: PendingDraft = {
        id: previous?.id ?? `${messageId}::${blockId}::${sources.join("+")}`,
        sourceMessageId: messageId,
        blockId,
        action: actionName,
        sources,
        items,
        contributions,
        itemFingerprint,
        note: previous?.note ?? "",
      };
      return {
        ...state,
        pendingDraft: draft,
        interactions: logInteraction(
          state,
          "draft-stage",
          resolved.items.length === 0
            ? "清空草稿来源：当前选择为空"
            : sameSource
              ? `更新草稿来源：${resolved.items.length} 项`
              : `汇入草稿：${resolved.items.length} 项`,
        ),
      };
    }

    case "draft/removeItem": {
      const draft = state.pendingDraft;
      if (!draft || action.index < 0 || action.index >= draft.items.length) return state;
      const removed = draft.items[action.index];
      const contributions: DraftContribution[] = [];
      let cursor = 0;
      for (const contribution of draft.contributions) {
        const items = contribution.items.filter((_, itemIndex) => {
          const globalIndex = cursor + itemIndex;
          return globalIndex !== action.index;
        });
        cursor += contribution.items.length;
        if (items.length > 0) contributions.push({ ...contribution, items });
      }
      const items = contributions.flatMap((contribution) => contribution.items);
      return {
        ...state,
        pendingDraft: { ...draft, items, contributions },
        interactions: logInteraction(state, "draft-remove", `移除草稿项：${removed?.label ?? ""}`),
      };
    }

    case "draft/setNote": {
      const draft = state.pendingDraft;
      if (!draft) return state;
      const note = action.note.slice(0, DRAFT_NOTE_LIMIT);
      if (note === draft.note) return state;
      return {
        ...state,
        pendingDraft: { ...draft, note },
        interactions: logInteraction(
          state,
          "draft-note",
          note.trim() ? "补充草稿备注" : "清空草稿备注",
        ),
      };
    }

    case "draft/clear": {
      if (!state.pendingDraft) return state;
      return {
        ...state,
        pendingDraft: null,
        interactions: logInteraction(state, "draft-clear", "清空未提交草稿"),
      };
    }

    case "draft/commit":
      return commitDraft(state);

    default:
      return state;
  }
}
