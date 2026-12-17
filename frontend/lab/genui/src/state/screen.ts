/**
 * Screen-level state: the chat reducer plus lab-only chrome (theme, viewport,
 * zoomed card, session switching). Kept separate so the chat reducer stays a
 * pure, easily-testable state machine.
 */

import type { Theme, ViewportMode } from "../spec/schema";
import {
  findBlock,
  initialChatState,
  labChatReducer,
  logInteraction,
  type LabChatAction,
  type LabChatState,
  type SelectionMap,
} from "./reducer";

export interface LabScreenState {
  sessionId: string;
  theme: Theme;
  viewport: ViewportMode;
  /** The card opened in the shared-state zoom modal. */
  zoomedBlock: { messageId: string; blockId: string } | null;
  chat: LabChatState;
}

export type LabScreenAction =
  | LabChatAction
  | { type: "theme/set"; theme: Theme }
  | { type: "viewport/set"; viewport: ViewportMode }
  | { type: "zoom/open"; messageId: string; blockId: string }
  | { type: "zoom/close" }
  | { type: "screen/replace"; screen: LabScreenState };

export interface ScreenSeed {
  sessionId: string;
  theme: Theme;
  restoredSelections?: SelectionMap;
  restoredCommitted?: LabChatState["committed"];
}

export function createScreen(seed: ScreenSeed): LabScreenState {
  return {
    sessionId: seed.sessionId,
    theme: seed.theme,
    viewport: "desktop",
    zoomedBlock: null,
    chat: {
      ...initialChatState(seed.restoredSelections ?? {}),
      committed: seed.restoredCommitted ?? {},
    },
  };
}

export function labScreenReducer(state: LabScreenState, action: LabScreenAction): LabScreenState {
  switch (action.type) {
    case "theme/set":
      return { ...state, theme: action.theme };
    case "viewport/set":
      return { ...state, viewport: action.viewport };
    case "zoom/open": {
      const block = findBlock(state.chat, action.messageId, action.blockId);
      if (!block || block.status !== "ready") return state;
      return {
        ...state,
        zoomedBlock: { messageId: action.messageId, blockId: action.blockId },
        chat: {
          ...state.chat,
          interactions: logInteraction(
            state.chat,
            "zoom-open",
            `放大卡片 ${action.blockId}（与卡片共享同一选择状态）`,
          ),
        },
      };
    }
    case "zoom/close":
      return {
        ...state,
        zoomedBlock: null,
        chat: {
          ...state.chat,
          interactions: logInteraction(state.chat, "zoom-close", "收起放大卡片"),
        },
      };
    case "screen/replace":
      return action.screen;
    default:
      return { ...state, chat: labChatReducer(state.chat, action) };
  }
}
