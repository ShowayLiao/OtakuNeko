"use client";

import Image from "next/image";
import { Header } from "./Header";
import { useAppTheme } from "@/components/providers/LobeProvider";
import { useChatNavigation } from "@/features/ChatNavigation";

export default function ChatHeader() {
  const { primaryColor } = useAppTheme();
  const { openHistory, createNewChat } = useChatNavigation();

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
        </div>
      }
      onOpenChatHistory={openHistory}
      onCreateNewChat={createNewChat}
    />
  );
}
