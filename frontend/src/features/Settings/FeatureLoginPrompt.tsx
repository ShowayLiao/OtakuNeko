"use client";

import { useState } from "react";
import { Button, theme } from "antd";

import LoginModal from "@/components/Modal/LoginModal";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

/**
 * 已注册但当前身份未登录时的统一登录引导。
 *
 * 这里不发起任何受保护的业务请求：数据源页面本身在登录确认前不会挂载。
 */
export function FeatureLoginPrompt() {
  const { token } = theme.useToken();
  const [loginOpen, setLoginOpen] = useState(false);

  const handleLoginSuccess = (signedInUser?: import('@/services/v2/types').User) => {
    // 发布登录响应中的身份后刷新能力快照；Feature Access 会从
    // authentication_required 变为 available（若当前身份确有权限）。
    void useAuthStore
      .getState()
      .refreshAfterSignIn(signedInUser)
      .then(() => useFeatureStore.getState().refresh());
  };

  return (
    <div
      data-testid="feature-login-prompt"
      style={{
        display: "flex",
        height: "100%",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: 8,
        padding: "0 24px",
        textAlign: "center",
      }}
    >
      <h2
        style={{
          margin: 0,
          fontSize: 20,
          fontWeight: 600,
          lineHeight: 1.4,
          color: token.colorText,
        }}
      >
        登录后管理数据源
      </h2>
      <p
        style={{
          margin: 0,
          maxWidth: 420,
          fontSize: 14,
          lineHeight: 1.6,
          color: token.colorTextSecondary,
        }}
      >
        请先登录本机账户，以管理数据源及相关配置。
      </p>
      <Button
        data-testid="feature-login-button"
        type="primary"
        style={{ marginTop: 12, borderRadius: 22, height: 40, paddingInline: 28 }}
        onClick={() => setLoginOpen(true)}
      >
        登录
      </Button>

      <LoginModal
        isOpen={loginOpen}
        onClose={() => setLoginOpen(false)}
        onLoginSuccess={handleLoginSuccess}
      />
    </div>
  );
}
