"use client";

import { useAuthStore } from "@/stores/useAuthStore";
import { Header } from "./Header";
import { NekoMascot, NekoWordmark } from "@/components/brand";
import { useChatNavigation } from "@/features/ChatNavigation";

export default function ChatHeader() {
  const signedIn = useAuthStore(state => Boolean(state.user));
  const { openHistory, createNewChat } = useChatNavigation();

  return (
    <Header
      leftArea={
        <div className="flex items-center gap-2.5">
          <span className="hidden md:inline-flex">
            <NekoMascot action="tilt" play="still" size={28} decorative />
          </span>
          <NekoWordmark height={22} play="loop" label="NekoMeow" />
        </div>
      }
      onOpenChatHistory={openHistory}
      onCreateNewChat={signedIn ? createNewChat : undefined}
    />
  );
}
