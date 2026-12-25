"use client";

import { useState } from "react";
import { Button } from "antd";
import { CalendarDays, Grid, Sparkles } from "lucide-react";

import LoginModal, { type LoginModalInitialMode } from "@/components/Modal/LoginModal";
import { useAuthStore } from "@/stores/useAuthStore";
import styles from "./Onboarding.module.css";

/**
 * S0 — 未登录首屏欢迎页：
 * - 完全由 auth/bootstrap 区分 Cloud（注册/登录/体验说明）与本机（初始化/一键进入）；
 * - 避免访客打开 `/` 面对空白聊天框无所适从。
 */
export function GuestWelcomeScreen() {
  const bootstrap = useAuthStore((s) => s.bootstrap);
  const [modalOpen, setModalOpen] = useState(false);
  const [initialMode, setInitialMode] = useState<LoginModalInitialMode>("login");

  const isCloud = bootstrap?.mode === "server_multi_user";
  const isLocal = bootstrap?.mode === "local_single_user";
  const registrationOpen = Boolean(isCloud && bootstrap.registration_open);
  const localInitialized = Boolean(isLocal && bootstrap.owner_initialized);

  const openAuthModal = (mode: LoginModalInitialMode) => {
    setInitialMode(mode);
    setModalOpen(true);
  };

  const handleLoginSuccess = (signedInUser?: import('@/services/v2/types').User) => {
    void useAuthStore.getState().refreshAfterSignIn(signedInUser);
  };

  const title = isCloud
    ? registrationOpen
      ? "把本周想看的番，轻松排进周计划"
      : "欢迎来到 NekoMeow"
    : localInitialized
      ? "欢迎回来"
      : "欢迎使用 NekoMeow 本地版";

  const subtitle = isCloud
    ? "管理追番收藏、同步进度，再用 AI 帮你发现下一部好作品。无需邀请码即可注册追番。"
    : localInitialized
      ? "你的收藏、周计划与对话记录都保存在本机，点击即可继续。"
      : "所有个人数据与对话都保存在本机。首次启动只需 30 秒完成初始化。";

  return (
    <div className={styles.guestScreen} data-testid="guest-welcome-screen">
      <div className={styles.guestCard}>
        <span className={styles.guestBadge}>
          <Sparkles size={13} aria-hidden="true" />
          {isCloud ? "NekoMeow · 云端体验版" : "NekoMeow · 本机工作区"}
        </span>

        <div className="flex flex-col items-center gap-2.5">
          <h1 className={styles.guestTitle}>{title}</h1>
          <p className={styles.guestSubtitle}>{subtitle}</p>
        </div>

        <div className={styles.featureGrid}>
          <div className={styles.featureCard}>
            <span className={styles.featureIcon} aria-hidden="true">
              <Grid size={17} />
            </span>
            <h3>收藏与进度</h3>
            <p>支持搜索作品、管理在看状态，也可按需连接 Bangumi 或个人 TMDB 检索。</p>
          </div>

          <div className={styles.featureCard}>
            <span className={styles.featureIcon} aria-hidden="true">
              <CalendarDays size={17} />
            </span>
            <h3>周计划看板</h3>
            <p>把想看的作品拖拽排进每一天，追更与补番节奏一目了然。</p>
          </div>

          <div className={styles.featureCard}>
            <span className={styles.featureIcon} aria-hidden="true">
              <Sparkles size={17} />
            </span>
            <h3>AI 聊番助手</h3>
            <p>
              {isCloud
                ? "有体验码可免 Key 试用，也支持自带 API Key（BYOK）按需切换。"
                : "连接个人模型 API Key 或本机 Ollama，基于你的收藏一起聊番排期。"}
            </p>
          </div>
        </div>

        <div className={styles.guestActions}>
          {isCloud ? (
            registrationOpen ? (
              <>
                <Button
                  type="primary"
                  className={styles.guestPrimaryBtn}
                  onClick={() => openAuthModal("register")}
                >
                  创建账号开始使用
                </Button>
                <Button
                  size="large"
                  style={{ height: 44, borderRadius: 999, paddingInline: 22 }}
                  onClick={() => openAuthModal("login")}
                >
                  已有账号登录
                </Button>
              </>
            ) : (
              <Button
                type="primary"
                className={styles.guestPrimaryBtn}
                onClick={() => openAuthModal("login")}
              >
                登录账号
              </Button>
            )
          ) : isLocal && !localInitialized ? (
            <Button
              type="primary"
              className={styles.guestPrimaryBtn}
              onClick={() => openAuthModal("setup")}
            >
              初始化本地账户
            </Button>
          ) : (
            <Button
              type="primary"
              className={styles.guestPrimaryBtn}
              onClick={() => openAuthModal("login")}
            >
              进入本机工作区
            </Button>
          )}
        </div>

        <div className={styles.guestFootnote}>
          {isCloud ? (
            <span>
              {registrationOpen
                ? "无需体验码即可免费追番 · 体验码仅用于兑换 AI 模型额度 · 需要长期本地保存可下载 Windows 桌面版"
                : "当前为受邀环境，如需开通账号请联系管理员"}
            </span>
          ) : (
            <span>数据仅保存在当前设备 · 可在设置中随时管理模型与外部数据源</span>
          )}
        </div>
      </div>

      <LoginModal
        isOpen={modalOpen}
        initialMode={initialMode}
        onClose={() => setModalOpen(false)}
        onLoginSuccess={handleLoginSuccess}
      />
    </div>
  );
}
