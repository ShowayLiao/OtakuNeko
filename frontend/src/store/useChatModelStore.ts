"use client";

import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

export interface ChatModelSelection {
  modelId: string;
  provider: string;
}

export type ReasoningSelection = "off" | "auto" | "low" | "high" | "max";

export type ReasoningStatus = "unknown" | "loading" | "ready" | "unsupported";

interface ChatModelState {
  selection: ChatModelSelection | null;
  reasoning: ReasoningSelection;
  reasoningSelections: ReasoningSelection[];
  reasoningStatus: ReasoningStatus;
  setSelection: (modelId: string, provider: string) => void;
  setReasoning: (reasoning: ReasoningSelection) => void;
  setReasoningCapabilities: (
    selections: ReasoningSelection[],
    status: ReasoningStatus,
  ) => void;
}

/**
 * Shared chat model selection. The chat composer owns the choice; the
 * provider settings dialog uses the same selection for its connection check so
 * it always tests the model the user is about to chat with.
 *
 * The reasoning effort belongs to the next Run only: the chat composer reads it
 * when accepting a Run and the store persists it locally so a reload keeps the
 * user's last choice.
 */
export const useChatModelStore = create<ChatModelState>()(
  persist(
    (set) => ({
      selection: null,
      reasoning: "auto",
      reasoningSelections: [],
      reasoningStatus: "unknown",
      setSelection: (modelId, provider) => {
        const model = modelId.trim();
        const providerId = provider.trim();
        if (!model || !providerId) return;
        set({ selection: { modelId: model, provider: providerId } });
      },
      setReasoning: (reasoning) => set({ reasoning }),
      setReasoningCapabilities: (selections, status) =>
        set({ reasoningSelections: selections, reasoningStatus: status }),
    }),
    {
      name: "otakuneko-chat-model",
      version: 1,
      storage: createJSONStorage(() => localStorage),
      partialize: (state) => ({
        selection: state.selection,
        reasoning: state.reasoning,
      }),
    },
  ),
);
