"use client";

import { Button } from "antd";
import { ArrowRight, Check, Compass, Info, X } from "lucide-react";
import { useRouter } from "next/navigation";

import { useApiStore } from "@/store/useApiStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import styles from "./Onboarding.module.css";
import {
  hasLocalByokConfigured,
  resolveNextCoreStep,
  useOnboardingStore,
  type GuideStep,
} from "./useOnboardingStore";

const STEP_ROUTE: Record<GuideStep, string> = {
  library: "/collections",
  plan: "/Timetable",
  model: "/console/models",
  tmdb: "/console/integrations/mcp/server/otakuneko-tmdb",
};

/**
 * S2 — 登录后首见新手起点卡：
 * - 一次性展示全部 3 个核心步骤 + 可选 TMDB 配置教程入口；
 * - 用户可按推荐顺序开始，也可自由点选任意一步或直接收起。
 */
export function OnboardingWelcomeModal() {
  const router = useRouter();
  const displayName = useAuthStore((s) => s.user?.display_name ?? null);
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);
  const apiConfig = useApiStore((s) => s.config);
  void apiConfig;

  const welcomeOpen = useOnboardingStore((s) => s.welcomeOpen);
  const onboarding = useOnboardingStore((s) => s.onboarding);
  const completion = useOnboardingStore((s) => s.completion);
  const saving = useOnboardingStore((s) => s.saving);
  const startGuidedFlow = useOnboardingStore((s) => s.startGuidedFlow);
  const dismiss = useOnboardingStore((s) => s.dismiss);

  if (!welcomeOpen) return null;

  const byokReady = hasLocalByokConfigured();
  const modelReady = completion.hasModelConfigured || byokReady;
  const bangumiAvailable = Boolean(capabilities?.bangumi_sync.available);
  const trialAvailable = Boolean(
    capabilities?.trial_model.available && !capabilities.trial_model.paused,
  );
  const hasTmdb = Boolean(capabilities?.personal_tmdb);
  const isCloud = capabilities?.deployment_mode === "server_multi_user";
  const retentionDays = capabilities?.conversation_retention_days ?? 0;

  const nextStep = resolveNextCoreStep(
    completion,
    onboarding.skipped_steps,
    byokReady,
  ) ?? "library";

  const goStep = (step: GuideStep) => {
    startGuidedFlow();
    router.push(STEP_ROUTE[step]);
  };

  const rows: Array<{
    key: GuideStep;
    index: string;
    done: boolean;
    title: string;
    sub: string;
    cta: string;
  }> = [
    {
      key: "library",
      index: "1",
      done: completion.hasLibraryItem,
      title: "添加第一部想看的作品",
      sub: bangumiAvailable
        ? "手动搜索片名，或从 Bangumi 预览导入已有收藏"
        : "搜索片名并加入收藏，开启你的追番清单",
      cta: completion.hasLibraryItem ? "去查看" : "去添加",
    },
    {
      key: "plan",
      index: "2",
      done: completion.hasProgressOrPlan,
      title: "挑一天排进本周计划",
      sub: "把收藏放进周看板，追更与补番更有节奏",
      cta: completion.hasProgressOrPlan ? "去查看" : "去排期",
    },
    {
      key: "model",
      index: "3",
      done: modelReady,
      title: "开启 AI 聊番，发出第一句话",
      sub: trialAvailable
        ? "输入体验码免 Key 使用，或配置个人 API Key（BYOK）"
        : "配置个人 API Key 或本机 Ollama，随时聊番排期",
      cta: modelReady ? "去聊天" : "去配置",
    },
  ];

  return (
    <div
      className={styles.welcomeBackdrop}
      role="dialog"
      aria-modal="true"
      aria-label="新手引导"
      data-testid="onboarding-checklist"
    >
      <div className={styles.welcomeSheet}>
        <div className={styles.welcomeHeader}>
          <span className={styles.welcomeKicker}>
            <Compass size={15} aria-hidden="true" />
            快速上手 · 约 2 分钟
          </span>
          <button
            type="button"
            className={styles.iconCloseBtn}
            aria-label="关闭新手引导"
            disabled={saving}
            onClick={() => void dismiss()}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <h2 className={styles.welcomeTitle}>
          {displayName ? `欢迎，${displayName}！先选一件你想做的事` : "欢迎！先选一件你想做的事"}
        </h2>
        <p className={styles.welcomeDesc}>
          所有步骤都可以随时跳过或自由顺序完成，关闭后随时可从右上角头像 →「新手引导」重新打开。
        </p>

        <div className={styles.roadmapList}>
          {rows.map((row) => {
            const isActive = !row.done && row.key === nextStep;
            return (
              <button
                key={row.key}
                type="button"
                className={styles.roadmapRow}
                onClick={() => {
                  if (row.key === "model" && row.done) {
                    startGuidedFlow();
                    router.push("/");
                  } else {
                    goStep(row.key);
                  }
                }}
              >
                <span
                  className={`${styles.stepIndex} ${
                    row.done
                      ? styles.stepIndexDone
                      : isActive
                        ? styles.stepIndexActive
                        : ""
                  }`}
                >
                  {row.done ? <Check size={13} aria-hidden="true" /> : row.index}
                </span>
                <span className={styles.roadmapCopy}>
                  <span className="block" style={{ fontSize: 13.5, fontWeight: 600 }}>
                    {row.title}
                  </span>
                  <span className={`${styles.roadmapSub} block`}>{row.sub}</span>
                </span>
                <span className={styles.roadmapAction}>{row.cta} →</span>
              </button>
            );
          })}
          {hasTmdb && (
            <button
              type="button"
              className={styles.roadmapRow}
              onClick={() => goStep("tmdb")}
            >
              <span
                className={`${styles.stepIndex} ${
                  completion.tmdbConfigured ? styles.stepIndexDone : ""
                }`}
              >
                {completion.tmdbConfigured ? <Check size={13} aria-hidden="true" /> : "+"}
              </span>
              <span className={styles.roadmapCopy}>
                <span className="block" style={{ fontSize: 13.5, fontWeight: 600 }}>
                  可选：配置 TMDB 电影/剧集检索
                </span>
                <span className={`${styles.roadmapSub} block`}>
                  {completion.tmdbConfigured
                    ? "已配置个人 TMDB 读取令牌，可直接搜电影与剧集"
                    : "附 3 步获取教程，绑定个人 Read Access Token 解锁更多片源"}
                </span>
              </span>
              <span className={styles.roadmapAction}>
                {completion.tmdbConfigured ? "已配置" : "看教程"} →
              </span>
            </button>
          )}
        </div>

        {isCloud && (
          <div className={styles.infoCallout}>
            <Info size={14} className={styles.infoCalloutIcon} aria-hidden="true" />
            <span>
              体验模型扣除赠送额度，个人 API Key 由对应服务商计费；收藏与周计划长期保存
              {retentionDays > 0 ? `，对话记录保留 ${retentionDays} 天` : ""}。
            </span>
          </div>
        )}

        <div className={styles.welcomeFooter}>
          <Button type="text" disabled={saving} onClick={() => void dismiss()}>
            稍后再说
          </Button>
          <Button type="primary" onClick={() => goStep(nextStep)}>
            开始引导 <ArrowRight size={14} />
          </Button>
        </div>
      </div>
    </div>
  );
}
