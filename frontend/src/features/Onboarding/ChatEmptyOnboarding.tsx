"use client";

import { Button } from "antd";
import { Compass, Sparkles } from "lucide-react";

import {
  ChatDisclosureInlineCard,
  type useChatDisclosure,
} from "@/components/chat/ChatDisclosure";
import { useOnboardingStore } from "./useOnboardingStore";
import styles from "./Onboarding.module.css";

/**
 * S6 — 聊天空态破冰与前置透明说明：
 * - 带入用户刚收藏的真实作品名生成 3 个可点击提问（点击只填入草稿，不自动发送）；
 * - 内嵌温和版费用与保留期说明卡，确认后折叠为微徽标，消除突兀拦截感。
 */
export function ChatEmptyOnboarding({
  selectedProvider,
  disclosure,
  onPrefillPrompt,
}: {
  selectedProvider: string;
  disclosure: ReturnType<typeof useChatDisclosure>;
  onPrefillPrompt: (text: string) => void;
}) {
  const firstItemTitle = useOnboardingStore((s) => s.completion.firstItemTitle);
  const started = useOnboardingStore((s) => s.started);

  const prompts = firstItemTitle
    ? [
        `帮我看看这周的追番计划合不合理？`,
        `推荐 3 部和《${firstItemTitle}》同风格的作品`,
        `总结一下我现在的收藏清单`,
      ]
    : [
        `帮我推荐几部适合周末补完的高口碑动画`,
        `怎么用 OtakuNeko 管理我的每周追番计划？`,
        `帮我挑一部轻松下饭的近期新番`,
      ];

  return (
    <div className={styles.chatEmptyGuide} data-testid="chat-empty-onboarding">
      <span className={styles.chatEmptyIcon} aria-hidden="true">
        {started ? <Compass size={22} /> : <Sparkles size={22} />}
      </span>

      <div>
        <h2 className={styles.chatEmptyTitle}>准备好和 OtakuNeko 聊番了吗？</h2>
        <p className={styles.chatEmptyDesc}>
          {firstItemTitle
            ? `我可以读取你的收藏（如《${firstItemTitle}》）和周计划，帮你选番排期。`
            : "我可以结合你的收藏与周计划，帮你推荐作品、整理追番节奏。"}
        </p>
      </div>

      <div className={styles.promptGrid}>
        {prompts.map((prompt) => (
          <button
            key={prompt}
            type="button"
            className={styles.promptChip}
            onClick={() => onPrefillPrompt(prompt)}
          >
            {prompt}
          </button>
        ))}
      </div>

      {disclosure.needsAck && !disclosure.promptVisible && (
        <div className="w-full max-w-[560px] text-left">
          <ChatDisclosureInlineCard
            capabilities={disclosure.capabilities}
            selectedProvider={selectedProvider}
            onAcknowledge={() => void disclosure.acknowledge()}
          />
        </div>
      )}

      {!disclosure.capabilities && (
        <Button
          size="small"
          type="text"
          style={{ color: "var(--ds-text-tertiary)" }}
          onClick={() => useOnboardingStore.getState().openFromMenu()}
        >
          查看新手任务清单
        </Button>
      )}
    </div>
  );
}
