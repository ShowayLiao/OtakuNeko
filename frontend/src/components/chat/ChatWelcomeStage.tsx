"use client";

import { useState } from "react";
import { ArrowUpRight } from "lucide-react";
import {
  NekoMascot,
  NekoWordmark,
  type NekoActionAlias,
} from "@/components/brand";
import styles from "./ChatWelcomeStage.module.css";

interface ChatWelcomeStageProps {
  onLogin?: () => void;
  expired?: boolean;
  isCloud?: boolean;
  /** Prefill the Composer with the interactive-card prompt (never sends). */
  onComposeGenuiDraft?: () => void;
  /** Prefill the Composer with a starter prompt (never sends). */
  onPrefillDraft?: (text: string) => void;
}

interface WelcomeMood {
  action: NekoActionAlias;
  label: string;
}

const WELCOME_MOODS: readonly WelcomeMood[] = [
  { action: "wave", label: "招手打招呼" },
  { action: "tilt", label: "好奇歪头" },
  { action: "peek", label: "偷偷探头" },
  { action: "paws", label: "乖巧趴趴" },
  { action: "star", label: "怀抱星星" },
  { action: "wink", label: "俏皮眨眼" },
];

interface StarterPromptCard {
  id: string;
  action: NekoActionAlias;
  title: string;
  description: string;
  badge?: string;
  featured?: boolean;
  testId?: string;
  kind: "genui" | "prefill";
  prompt?: string;
}

const STARTER_CARDS: readonly StarterPromptCard[] = [
  {
    id: "genui",
    action: "ask",
    title: "用交互卡片回答",
    description: "选题材与观影日期，让 NekoMeow 一步步帮你挑",
    badge: "交互筛选",
    featured: true,
    testId: "genui-compose-draft",
    kind: "genui",
  },
  {
    id: "lookup",
    action: "lookup",
    title: "作品与口碑检索",
    description: "查近期高分新作、制作阵容或相似风格推荐",
    kind: "prefill",
    prompt: "帮我找几部近期口碑不错、适合放松的作品推荐",
  },
  {
    id: "watch",
    action: "watch",
    title: "整理我的进度",
    description: "查看进行中的收藏记录，决定下一部先体验什么",
    kind: "prefill",
    prompt: "看看我最近收藏了哪些进行中的作品，帮我整理下接下来优先体验哪部",
  },
  {
    id: "schedule",
    action: "schedule",
    title: "本周更新与排期",
    description: "梳理本周更新时刻表，安排轻松的娱乐节奏",
    kind: "prefill",
    prompt: "帮我查一下本周的作品更新安排，做一份轻松的娱乐计划",
  },
];

function FourPointStar({ className }: { className: string }) {
  return (
    <svg
      viewBox="-36 -36 72 72"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      <path
        fill="currentColor"
        d="M-3 -26Q0 -34 3 -26C7 -12 12 -7 25 -3Q33 0 25 3C12 7 7 12 3 26Q0 34 -3 26C-7 12 -12 7 -25 3Q-33 0 -25 -3C-12 -7 -7 -12 -3 -26Z"
      />
    </svg>
  );
}

