"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Button } from "antd";
import { FileText, RefreshCw, ShieldCheck } from "lucide-react";

import LegalDocumentsModal, {
  type LegalDocumentTab,
} from "@/components/Modal/LegalDocumentsModal";
import { StatusTag } from "@/components/ui/StatusTag";
import { authService } from "@/services/v2/auth";
import type { LegalDocumentInfo } from "@/services/v2/types";
import {
  SettingsKeyValue,
  SettingsPageTitle,
  SettingsPanel,
  SettingsRow,
  SettingsSection,
} from "./components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "./components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "./helpContent";

interface RetentionDisplay {
  label: string;
  tone: "success" | "neutral" | "warning";
  detail: string;
}

function getRetentionDisplay(
  legalInfo: LegalDocumentInfo | null,
  loading: boolean,
  error: string | null,
): RetentionDisplay {
  if (loading && !legalInfo) {
    return {
      label: "读取中",
      tone: "neutral",
      detail: "正在读取服务端当前对话清理配置…",
    };
  }
  if (error || !legalInfo) {
    return {
      label: "不可用",
      tone: "warning",
      detail: "暂时无法获取当前对话清理期限配置，请稍后重试。",
    };
  }
  const retention = legalInfo.conversation_retention;
  if (retention.status === "enabled" && retention.days > 0) {
    return {
      label: "已启用",
      tone: "success",
      detail: `对话在最后活跃 ${retention.days} 天后自动清理（不影响收藏、进度与周计划）。`,
    };
  }
  if (retention.status === "disabled") {
    return {
      label: "未启用",
      tone: "neutral",
      detail: "当前未开启历史对话自动清理。",
    };
  }
  return {
    label: "不可用",
    tone: "warning",
    detail: "服务端未返回有效对话清理配置。",
  };
}

/**
 * 协议与隐私说明（仅云端多用户模式）。
 *
 * 实时读取 `GET /api/v2/auth/legal`，绝不在前端硬编码保留天数；
 * 正文展示复用既有 `LegalDocumentsModal`。
 */
export function LegalSettings() {
  const [legalInfo, setLegalInfo] = useState<LegalDocumentInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<LegalDocumentTab>("terms");

  const retry = useCallback(() => {
    setLoading(true);
    setError(null);
    setAttempt((value) => value + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    authService
      .legal()
      .then((info) => {
        if (cancelled) return;
        setLegalInfo(info);
      })
      .catch(() => {
        if (cancelled) return;
        setError("暂时无法获取最新协议与保留策略信息，请稍后重试。");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const retention = getRetentionDisplay(legalInfo, loading, error);
  const operatorName =
    legalInfo?.operator_name?.trim() || "NekoMeow 项目维护者（个人非营利）";
  const contactEmail = legalInfo?.contact_email?.trim() || "待公网发布前补充";
  const termsVersion = legalInfo?.terms_version ?? "暂未获取";
  const privacyVersion = legalInfo?.privacy_version ?? "暂未获取";

  const openDocument = (tab: LegalDocumentTab) => {
    setActiveTab(tab);
    setModalOpen(true);
  };

  return (
    <div className="flex flex-col gap-6" data-testid="legal-settings">
      <header className="mb-1">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <SettingsPageTitle lead="协议与" accent="隐私说明" />
              <SettingsTopicHelpButton
                topicId={HELP_TOPIC_IDS.LEGAL}
                ariaLabel="查看协议与隐私说明帮助"
              />
            </div>
            <p
              className="mt-1.5 max-w-[64ch] text-[13px] leading-5"
              style={{ color: "var(--ds-text-secondary)" }}
            >
              仅在云端多用户模式下提供，随时查阅当前生效的协议版本、运营者信息与对话清理策略。
            </p>
          </div>
          <Button
            size="small"
            icon={<RefreshCw size={14} aria-hidden="true" />}
            loading={loading}
            data-testid="legal-refresh-button"
            onClick={retry}
          >
            刷新
          </Button>
        </div>
      </header>

      {error && (
        <Alert
          type="warning"
          showIcon
          data-testid="legal-fetch-error"
          title={error}
          action={
            <Button size="small" onClick={retry}>
              重试
            </Button>
          }
        />
      )}

      <SettingsSection
        title="当前生效信息"
        description="版本号与对话保留策略来自服务端公开配置接口，不在前端硬编码。"
      >
        <SettingsPanel className="p-5">
          <SettingsKeyValue
            items={[
              {
                label: "运营者",
                value: <span data-testid="legal-operator-name">{operatorName}</span>,
              },
              {
                label: "联系邮箱",
                value: <span data-testid="legal-contact-email">{contactEmail}</span>,
              },
              {
                label: "用户协议版本",
                value: (
                  <code className="font-mono text-[12px]" data-testid="legal-terms-version">
                    {termsVersion}
                  </code>
                ),
              },
              {
                label: "隐私政策版本",
                value: (
                  <code className="font-mono text-[12px]" data-testid="legal-privacy-version">
                    {privacyVersion}
                  </code>
                ),
              },
              {
                label: "对话自动清理",
                value: (
                  <div className="flex flex-wrap items-center gap-2" data-testid="legal-retention-status">
                    <StatusTag tone={retention.tone}>{retention.label}</StatusTag>
                    <span
                      className="text-[13px] leading-5"
                      style={{ color: "var(--ds-text-secondary)" }}
                    >
                      {retention.detail}
                    </span>
                  </div>
                ),
              },
            ]}
          />
        </SettingsPanel>
      </SettingsSection>

      <SettingsSection
        title="协议正文"
        description="点击下方入口在弹窗中重新阅读完整条款；协议更新时会在登录或注册流程提示确认。"
      >
        <SettingsPanel className="px-5">
          <SettingsRow
            align="start"
            title="《NekoMeow 用户协议》"
            description={`当前版本：${termsVersion}`}
            control={
              <Button
                icon={<FileText size={14} aria-hidden="true" />}
                data-testid="legal-open-terms"
                onClick={() => openDocument("terms")}
              >
                阅读用户协议
              </Button>
            }
          />
          <SettingsRow
            align="start"
            title="《NekoMeow 隐私政策》"
            description={`当前版本：${privacyVersion}`}
            control={
              <Button
                icon={<ShieldCheck size={14} aria-hidden="true" />}
                data-testid="legal-open-privacy"
                onClick={() => openDocument("privacy")}
              >
                阅读隐私政策
              </Button>
            }
          />
        </SettingsPanel>
      </SettingsSection>

      <LegalDocumentsModal
        open={modalOpen}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        onClose={() => setModalOpen(false)}
        legalInfo={legalInfo}
        loading={loading}
        error={error}
        onRetry={retry}
      />
    </div>
  );
}
