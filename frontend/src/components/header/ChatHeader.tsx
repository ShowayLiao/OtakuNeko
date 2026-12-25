"use client";

import { useAuthStore } from "@/stores/useAuthStore";
import { Header } from "./Header";
import { NekoMascot, NekoWordmark } from "@/components/brand";
import { CostSourceBadge } from "@/components/chat/ChatDisclosure";
import { useChatNavigation } from "@/features/ChatNavigation";
import { useChatModelStore } from "@/store/useChatModelStore";

export default function ChatHeader() {
  const signedIn = useAuthStore(state => Boolean(state.user));
  const identityMode = useAuthStore(state => state.identityMode);
  const hideGuestChrome = identityMode === "server_multi_user" && !signedIn;
  const { openHistory, createNewChat } = useChatNavigation();
  const authStatus = useAuthStore((s) => s.status);
  const selectedProvider = useChatModelStore((s) => s.selection?.provider ?? "");

  return (
    <Header
      hideNavigation={hideGuestChrome}
      leftArea={
        <div className="flex items-center gap-2.5">
          <span className="hidden md:inline-flex">
            <NekoMascot action="tilt" play="still" size={28} decorative />
          </span>
          <NekoWordmark height={22} play="loop" label="NekoMeow" />
          {authStatus === "authenticated" && (
            <CostSourceBadge selectedProvider={selectedProvider} />
          )}
        </div>
      }
      onOpenChatHistory={hideGuestChrome ? undefined : openHistory}
      onCreateNewChat={signedIn ? createNewChat : undefined}
    />
  );
}
