"use client";

import Image from "next/image";
import { Header } from "./Header";
import { CostSourceBadge } from "@/components/chat/ChatDisclosure";
import { useAppTheme } from "@/components/providers/LobeProvider";
import { useChatNavigation } from "@/features/ChatNavigation";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";

export default function ChatHeader() {
  const { primaryColor } = useAppTheme();
  const { openHistory, createNewChat } = useChatNavigation();
  const authStatus = useAuthStore((s) => s.status);
  const selectedProvider = useChatModelStore((s) => s.selection?.provider ?? "");

  return (
    <Header
      leftArea={
        <div className="flex items-center gap-3">
          <Image
            src="/Icon.png"
            alt="OtakuNeko Logo"
            width={32}
            height={32}
            className="hidden h-8 w-8 object-contain md:block"
          />
          <span
            className="text-lg font-bold font-sans tracking-tight md:text-xl"
            style={{ color: primaryColor }}
          >
            OtakuNeko
          </span>
          {authStatus === "authenticated" && (
            <CostSourceBadge selectedProvider={selectedProvider} />
          )}
        </div>
      }
      onOpenChatHistory={openHistory}
      onCreateNewChat={createNewChat}
    />
  );
}
