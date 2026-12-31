"use client";

import { Button } from "antd";
import { ArrowRight, CheckCircle2, Compass, Info, Sparkles } from "lucide-react";
import { useRouter } from "next/navigation";

import { useApiStore } from "@/store/useApiStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import styles from "./Onboarding.module.css";
import {
  GUIDE_EVENTS,
  hasLocalByokConfigured,
  useOnboardingStore,
} from "./useOnboardingStore";

export type ContextBannerSlot =
  | "collections"
  | "find-works-query"
  | "find-works-results"
  | "bangumi-sources"
  | "bangumi-account"
  | "weekly-plan"
  | "plan-picker-pick"
  | "plan-picker-confirm"
  | "models"
  | "provider-detail"
  | "tmdb";

const EXAMPLE_TITLES = ["葬送的芙莉莲", "孤独摇滚！", "迷宫饭"] as const;

function useGuideActive(): boolean {
  const loaded = useOnboardingStore((s) => s.loaded);
  const started = useOnboardingStore((s) => s.started);
  const forcedOpen = useOnboardingStore((s) => s.forcedOpen);
  return loaded && (started || forcedOpen);
}

/**
 * C. 声明式页内语境引导条：
 * - 固定挂载在目标页头下方或弹窗顶部，不漂浮、不遮挡正文；
 * - 无硬编码蓝色，100% 消费 --ds-* 语义令牌。
 */
export function OnboardingContextBanner({ slot }: { slot: ContextBannerSlot }) {
  const active = useGuideActive();
  if (!active) return null;
  return <ActiveContextBanner slot={slot} />;
}

