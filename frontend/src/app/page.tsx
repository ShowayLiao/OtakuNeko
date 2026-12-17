"use client";

import ChatPage from "@/components/chat/index";
import ChatHeader from "@/components/header/ChatHeader";
import "@/components/chat/chat-surface.css";

export default function Home() {
  return (
    <>
      <ChatHeader />
      <ChatPage />
    </>
  );
}

