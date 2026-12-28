"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button, message } from "antd";
import { Eraser, KeyRound, LogIn, LogOut, ShieldCheck, UserX } from "lucide-react";

import LoginModal from "@/components/Modal/LoginModal";
import { StatusTag } from "@/components/ui/StatusTag";
import type { AccountLifecycleAction, User } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { AccountLifecycleModal } from "./AccountLifecycleModal";
import {
  SettingsKeyValue,
  SettingsPageTitle,
  SettingsPanel,
  SettingsRow,
  SettingsSection,
} from "./components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "./components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "./helpContent";
import { SETTINGS_LEGAL_PATH } from "./nav";

function deploymentModeLabel(mode: "local_single_user" | "server_multi_user" | null): string {
  if (mode === "server_multi_user") return "云端多用户模式";
  if (mode === "local_single_user") return "本地单用户模式";
  return "正在确认";
}

function accountStatusLabel(status: string): string {
  if (status === "active") return "正常";
  if (status === "disabled") return "已停用";
  return status || "未知";
}

function authStatusSummary(status: ReturnType<typeof useAuthStore.getState>["status"]): {
  label: string;
  tone: "success" | "warning" | "neutral";
} {
  switch (status) {
    case "authenticated":
      return { label: "已登录", tone: "success" };
    case "expired":
      return { label: "会话已过期", tone: "warning" };
    case "error":
      return { label: "状态暂不可确认", tone: "warning" };
    case "checking":
    case "idle":
      return { label: "正在确认", tone: "neutral" };
    default:
      return { label: "未登录", tone: "neutral" };
  }
}

/**
 * 账号与安全（只读身份摘要 + 复用既有认证入口 + 云端数据清除与注销弹窗）。
 *
 * 本页不复制密码修改或恢复码校验表单；清除个人数据与注销账号仅在云端多用户且已登录时展示，
 * 并通过独立的双步骤服务端确认弹窗完成。
 */