function ActiveContextBanner({ slot }: { slot: ContextBannerSlot }) {
  const router = useRouter();
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);
  const apiConfig = useApiStore((s) => s.config);
  void apiConfig;

  const onboarding = useOnboardingStore((s) => s.onboarding);
  const completion = useOnboardingStore((s) => s.completion);
  const activeSubflow = useOnboardingStore((s) => s.activeSubflow);
  const celebration = useOnboardingStore((s) => s.celebration);
  const skipStep = useOnboardingStore((s) => s.skipStep);
  const setActiveSubflow = useOnboardingStore((s) => s.setActiveSubflow);
  const setCelebration = useOnboardingStore((s) => s.setCelebration);

  const bangumiAvailable = Boolean(capabilities?.bangumi_sync.available);
  const trialAvailable = Boolean(
    capabilities?.trial_model.available && !capabilities.trial_model.paused,
  );
  const trialPaused = Boolean(
    capabilities?.trial_model.available && capabilities.trial_model.paused,
  );
  const isCloud = capabilities?.deployment_mode === "server_multi_user";
  const byokReady = hasLocalByokConfigured();
  const modelReady = completion.hasModelConfigured || byokReady;

  // ---- Step 1: 收藏页 ----
  if (slot === "collections") {
    if (celebration?.step === "library") {
      return (
        <div
          className={`${styles.contextBanner} ${styles.contextBannerSuccess}`}
          role="status"
          data-testid="guide-banner-collections-done"
        >
          <div className={styles.contextBannerMain}>
            <CheckCircle2 size={18} className={styles.contextBannerIcon} aria-hidden="true" />
            <div className={styles.contextBannerCopy}>
              <div className={styles.contextBannerTitle}>{celebration.title}</div>
              <p className={styles.contextBannerText}>{celebration.description}</p>
            </div>
          </div>
          <div className={styles.contextBannerActions}>
            <Button size="small" type="text" onClick={() => setCelebration(null)}>
              留在收藏页
            </Button>
            <Button
              size="small"
              type="primary"
              onClick={() => {
                setCelebration(null);
                router.push("/Timetable");
              }}
            >
              继续：排进周计划 <ArrowRight size={13} />
            </Button>
          </div>
        </div>
      );
    }
    if (completion.hasLibraryItem || onboarding.skipped_steps.includes("library")) {
      return null;
    }
    return (
      <div className={styles.contextBanner} role="region" aria-label="新手引导：添加作品">
        <div className={styles.contextBannerMain}>
          <Compass size={17} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>
              <span className={styles.contextStepTag}>1 / 3</span>
              添加第一部想看的作品
            </div>
            <p className={styles.contextBannerText}>
              {bangumiAvailable
                ? "点击「添加作品」搜索片名，或从 Bangumi 预览导入已有收藏（不回写 Bangumi）。"
                : "点击「添加作品」打开搜索窗口，收藏你的第一部作品。"}
            </p>
          </div>
        </div>
        <div className={styles.contextBannerActions}>
          <Button size="small" type="text" onClick={() => void skipStep("library")}>
            跳过
          </Button>
          {bangumiAvailable && (
            <Button
              size="small"
              onClick={() => {
                setActiveSubflow("bangumi");
                router.push("/console/settings/data-sources");
              }}
            >
              授权 Bangumi 预览导入
            </Button>
          )}
          <Button
            size="small"
            type="primary"
            onClick={() => window.dispatchEvent(new Event(GUIDE_EVENTS.OPEN_ADD_WORK))}
          >
            立即添加作品
          </Button>
        </div>
      </div>
    );
  }

  // ---- Step 1 弹窗内：搜索与结果 ----
  if (slot === "find-works-query") {
    if (completion.hasLibraryItem) return null;
    return (
      <div className={`${styles.contextBanner} ${styles.contextBannerCompact}`} role="status">
        <div className={styles.contextBannerMain}>
          <Compass size={15} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>选好数据源，输入片名并按回车</div>
            <div className={styles.chipRow}>
              <span style={{ fontSize: 12, color: "var(--ds-text-secondary)" }}>快捷填入：</span>
              {EXAMPLE_TITLES.map((title) => (
                <button
                  key={title}
                  type="button"
                  className={styles.exampleChip}
                  onClick={() =>
                    window.dispatchEvent(
                      new CustomEvent(GUIDE_EVENTS.FILL_SEARCH_QUERY, { detail: title }),
                    )
                  }
                >
                  {title}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (slot === "find-works-results") {
    if (completion.hasLibraryItem) return null;
    return (
      <div className={`${styles.contextBanner} ${styles.contextBannerCompact}`} role="status">
        <div className={styles.contextBannerMain}>
          <Sparkles size={15} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>找到啦！点「加入收藏」完成第 1 步</div>
            <p className={styles.contextBannerText}>
              没搜到？可以切换数据源（如 Bangumi / TMDB）或换个关键词再试。
            </p>
          </div>
        </div>
      </div>
    );
  }

  // ---- Step 1 支线：Bangumi 预览导入（不中断引导会话） ----
  if (slot === "bangumi-sources") {
    if (activeSubflow !== "bangumi") return null;
    if (completion.hasLibraryItem) {
      return (
        <div className={`${styles.contextBanner} ${styles.contextBannerSuccess}`} role="status">
          <div className={styles.contextBannerMain}>
            <CheckCircle2 size={18} className={styles.contextBannerIcon} aria-hidden="true" />
            <div className={styles.contextBannerCopy}>
              <div className={styles.contextBannerTitle}>已添加收藏，第 1 步完成</div>
              <p className={styles.contextBannerText}>随时可以继续去排进本周观看计划。</p>
            </div>
          </div>
          <div className={styles.contextBannerActions}>
            <Button
              size="small"
              type="primary"
              onClick={() => {
                setActiveSubflow(null);
                router.push("/Timetable");
              }}
            >
              继续：排进周计划 <ArrowRight size={13} />
            </Button>
          </div>
        </div>
      );
    }
    return (
      <div className={styles.contextBanner} role="region" aria-label="Bangumi 导入引导">
        <div className={styles.contextBannerMain}>
          <Compass size={17} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>
              <span className={styles.contextStepTag}>1 / 3 支线</span>
              连接 Bangumi 预览导入
            </div>
            <p className={styles.contextBannerText}>
              点开下方 Bangumi 账户渠道，按 3 步教程完成授权或 Access Token 绑定，先预览再合并（不回写）。
            </p>
          </div>
        </div>
        <div className={styles.contextBannerActions}>
          <Button
            size="small"
            onClick={() => {
              setActiveSubflow(null);
              router.push("/collections");
            }}
          >
            改用手动搜索
          </Button>
        </div>
      </div>
    );
  }

  // ---- Step 1 支线详情：Bangumi 账户配置与导入 ----
  if (slot === "bangumi-account") {
    if (activeSubflow !== "bangumi") return null;
    if (completion.hasLibraryItem) {
      return (
        <div className={`${styles.contextBanner} ${styles.contextBannerSuccess}`} role="status">
          <div className={styles.contextBannerMain}>
            <CheckCircle2 size={18} className={styles.contextBannerIcon} aria-hidden="true" />
            <div className={styles.contextBannerCopy}>
              <div className={styles.contextBannerTitle}>Bangumi 收藏已导入，第 1 步完成</div>
              <p className={styles.contextBannerText}>随时可以继续去排进本周观看计划。</p>
            </div>
          </div>
          <div className={styles.contextBannerActions}>
            <Button
              size="small"
              type="primary"
              onClick={() => {
                setActiveSubflow(null);
                router.push("/Timetable");
              }}
            >
              继续：排进周计划 <ArrowRight size={13} />
            </Button>
          </div>
        </div>
      );
    }
    return (
      <div className={`${styles.contextBanner} ${styles.contextBannerCompact}`} role="status">
        <div className={styles.contextBannerMain}>
          <Compass size={15} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>
              <span className={styles.contextStepTag}>1 / 3 支线</span>
              绑定账户 → 展开「个人收藏同步」→ 预览并合并
            </div>
            <p className={styles.contextBannerText}>
              如未开启 OAuth，直接切换「Access Token」粘贴个人令牌即可，不会向 Bangumi 回写。
            </p>
          </div>
        </div>
      </div>
    );
  }

  // ---- Step 2: 周计划 ----
  if (slot === "weekly-plan") {
    if (celebration?.step === "plan") {
      return (
        <div
          className={`${styles.contextBanner} ${styles.contextBannerSuccess} mx-4 mt-3 sm:mx-5`}
          role="status"
        >
          <div className={styles.contextBannerMain}>
            <CheckCircle2 size={18} className={styles.contextBannerIcon} aria-hidden="true" />
            <div className={styles.contextBannerCopy}>
              <div className={styles.contextBannerTitle}>{celebration.title}</div>
              <p className={styles.contextBannerText}>{celebration.description}</p>
            </div>
          </div>
          <div className={styles.contextBannerActions}>
            <Button
              size="small"
              type="text"
              onClick={() => {
                setCelebration(null);
                void skipStep("model");
              }}
            >
              先跳过 AI
            </Button>
            <Button
              size="small"
              type="primary"
              onClick={() => {
                setCelebration(null);
                router.push("/console/models");
              }}
            >
              下一步：开启 AI 聊番 <ArrowRight size={13} />
            </Button>
          </div>
        </div>
      );
    }
    if (completion.hasProgressOrPlan || onboarding.skipped_steps.includes("plan")) {
      return null;
    }
    return (
      <div
        className={`${styles.contextBanner} mx-4 mt-3 sm:mx-5`}
        role="region"
        aria-label="新手引导：排进周计划"
      >
        <div className={styles.contextBannerMain}>
          <Compass size={17} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>
              <span className={styles.contextStepTag}>2 / 3</span>
              给收藏排个观看时间
            </div>
            <p className={styles.contextBannerText}>
              {completion.hasLibraryItem
                ? "点击任意日期下的「添加计划」，或直接把左侧收藏拖进日期列。"
                : "收藏库还是空的，可以先去添加一部作品再来排期。"}
            </p>
          </div>
        </div>
        <div className={styles.contextBannerActions}>
          <Button size="small" type="text" onClick={() => void skipStep("plan")}>
            跳过
          </Button>
          {completion.hasLibraryItem ? (
            <Button
              size="small"
              type="primary"
              onClick={() => window.dispatchEvent(new Event(GUIDE_EVENTS.OPEN_PLAN_PICKER))}
            >
              帮我排到今天
            </Button>
          ) : (
            <Button
              size="small"
              type="primary"
              onClick={() => router.push("/collections")}
            >
              去添加作品
            </Button>
          )}
        </div>
      </div>
    );
  }

  if (slot === "plan-picker-pick" || slot === "plan-picker-confirm") {
    if (completion.hasProgressOrPlan) return null;
    return (
      <div className={`${styles.contextBanner} ${styles.contextBannerCompact}`} role="status">
        <div className={styles.contextBannerMain}>
          <Compass size={15} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>
              {slot === "plan-picker-pick"
                ? "点选一部收藏的作品"
                : "核对日期和时段，点下方「加入计划」保存"}
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ---- Step 3: 模型管理 ----
  if (slot === "models") {
    if (modelReady) {
      if (completion.hasSentFirstMessage) return null;
      return (
        <div className={`${styles.contextBanner} ${styles.contextBannerSuccess}`} role="status">
          <div className={styles.contextBannerMain}>
            <CheckCircle2 size={18} className={styles.contextBannerIcon} aria-hidden="true" />
            <div className={styles.contextBannerCopy}>
              <div className={styles.contextBannerTitle}>AI 模型已就绪！</div>
              <p className={styles.contextBannerText}>
                回到聊天页发第一句话，体验结合你收藏与周计划的对话。
              </p>
            </div>
          </div>
          <div className={styles.contextBannerActions}>
            <Button size="small" type="primary" onClick={() => router.push("/")}>
              去聊天页发第一句 <ArrowRight size={13} />
            </Button>
          </div>
        </div>
      );
    }
    if (onboarding.skipped_steps.includes("model")) return null;
    return (
      <div
        className={`${styles.contextBanner} ${trialPaused ? styles.contextBannerWarning : ""}`}
        role="region"
        aria-label="新手引导：选择模型来源"
      >
        <div className="flex w-full flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className={styles.contextBannerTitle}>
              <span className={styles.contextStepTag}>3 / 3</span>
              选择你的 AI 启用方式
            </div>
            <Button size="small" type="text" onClick={() => void skipStep("model")}>
              先跳过
            </Button>
          </div>

          {trialAvailable ? (
            <>
              <div className={styles.dualChoiceGrid}>
                <div className={styles.choiceCard}>
                  <div className={styles.choiceCardTitle}>方式 A · 官方体验码（免 Key）</div>
                  <p className={styles.choiceCardText}>
                    在下方输入体验邀请码（如 <code>NEKO-XXXX-XXXX</code>）兑换赠送额度（锁定官方托管体验模型与思考档位）。
                  </p>
                </div>
                <div className={styles.choiceCard}>
                  <div className={styles.choiceCardTitle}>方式 B · 自带 API Key（BYOK）</div>
                  <p className={styles.choiceCardText}>
                    选一家服务商填写个人 Key，自选模型且登出后自动清除。
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-1.5 text-[12px]" style={{ color: "var(--ds-text-secondary)" }}>
                <Info size={13} aria-hidden="true" />
                <span>两种通道严格隔离：体验额度用完或暂停后绝不会自动切换扣你的个人 Key。</span>
              </div>
            </>
          ) : (
            <p className={styles.contextBannerText}>
              {trialPaused
                ? "官方体验通道当前已暂停，请先在下方选择服务商填写个人 API Key 开启 AI 对话。"
                : isCloud
                  ? "在下方选择一家模型服务商填写个人 API Key（登出自动清除）。"
                  : "在下方选择一家云端模型服务商填入 API Key，或启用本机 Ollama 免费运行。"}
            </p>
          )}
        </div>
      </div>
    );
  }

  if (slot === "provider-detail") {
    if (modelReady) return null;
    return (
      <div className={`${styles.contextBanner} ${styles.contextBannerCompact}`} role="status">
        <div className={styles.contextBannerMain}>
          <Compass size={15} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>
              填写 API Key → 点「确认密钥配置」→ 打开右上角启用开关
            </div>
            <p className={styles.contextBannerText}>
              密钥仅用于你的会话，请勿把任何 API Key 发送到聊天窗口。
            </p>
          </div>
        </div>
      </div>
    );
  }

  // ---- 可选进阶：TMDB 配置页顶部 ----
  if (slot === "tmdb") {
    if (!capabilities?.personal_tmdb) return null;
    if (completion.tmdbConfigured) {
      return (
        <div className={`${styles.contextBanner} ${styles.contextBannerSuccess} ${styles.contextBannerCompact}`} role="status">
          <div className={styles.contextBannerMain}>
            <CheckCircle2 size={16} className={styles.contextBannerIcon} aria-hidden="true" />
            <div className={styles.contextBannerCopy}>
              <div className={styles.contextBannerTitle}>个人 TMDB 凭据已配置</div>
              <p className={styles.contextBannerText}>
                现在可以在「我的收藏 → 添加作品」中切换数据源为 TMDB 搜索电影和剧集。
              </p>
            </div>
          </div>
          <div className={styles.contextBannerActions}>
            <Button size="small" type="primary" onClick={() => router.push("/collections")}>
              去搜片
            </Button>
          </div>
        </div>
      );
    }
    return (
      <div className={`${styles.contextBanner} ${styles.contextBannerCompact}`} role="status">
        <div className={styles.contextBannerMain}>
          <Compass size={15} className={styles.contextBannerIcon} aria-hidden="true" />
          <div className={styles.contextBannerCopy}>
            <div className={styles.contextBannerTitle}>可选进阶：绑定你的 TMDB 读取令牌</div>
            <p className={styles.contextBannerText}>
              按下方 3 步教程获取 API Read Access Token 并保存，即可拓展电影与剧集检索。
            </p>
          </div>
        </div>
      </div>
    );
  }

  return null;
}
