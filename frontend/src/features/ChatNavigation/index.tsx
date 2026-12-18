"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

type ChatNavigationContextValue = {
  isHistoryOpen: boolean;
  openHistory: (trigger: HTMLButtonElement) => void;
  closeHistory: () => void;
  restoreHistoryFocus: () => void;
  registerNewChatAction: (action: (() => void) | null) => void;
  createNewChat: () => void;
  /** Register the Chat page's "open this Session" entry point. */
  registerOpenSession: (action: ((sessionId: string) => void) | null) => void;
  /**
   * Open a Session from outside the Chat page. Returns false when no Chat page
   * is mounted, so the caller can route to it instead.
   */
  openSession: (sessionId: string) => boolean;
};

const ChatNavigationContext = createContext<ChatNavigationContextValue | null>(
  null,
);

export function ChatNavigationProvider({ children }: { children: ReactNode }) {
  const [isHistoryOpen, setIsHistoryOpen] = useState(false);
  const historyTriggerRef = useRef<HTMLButtonElement | null>(null);
  const newChatActionRef = useRef<(() => void) | null>(null);
  const openSessionActionRef = useRef<((sessionId: string) => void) | null>(
    null,
  );
  const openHistory = useCallback((trigger: HTMLButtonElement) => {
    historyTriggerRef.current = trigger;
    setIsHistoryOpen(true);
  }, []);
  const restoreHistoryFocus = useCallback(() => {
    historyTriggerRef.current?.focus();
  }, []);
  const closeHistory = useCallback(() => {
    setIsHistoryOpen(false);
    window.requestAnimationFrame(restoreHistoryFocus);
  }, [restoreHistoryFocus]);
  const registerNewChatAction = useCallback((action: (() => void) | null) => {
    newChatActionRef.current = action;
  }, []);
  const createNewChat = useCallback(() => {
    closeHistory();
    newChatActionRef.current?.();
  }, [closeHistory]);
  const registerOpenSession = useCallback(
    (action: ((sessionId: string) => void) | null) => {
      openSessionActionRef.current = action;
    },
    [],
  );
  const openSession = useCallback((sessionId: string) => {
    const action = openSessionActionRef.current;
    if (!action) return false;
    action(sessionId);
    return true;
  }, []);

  const value = useMemo(
    () => ({
      isHistoryOpen,
      openHistory,
      closeHistory,
      restoreHistoryFocus,
      registerNewChatAction,
      createNewChat,
      registerOpenSession,
      openSession,
    }),
    [
      closeHistory,
      createNewChat,
      isHistoryOpen,
      openHistory,
      openSession,
      registerOpenSession,
      restoreHistoryFocus,
      registerNewChatAction,
    ],
  );

  return (
    <ChatNavigationContext.Provider value={value}>
      {children}
    </ChatNavigationContext.Provider>
  );
}

export function useChatNavigation() {
  const context = useContext(ChatNavigationContext);
  if (!context)
    throw new Error(
      "useChatNavigation must be used within ChatNavigationProvider",
    );
  return context;
}