export function AccountProfileSettings() {
  const router = useRouter();
  const status = useAuthStore((state) => state.status);
  const user = useAuthStore((state) => state.user);
  const identityMode = useAuthStore((state) => state.identityMode);
  const refreshAfterSignIn = useAuthStore((state) => state.refreshAfterSignIn);
  const logout = useAuthStore((state) => state.logout);
  const snapshot = useFeatureStore((state) => state.snapshot);

  const [loginModalOpen, setLoginModalOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [lifecycleMode, setLifecycleMode] = useState<AccountLifecycleAction | null>(null);

  const deploymentMode =
    (snapshot && !snapshot.stale ? snapshot.capabilities?.deployment_mode : null) ??
    identityMode ??
    null;
  const isCloud = deploymentMode === "server_multi_user";
  const isLocal = deploymentMode === "local_single_user";
  const statusBadge = authStatusSummary(status);

  const handleLoginSuccess = (signedInUser?: User) => {
    setLoginModalOpen(false);
    void refreshAfterSignIn(signedInUser);
  };

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
      message.success("已退出当前会话。");
    } catch {
      message.error("退出登录失败，请检查网络连接后重试。");
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <div className="flex flex-col gap-6" data-testid="account-profile-settings">
      <header className="mb-1">
        <div className="flex items-center gap-2">
          <SettingsPageTitle lead="账号与" accent="安全" />
          <SettingsTopicHelpButton
            topicId={HELP_TOPIC_IDS.ACCOUNT}
            ariaLabel="查看账号与安全帮助说明"
          />
        </div>
        <p
          className="mt-1.5 max-w-[64ch] text-[13px] leading-5"
          style={{ color: "var(--ds-text-secondary)" }}
        >
          查看当前登录身份摘要与部署模式，并从既有入口管理登录、恢复码重置与会话退出。
        </p>
      </header>

      <SettingsSection
        title="身份摘要"
        description="以下信息实时读取自服务端当前会话，仅作只读展示。"
      >
        <SettingsPanel className="p-5">
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <span
              className="text-[15px] font-semibold"
              style={{ color: "var(--ds-text-primary)" }}
              data-testid="account-display-name"
            >
              {user ? user.display_name : "未登录访客"}
            </span>
            <StatusTag tone={statusBadge.tone} testId="account-auth-status">
              {statusBadge.label}
            </StatusTag>
          </div>

          <SettingsKeyValue
            items={[
              {
                label: "部署模式",
                value: (
                  <span data-testid="account-deployment-mode">
                    {deploymentModeLabel(deploymentMode)}
                  </span>
                ),
              },
              ...(user
                ? [
                    {
                      label: "账号标识",
                      value: (
                        <span className="break-all font-mono text-[12px]">
                          {user.user_id}
                        </span>
                      ),
                    },
                    {
                      label: "所属空间",
                      value: (
                        <span className="break-all font-mono text-[12px]">
                          {user.tenant_id}
                        </span>
                      ),
                    },
                    {
                      label: "账号状态",
                      value: accountStatusLabel(user.status),
                    },
                  ]
                : []),
            ]}
          />
        </SettingsPanel>
      </SettingsSection>

      <SettingsSection
        title="登录与会话"
        description="所有凭据输入与校验均复用统一认证弹窗，不在设置页重复实现。"
      >
        <SettingsPanel className="px-5">
          {status !== "authenticated" ? (
            <SettingsRow
              align="start"
              title="登录当前账号"
              description={
                isCloud
                  ? "打开登录弹窗以完成密码登录、注册或使用恢复码重置密码。"
                  : "打开本机认证弹窗以建立当前设备会话。"
              }
              control={
                <Button
                  type="primary"
                  icon={<LogIn size={14} aria-hidden="true" />}
                  data-testid="account-login-button"
                  onClick={() => setLoginModalOpen(true)}
                >
                  登录
                </Button>
              }
            />
          ) : (
            <SettingsRow
              align="start"
              title="退出当前会话"
              description={
                isCloud
                  ? "退出后会销毁服务端当前会话，并清理当前标签页会话中的个人模型 API Key。"
                  : "结束当前浏览器中的本地单用户会话。"
              }
              control={
                <Button
                  icon={<LogOut size={14} aria-hidden="true" />}
                  loading={loggingOut}
                  data-testid="account-logout-button"
                  onClick={() => void handleLogout()}
                >
                  退出登录
                </Button>
              }
            />
          )}

          {isCloud && (
            <>
              <SettingsRow
                align="start"
                title="修改密码与恢复码"
                description="恢复码仅在注册或重置时展示一次，无法回看。如需重设密码或轮换恢复码，请打开认证弹窗使用「恢复码重置」流程。"
                control={
                  <Button
                    icon={<KeyRound size={14} aria-hidden="true" />}
                    data-testid="account-open-auth-flow"
                    onClick={() => setLoginModalOpen(true)}
                  >
                    打开认证弹窗
                  </Button>
                }
              />
              <SettingsRow
                align="start"
                title="协议与隐私说明"
                description="重新查阅当前生效的《用户协议》《隐私政策》、运营者信息与对话清理状态。"
                control={
                  <Link
                    href={SETTINGS_LEGAL_PATH}
                    data-testid="account-legal-link"
                    className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[13px] font-medium transition-colors hover:bg-(--surface-hover)"
                    style={{
                      borderColor: "var(--border-subtle)",
                      color: "var(--ds-accent-text)",
                    }}
                  >
                    <ShieldCheck size={14} aria-hidden="true" />
                    查看协议
                  </Link>
                }
              />
            </>
          )}

          {isLocal && (
            <SettingsRow
              align="start"
              title="密码与恢复码"
              description="当前为本地单用户模式，无需设置云端密码或恢复码。"
            />
          )}
        </SettingsPanel>
      </SettingsSection>

      {isCloud && status === "authenticated" && (
        <SettingsSection
          title="数据与账号管理"
          description="以下操作仅在云端多用户模式下提供，均需核对实时操作范围、重新验证当前密码并输入确认口令。"
        >
          <SettingsPanel className="px-5">
            <SettingsRow
              align="start"
              title="保留账号并清除个人数据"
              description="清除收藏、进度、计划、个人记忆、第三方绑定与对话记录；保留账号身份、登录状态、协议同意凭证及语言与外观偏好。"
              control={
                <Button
                  icon={<Eraser size={14} aria-hidden="true" />}
                  style={{
                    color: "var(--ds-warning, #b45309)",
                    borderColor: "var(--ds-warning, #d97706)",
                  }}
                  data-testid="account-open-clear-data"
                  onClick={() => setLifecycleMode("clear_data")}
                >
                  清除个人数据
                </Button>
              }
            />
            <SettingsRow
              align="start"
              title="注销账号"
              description="永久删除当前账号、所有个人数据与全部已登录会话，操作不可恢复。"
              control={
                <Button
                  danger
                  icon={<UserX size={14} aria-hidden="true" />}
                  data-testid="account-open-delete"
                  onClick={() => setLifecycleMode("delete_account")}
                >
                  注销账号
                </Button>
              }
            />
          </SettingsPanel>
        </SettingsSection>
      )}

      <LoginModal
        isOpen={loginModalOpen}
        onClose={() => setLoginModalOpen(false)}
        onLoginSuccess={handleLoginSuccess}
      />

      <AccountLifecycleModal
        open={lifecycleMode !== null}
        mode={lifecycleMode ?? "clear_data"}
        onClose={() => setLifecycleMode(null)}
        onAccountDeleted={() => {
          setLifecycleMode(null);
          message.success("账号已注销。");
          router.replace("/");
        }}
      />
    </div>
  );
}
