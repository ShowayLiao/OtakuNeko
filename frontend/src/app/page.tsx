"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { useAuthStore } from "@/stores/useAuthStore";
import GuestChat from "@/components/chat/GuestChat";
import { OfflineBanner } from "@/components/ui/OfflineBanner";
import ChatHeader from "@/components/header/ChatHeader";
import "@/components/chat/chat-surface.css";

// Defer the full chat workspace (and its Markdown/Shiki/KaTeX/RichParts stack)
// until a signed-in user actually enters chat, keeping guest cold loads light.
const ChatPage = dynamic(() => import("@/components/chat/index"), {
  ssr: false,
  loading: () => <div className="flex-1" aria-busy="true" />,
});

export default function Home() {
  const status = useAuthStore(state => state.status);
  const user = useAuthStore(state => state.user);
  const epoch = useAuthStore(state => state.identityEpoch);
  const [draft, setDraft] = useState("");
  // Only the current guest's text crosses a successful sign-in, never account history.
  useEffect(() => useAuthStore.subscribe((next, previous) => {
    if (previous.user && next.identityEpoch !== previous.identityEpoch) setDraft("");
  }), []);

  return (
    <>
      <ChatHeader />
      <OfflineBanner flush />
      {user ? (
        <ChatPage key={epoch} initialEpoch={epoch} guestDraft={draft} />
      ) : status === "unauthenticated" || status === "expired" ? (
        <GuestChat expired={status === "expired"} text={draft} onChange={setDraft} />
      ) : status === "error" ? (
        <button className="m-auto" onClick={() => void useAuthStore.getState().refresh()}>
          无法确认登录状态，点击重试
        </button>
      ) : <div className="flex-1" aria-busy="true" />}
    </>
  );
}

