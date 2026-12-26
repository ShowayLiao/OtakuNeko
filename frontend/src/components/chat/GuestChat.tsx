"use client";

import { useState } from "react";
import { Button, Drawer, Input } from "antd";
import { ArrowRight, ArrowUp, Plus, Search } from "lucide-react";
import { NekoMascot } from "@/components/brand";
import LoginModal from "@/components/Modal/LoginModal";
import { useChatNavigation } from "@/features/ChatNavigation";
import { useAuthStore } from "@/stores/useAuthStore";
import ChatWelcomeStage from "./ChatWelcomeStage";
import styles from "./Composer.module.css";

export default function GuestChat({ expired, text, onChange }: {
  expired: boolean;
  text: string;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const identityMode = useAuthStore((state) => state.identityMode);
  const isCloud = identityMode === "server_multi_user";
  const { isHistoryOpen, closeHistory } = useChatNavigation();
  const login = () => {
    if (isHistoryOpen) closeHistory();
    setOpen(true);
  };

  const history = (
    <div className="h-full bg-[var(--surface-navigation)] p-5">
      <h3 className="font-semibold">会话</h3>
      <div className="mt-16 flex flex-col items-center gap-2 text-sm">
        <NekoMascot action="sleep" play="loop" size={54} decorative />
        <strong className="mt-2">登录后查看历史会话</strong>
        <span className="text-xs text-[var(--ds-text-secondary)]">随时接着上次的话题聊</span>
        <Button type="link" onClick={login}>登录 <ArrowRight size={14} /></Button>
      </div>
    </div>
  );

  return (
    <div className="chat-page relative flex min-h-0 w-full flex-1 overflow-hidden">
      {!isCloud && (
        <>
          <aside className="chat-sidebar-surface hidden w-60 shrink-0 md:block">{history}</aside>
          <Drawer aria-label="会话历史" placement="left" open={isHistoryOpen} onClose={closeHistory}
            size={320} styles={{ body: { padding: 0 } }}>{history}</Drawer>
        </>
      )}
      <div className="chat-canvas flex min-w-0 flex-1 flex-col">
        <div className="flex-1 overflow-x-hidden overflow-y-auto px-3 pt-4 pb-8 sm:px-4">
          <div className="chat-reading-column flex min-h-full flex-col justify-center">
            <ChatWelcomeStage onLogin={login} expired={expired} isCloud={isCloud} />
          </div>
        </div>
        <div className={styles.composer} data-testid="chat-composer">
          <div className={styles.card}>
            <Input.TextArea aria-label="消息内容" variant="borderless" className={styles.textarea}
              value={text} autoSize={{ minRows: 1, maxRows: 6 }}
              placeholder="先写下想问的，登录后再发送…"
              onChange={event => onChange(event.target.value)}
              onPressEnter={event => {
                if (event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
                event.preventDefault();
                if (text.trim()) login();
              }} />
            <div className={styles.toolbarRow}>
              <div className={styles.tools}>
                <Button type="text" aria-label="添加内容或工具" icon={<Plus size={18} />} onClick={login} />
                <Button type="text" icon={<Search size={15} />} onClick={login}>搜索作品</Button>
              </div>
              <div className={styles.controls}>
                <Button type="primary" shape="circle" aria-label="Send" title="登录后发送"
                  icon={<ArrowUp size={18} />} onClick={login} />
              </div>
            </div>
          </div>
        </div>
      </div>
      <LoginModal isOpen={open} onClose={() => setOpen(false)}
        onLoginSuccess={(signedInUser) => void useAuthStore.getState().refreshAfterSignIn(signedInUser)} />
    </div>
  );
}