export default function ChatWelcomeStage({
  onLogin, expired, isCloud,
  onComposeGenuiDraft,
  onPrefillDraft,
}: ChatWelcomeStageProps) {
  const [moodIndex, setMoodIndex] = useState(0);
  const [activeCardId, setActiveCardId] = useState<string | null>(null);

  const mood = WELCOME_MOODS[moodIndex] ?? WELCOME_MOODS[0]!;
  const visibleCards = STARTER_CARDS.filter((card) =>
    card.kind === "genui" ? Boolean(onComposeGenuiDraft) : Boolean(onPrefillDraft),
  );

  const handleCycleMood = () => {
    setMoodIndex((current) => (current + 1) % WELCOME_MOODS.length);
  };

  const handleCardClick = (card: StarterPromptCard) => {
    if (card.kind === "genui") {
      onComposeGenuiDraft?.();
      return;
    }
    if (card.prompt) {
      onPrefillDraft?.(card.prompt);
    }
  };

  return (
    <section
      className={styles.stage}
      data-testid="chat-welcome-stage"
      aria-label="新对话欢迎区"
    >
      <div className={styles.ambient} aria-hidden="true">
        <div className={styles.ambientGlow} />
        <div className={styles.ambientGrid} />
      </div>

      <div className={styles.hero}>
        <div className={styles.mascotCluster}>
          <div className={styles.mascotHalo} aria-hidden="true" />
          <FourPointStar className={`${styles.sparkle} ${styles.sparklePrimary}`} />
          <FourPointStar className={`${styles.sparkle} ${styles.sparkleSecondary}`} />
          <FourPointStar className={`${styles.sparkle} ${styles.sparkleAccent}`} />
          <button
            type="button"
            className={styles.mascotButton}
            onClick={handleCycleMood}
            data-testid="welcome-hero-mascot"
            aria-label={`NekoMeow 正在${mood.label}，点击换个姿势`}
            title={`当前：${mood.label}（点击换个姿势）`}
          >
            <span className={styles.mascotTile}>
              <NekoMascot action={mood.action} play="loop" size={84} decorative />
            </span>
          </button>
        </div>

        <NekoWordmark
          height={32}
          variant="chase"
          play="loop"
          label="NekoMeow"
          className={styles.wordmark}
        />

        <h2 className={styles.heading}>今天想聊点什么作品？</h2>
        <p className={styles.subtitle}>
          {onLogin ? "找作品推荐、记收藏进度，或是排个本周计划" :
            "找作品推荐、记收藏进度、排本周日程，或让 NekoMeow 用交互卡片一步步帮你挑"}
        </p>
      </div>

      {onLogin ? (
        <button type="button" className={[styles.card, styles.cardFeatured, styles.loginCard].join(" ")}
          onClick={onLogin}
          onMouseEnter={() => setActiveCardId("login")}
          onMouseLeave={() => setActiveCardId(null)}
          onFocus={() => setActiveCardId("login")}
          onBlur={() => setActiveCardId(null)}>
          <NekoMascot action="letter" play={activeCardId === "login" ? "loop" : "still"} size={42} decorative />
          <span className={styles.cardBody}>
            <span className={styles.cardTitle}>
              {expired ? "登录已过期" : isCloud ? "登录 NekoMeow 开始聊天" : "用本机账户开始聊天"}
            </span>
            <span className={styles.cardDesc}>保存会话，随时查看你的收藏与进度</span>
          </span>
          <span className={styles.loginAction}>{expired ? "重新登录" : "去登录"} →</span>
        </button>
      ) : visibleCards.length > 0 ? (
        <>
          <div
            className={`${styles.cardGrid} ${
              visibleCards.length === 1 ? styles.cardGridSingle : ""
            }`}
          >
            {visibleCards.map((card) => {
              const isCardActive = activeCardId === card.id;
              return (
                <button
                  key={card.id}
                  type="button"
                  data-testid={card.testId ?? `welcome-starter-${card.id}`}
                  className={`${styles.card} ${card.featured ? styles.cardFeatured : ""}`}
                  onClick={() => handleCardClick(card)}
                  onMouseEnter={() => setActiveCardId(card.id)}
                  onMouseLeave={() =>
                    setActiveCardId((current) => (current === card.id ? null : current))
                  }
                  onFocus={() => setActiveCardId(card.id)}
                  onBlur={() =>
                    setActiveCardId((current) => (current === card.id ? null : current))
                  }
                >
                  <span className={styles.cardMascotWrap}>
                    <NekoMascot
                      action={card.action}
                      play={isCardActive ? "loop" : "still"}
                      size={42}
                      decorative
                    />
                  </span>
                  <span className={styles.cardBody}>
                    <span className={styles.cardTitleRow}>
                      <span className={styles.cardTitle}>{card.title}</span>
                      {card.badge ? (
                        <span className={styles.cardBadge}>{card.badge}</span>
                      ) : null}
                    </span>
                    <span className={styles.cardDesc}>{card.description}</span>
                  </span>
                  <ArrowUpRight
                    size={16}
                    aria-hidden="true"
                    className={styles.cardArrow}
                  />
                </button>
              );
            })}
          </div>

          <p className={styles.composerHint}>
            <span className={styles.composerHintDot} aria-hidden="true" />
            点击卡片将示例预填到下方输入框，确认后再发送
          </p>
        </>
      ) : null}
    </section>
  );
}
