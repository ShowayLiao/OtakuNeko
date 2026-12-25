"use client";

import { useState } from "react";
import { Button } from "antd";
import {
  Check,
  ChevronDown,
  ChevronUp,
  Compass,
  Minus,
  Sparkles,
  X,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";

import { useApiStore } from "@/store/useApiStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import styles from "./Onboarding.module.css";
import { BangumiSetupTutorial, OptionalExtensionRow, TmdbSetupTutorial } from "./TmdbSetupTutorial";
import {
  countCompletedCoreSteps,
  hasLocalByokConfigured,
  resolveNextCoreStep,
  useOnboardingStore,
  type GuideCoreStep,
} from "./useOnboardingStore";

const STEP_ROUTE: Record<GuideCoreStep, string> = {
  library: "/collections",
  plan: "/Timetable",
  model: "/console/models",
};

/**
 * B. 右下角常驻进度胶囊 + 任务抽屉（Onboarding Dock）：
 * - 收起态仅占一小枚胶囊（聊天页自动上移避开输入栏）；
 * - 展开态展示完整 3 步核心清单 + 可选进阶扩展（含 TMDB 配置教程）；
 * - S7 完成态也复用此抽屉展示，不遮挡聊天流式回复。
 */
export function OnboardingDock() {
  const pathname = usePathname();
  const router = useRouter();
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);
  const apiConfig = useApiStore((s) => s.config);
  void apiConfig;

  const loaded = useOnboardingStore((s) => s.loaded);
  const started = useOnboardingStore((s) => s.started);
  const forcedOpen = useOnboardingStore((s) => s.forcedOpen);
  const welcomeOpen = useOnboardingStore((s) => s.welcomeOpen);
  const dockExpanded = useOnboardingStore((s) => s.dockExpanded);
  const onboarding = useOnboardingStore((s) => s.onboarding);
  const completion = useOnboardingStore((s) => s.completion);
  const saving = useOnboardingStore((s) => s.saving);
  const setDockExpanded = useOnboardingStore((s) => s.setDockExpanded);
  const setActiveSubflow = useOnboardingStore((s) => s.setActiveSubflow);
  const resetSkipped = useOnboardingStore((s) => s.resetSkipped);
  const dismiss = useOnboardingStore((s) => s.dismiss);
  const markCompleted = useOnboardingStore((s) => s.markCompleted);

  const [extensionsOpen, setExtensionsOpen] = useState(true);

  const visible = loaded && !welcomeOpen && (started || forcedOpen);
  if (!visible) return null;

  const byokReady = hasLocalByokConfigured();
  const modelReady = completion.hasModelConfigured || byokReady;
  const completedCount = countCompletedCoreSteps(completion, byokReady);
  const percent = Math.round((completedCount / 3) * 100);
  const nextStep = resolveNextCoreStep(
    completion,
    onboarding.skipped_steps,
    byokReady,
  );
  const allCoreResolved = nextStep === null;
  const isChatRoute = pathname === "/" || Boolean(pathname?.includes("/chat"));

  const hasBangumi = Boolean(capabilities?.bangumi_sync.available);
  const hasTmdb = Boolean(capabilities?.personal_tmdb);
  const hasWebRetrieval = Boolean(capabilities?.web_retrieval.available);
  const hasMemoryLearning = Boolean(
    capabilities?.personal_background_learning.available,
  );
  const hasAnyExtension = hasBangumi || hasTmdb || hasWebRetrieval || hasMemoryLearning;

  const coreSteps: Array<{
    key: GuideCoreStep;
    index: string;
    title: string;
    desc: string;
    done: boolean;
    skipped: boolean;
  }> = [
    {
      key: "library",
      index: "1",
      title: "添加第一部作品",
      desc: capabilities?.bangumi_sync.available
        ? "手动搜索或从 Bangumi 预览导入"
        : "搜索片名并加入收藏",
      done: completion.hasLibraryItem,
      skipped: onboarding.skipped_steps.includes("library"),
    },
    {
      key: "plan",
      index: "2",
      title: "排进本周计划",
      desc: "选一天安排观看时段",
      done: completion.hasProgressOrPlan,
      skipped: onboarding.skipped_steps.includes("plan"),
    },
    {
      key: "model",
      index: "3",
      title: "开启 AI 聊番",
      desc: completion.hasSentFirstMessage
        ? "已完成首次对话"
        : modelReady
          ? "模型已就绪，回聊天页发第一句"
          : "兑换体验码或配置 API Key",
      done: modelReady,
      skipped: onboarding.skipped_steps.includes("model"),
    },
  ];

  const handleJump = (step: GuideCoreStep) => {
    setDockExpanded(false);
    if (step === "model" && modelReady) {
      router.push("/");
    } else {
      router.push(STEP_ROUTE[step]);
    }
  };

  return (
    <div
      className={`${styles.dockAnchor} ${isChatRoute ? styles.dockAnchorChat : ""}`}
      data-testid="onboarding-dock"
    >
      {dockExpanded && (
        <aside
          className={styles.dockPanel}
          aria-label="新手引导"
          data-testid="onboarding-checklist"
        >
          <div className={styles.dockHeader}>
            <span className={styles.dockTitle}>
              {allCoreResolved ? (
                <Sparkles size={15} style={{ color: "var(--ds-accent-text)" }} aria-hidden="true" />
              ) : (
                <Compass size={15} style={{ color: "var(--ds-accent-text)" }} aria-hidden="true" />
              )}
              {allCoreResolved
                ? completedCount === 3
                  ? "新手上手已完成"
                  : "核心引导已结束"
                : `新手任务 · ${completedCount} / 3`}
            </span>
            <div className="flex items-center gap-1">
              <button
                type="button"
                className={styles.iconCloseBtn}
                aria-label="收起任务列表"
                onClick={() => setDockExpanded(false)}
              >
                <Minus size={15} aria-hidden="true" />
              </button>
              <button
                type="button"
                className={styles.iconCloseBtn}
                aria-label="关闭新手引导"
                disabled={saving}
                onClick={() => void dismiss()}
              >
                <X size={15} aria-hidden="true" />
              </button>
            </div>
          </div>

          <div className={styles.progressTrack} aria-hidden="true">
            <div className={styles.progressFill} style={{ width: `${percent}%` }} />
          </div>

          <div className={styles.dockSectionLabel}>核心流程</div>
          <div className="flex flex-col gap-1">
            {coreSteps.map((item) => {
              const isActive = !item.done && item.key === nextStep;
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`${styles.dockItem} ${isActive ? styles.dockItemActive : ""}`}
                  onClick={() => handleJump(item.key)}
                >
                  <span
                    className={`${styles.stepIndex} ${
                      item.done
                        ? styles.stepIndexDone
                        : isActive
                          ? styles.stepIndexActive
                          : ""
                    }`}
                  >
                    {item.done ? <Check size={12} aria-hidden="true" /> : item.index}
                  </span>
                  <span className={styles.dockItemBody}>
                    <span className={styles.dockItemTitle}>
                      <span>{item.title}</span>
                      {item.done ? (
                        <span className={`${styles.statusBadge} ${styles.statusBadgeDone}`}>
                          已完成
                        </span>
                      ) : item.skipped ? (
                        <span className={styles.statusBadge}>已跳过</span>
                      ) : null}
                    </span>
                    <span className={`${styles.dockItemDesc} block`}>{item.desc}</span>
                  </span>
                </button>
              );
            })}
          </div>

          {hasAnyExtension && (
            <>
              <button
                type="button"
                className="mt-3 flex w-full cursor-pointer items-center justify-between border-0 bg-transparent px-1 py-1 text-[11.5px] font-semibold"
                style={{ color: "var(--ds-text-tertiary)" }}
                aria-expanded={extensionsOpen}
                onClick={() => setExtensionsOpen((prev) => !prev)}
              >
                <span>可选进阶扩展（随时可配）</span>
                {extensionsOpen ? (
                  <ChevronUp size={13} aria-hidden="true" />
                ) : (
                  <ChevronDown size={13} aria-hidden="true" />
                )}
              </button>

              {extensionsOpen && (
                <div className="flex flex-col gap-1">
                  {hasBangumi && (
                    <div>
                      <OptionalExtensionRow
                        icon="bangumi"
                        title="Bangumi 账户连接与导入"
                        description="通过 OAuth 或个人 Access Token 预览并合并已有收藏。"
                        badge="可选"
                        actionLabel="去配置"
                        onAction={() => {
                          setActiveSubflow("bangumi");
                          setDockExpanded(false);
                          router.push("/console/settings/data-sources");
                        }}
                      />
                      <div className="px-2 pb-1">
                        <BangumiSetupTutorial />
                      </div>
                    </div>
                  )}
                  {hasTmdb && (
                    <div>
                      <OptionalExtensionRow
                        icon="tmdb"
                        title="个人 TMDB 电影/剧集检索"
                        description="绑定自己的 Read Access Token，拓展电影与剧集片源。"
                        badge={completion.tmdbConfigured ? "已配置" : "可选"}
                        actionLabel={completion.tmdbConfigured ? "管理" : "去配置"}
                        onAction={() => {
                          setDockExpanded(false);
                          router.push("/console/integrations/mcp/server/otakuneko-tmdb");
                        }}
                      />
                      <div className="px-2 pb-1">
                        <TmdbSetupTutorial configured={completion.tmdbConfigured} />
                      </div>
                    </div>
                  )}
                  {hasWebRetrieval && (
                    <OptionalExtensionRow
                      icon="web"
                      title="联网搜索（个人 Key 自付）"
                      description="让 AI 查询最新放送资讯，与体验额度相互隔离。"
                      badge="可选"
                      actionLabel="去配置"
                      onAction={() => {
                        setDockExpanded(false);
                        router.push("/console/settings/web-retrieval");
                      }}
                    />
                  )}
                  {hasMemoryLearning && (
                    <OptionalExtensionRow
                      icon="memory"
                      title="本机偏好学习"
                      description="仅在本机根据你的收藏与对话沉淀追番口味。"
                      badge="本机"
                      actionLabel="去了解"
                      onAction={() => {
                        setDockExpanded(false);
                        router.push("/settings/personal");
                      }}
                    />
                  )}
                </div>
              )}
            </>
          )}

          <div className={styles.dockFooter}>
            {onboarding.skipped_steps.length > 0 ? (
              <Button
                size="small"
                type="text"
                disabled={saving}
                onClick={() => void resetSkipped()}
              >
                重看跳过的步骤
              </Button>
            ) : (
              <Button
                size="small"
                type="text"
                disabled={saving}
                onClick={() => void dismiss()}
              >
                暂不提示
              </Button>
            )}
            <Button
              size="small"
              type="primary"
              disabled={saving}
              onClick={() => void markCompleted()}
            >
              {allCoreResolved ? "完成并收起" : "结束引导"}
            </Button>
          </div>
        </aside>
      )}

      <button
        type="button"
        className={styles.dockPill}
        aria-expanded={dockExpanded}
        aria-label={`新手任务进度 ${completedCount} / 3`}
        data-testid="onboarding-dock-pill"
        onClick={() => setDockExpanded(!dockExpanded)}
      >
        <span className={styles.dockRing} aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 20 20">
            <circle
              cx="10"
              cy="10"
              r="7.5"
              fill="none"
              stroke="var(--ds-border-subtle)"
              strokeWidth="2.5"
            />
            <circle
              cx="10"
              cy="10"
              r="7.5"
              fill="none"
              stroke={completedCount === 3 ? "var(--ds-success)" : "var(--ds-accent)"}
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeDasharray={`${(completedCount / 3) * 47.12} 47.12`}
              transform="rotate(-90 10 10)"
            />
          </svg>
        </span>
        <span>{completedCount === 3 ? "新手任务已完成" : `新手任务 ${completedCount}/3`}</span>
      </button>
    </div>
  );
}
