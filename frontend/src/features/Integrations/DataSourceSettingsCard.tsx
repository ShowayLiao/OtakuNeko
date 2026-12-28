"use client";

import Link from "next/link";
import { Alert, Button } from "antd";
import { Database, KeyRound } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ChatSettingsCard } from "@/components/chat/ChatSettingsCard";
import { SettingsHelpButton } from "@/features/Settings/components/SettingsPrimitives";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { providerService, type ProviderView } from "@/services/v2/providers";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

import { BangumiAccountSourceDetail } from "./BangumiAccountSourceDetail";
import {
  PersonalBangumiAccount,
  type PersonalBangumiStatusReport,
  type PersonalSourceFormPhase,
} from "./PersonalBangumiAccount";
import { PersonalTmdb, type PersonalTmdbStatusReport } from "./PersonalTmdb";
import {
  BANGUMI_ACCOUNT_PATH,
  DATA_SOURCES_PATH,
  providerErrorMessage,
} from "./dataSourceData";
import { TMDB_FALLBACK_ATTRIBUTION } from "./mcpDetailText";

export type DataSourceSettingsTargetId =
  | typeof SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT
  | typeof SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB;

export type DataSourceCardMode = "chat" | "onboarding";

export type DataSourceOnboardingOutcome =
  | "saved"
  | "kept_current"
  | "skipped"
  | "unavailable";

/**
 * Strictly sanitized status summary emitted to host callbacks.
 * Never includes tokens, credentials, raw headers, or secret strings.
 */
export interface DataSourceCardSanitizedSummary {
  readonly targetId: DataSourceSettingsTargetId;
  readonly configured: boolean;
  readonly availability: "available" | "unavailable";
}

export interface DataSourceSettingsCardProps {
  /** Stable identifier bound by caller to `(owner_ref, session_id, card_id)`. */
  cardId: string;
  /** Optional session identifier to isolate card state across sessions. */
  sessionId?: string;
  targetId: DataSourceSettingsTargetId;
  title?: string;
  mode?: DataSourceCardMode;
  /** Historical replay mode: read-only summary, zero buttons, zero network calls. */
  readOnly?: boolean;
  /** Optional sanitized historical summary text (must never contain credentials). */
  readOnlySummary?: string;
  defaultCollapsed?: boolean;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  /** 是否嵌入弹窗内：为 true 时扁平渲染，去掉外层嵌套卡片边框与折叠标题。 */
  embeddedInModal?: boolean;
  /** Onboarding-mode explicit step completion callback (sanitized summary only). */
  onStepOutcome?: (
    outcome: DataSourceOnboardingOutcome,
    summary: DataSourceCardSanitizedSummary,
  ) => void;
}

interface InternalFormStatus {
  phase: PersonalSourceFormPhase;
  configured: boolean;
  savedInSession: boolean;
}

type CapabilityGate =
  | "loading"
  | "load_failed"
  | "no_permission"
  | "unavailable"
  | "cloud_personal"
  | "local_provider";

const USER_ONLY_CREDENTIAL_NOTICE =
  "凭据、OAuth 授权、绑定、断开、连接测试与同步均仅限本人在此表单操作，AI 不可代填或读取凭据。配置数据源不会自动授权 AI 调用对应 MCP 工具。";

const OUTCOME_LABELS: Readonly<Record<DataSourceOnboardingOutcome, string>> = {
  saved: "已完成此步（已保存）",
  kept_current: "已选择保持现状",
  skipped: "已跳过此步",
  unavailable: "已确认当前不可用",
};

const TARGET_META: Readonly<
  Record<
    DataSourceSettingsTargetId,
    {
      defaultTitle: string;
      helpTopicId: string;
      helpTitle: string;
      helpContent: string;
      defaultReadOnlySummary: string;
      unavailableText: string;
      localDetailPath: string;
    }
  >
> = {
  [SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT]: {
    defaultTitle: "Bangumi 个人账户",
    helpTopicId: "help.bangumi",
    helpTitle: "Bangumi 账户安全与权限说明",
    helpContent:
      "OAuth 授权、Access Token 绑定、连接测试与收藏同步均仅限本人在此表单完成，凭据由服务端加密存储且绝不回显。配置账户不会自动授权 AI 调用 Bangumi MCP 工具。",
    defaultReadOnlySummary: "历史只读：Bangumi 账户配置卡片（不包含任何凭据或令牌）。",
    unavailableText:
      "当前部署未开放个人 Bangumi 账户绑定，或当前账号无权管理数据源，无法在此连接或同步 Bangumi 账户。",
    localDetailPath: BANGUMI_ACCOUNT_PATH,
  },
  [SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB]: {
    defaultTitle: "个人 TMDB 凭据",
    helpTopicId: "help.tmdb",
    helpTitle: "TMDB 凭据安全与权限说明",
    helpContent:
      "TMDB API Read Access Token 仅限本人在此表单填写、替换或移除，按账号加密隔离且绝不回显或交给 AI。配置凭据不会自动授权 AI 调用 TMDB MCP 工具。",
    defaultReadOnlySummary: "历史只读：个人 TMDB 凭据配置卡片（不包含任何凭据或令牌）。",
    unavailableText:
      "当前部署未开放个人 TMDB 凭据配置，或当前账号无权管理数据源，无法在此保存或更换 TMDB Token。",
    localDetailPath: `${DATA_SOURCES_PATH}/tmdb.api`,
  },
};

function LocalBangumiAccountAdapter({
  onStatusChange,
  compact = false,
}: {
  onStatusChange: (status: InternalFormStatus) => void;
  compact?: boolean;
}) {
  const [provider, setProvider] = useState<ProviderView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [savedInSession, setSavedInSession] = useState(false);

  useEffect(() => {
    let cancelled = false;
    providerService
      .get("bangumi.account")
      .then((view) => {
        if (!cancelled) {
          setError(null);
          setProvider(view);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(providerErrorMessage(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  useEffect(() => {
    if (error) {
      onStatusChange({ phase: "load_failed", configured: false, savedInSession: false });
      return;
    }
    if (!provider) {
      onStatusChange({ phase: "loading", configured: false, savedInSession: false });
      return;
    }
    const connected = provider.auth?.status === "connected";
    onStatusChange({
      phase: "ready",
      configured: connected,
      savedInSession: connected && savedInSession,
    });
  }, [error, onStatusChange, provider, savedInSession]);

  const reload = useCallback(() => {
    setError(null);
    setAttempt((n) => n + 1);
  }, []);

  const handleMutationSuccess = useCallback(
    (action: "connect" | "disconnect" | "check") => {
      if (action === "connect") setSavedInSession(true);
      else if (action === "disconnect") setSavedInSession(false);
    },
    [],
  );

  if (error) {
    return (
      <div data-testid="data-source-local-bangumi-error">
        <Alert
          type="error"
          showIcon
          message="无法读取 Bangumi 账户状态"
          description={error}
          action={
            <Button size="small" onClick={reload}>
              重试
            </Button>
          }
        />
      </div>
    );
  }

  if (!provider) {
    return (
      <p
        className="m-0 text-[13px]"
        style={{ color: "var(--text-secondary)" }}
        data-testid="data-source-local-bangumi-loading"
        role="status"
      >
        正在读取本机 Bangumi 账户状态…
      </p>
    );
  }

  return (
    <BangumiAccountSourceDetail
      inCard
      compact={compact}
      provider={provider}
      onProviderChange={setProvider}
      onReload={reload}
      onMutationSuccess={handleMutationSuccess}
    />
  );
}

function LocalTmdbStatusAdapter({
  onStatusChange,
}: {
  onStatusChange: (status: InternalFormStatus) => void;
}) {
  const [provider, setProvider] = useState<ProviderView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    providerService
      .get("tmdb.api")
      .then((view) => {
        if (!cancelled) {
          setError(null);
          setProvider(view);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(providerErrorMessage(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  useEffect(() => {
    if (error) {
      onStatusChange({ phase: "load_failed", configured: false, savedInSession: false });
      return;
    }
    if (!provider) {
      onStatusChange({ phase: "loading", configured: false, savedInSession: false });
      return;
    }
    const configured = Boolean(provider.credential_configured ?? provider.configured);
    onStatusChange({
      phase: "ready",
      configured,
      savedInSession: false,
    });
  }, [error, onStatusChange, provider]);

  if (error) {
    return (
      <div data-testid="data-source-local-tmdb-error">
        <Alert
          type="error"
          showIcon
          message="无法读取 TMDB 数据源状态"
          description={error}
          action={
            <Button
              size="small"
              onClick={() => {
                setError(null);
                setAttempt((n) => n + 1);
              }}
            >
              重试
            </Button>
          }
        />
      </div>
    );
  }

  if (!provider) {
    return (
      <p
        className="m-0 text-[13px]"
        style={{ color: "var(--text-secondary)" }}
        data-testid="data-source-local-tmdb-loading"
        role="status"
      >
        正在读取本机 TMDB 数据源状态…
      </p>
    );
  }

  const configured = Boolean(provider.credential_configured ?? provider.configured);
  return (
    <div
      className="flex flex-col gap-2 rounded-xl border p-3.5 text-[13px]"
      style={{ borderColor: "var(--border-subtle)" }}
      data-testid="data-source-local-tmdb-panel"
    >
      <p className="m-0" style={{ color: "var(--text-primary)" }}>
        {configured
          ? "本机 TMDB 数据源已配置 API Read Access Token（加密保存，不回显）。"
          : "本机 TMDB 数据源尚未配置 API Read Access Token。"}
      </p>
      <div>
        <Link
          href={`${DATA_SOURCES_PATH}/tmdb.api`}
          data-testid="data-source-local-tmdb-link"
          className="text-xs font-medium hover:underline"
          style={{ color: "var(--ant-color-primary)" }}
        >
          前往数据源配置 →
        </Link>
      </div>
    </div>
  );
}

/**
 * 对话与引导共用的数据源设置卡片（RFC-67 §1.2、§5、§7 & ADR-0051）。
 *
 * 安全不变量：
 * - 基于 `ChatSettingsCard` 渲染，非阻塞（绝不设置 `sendPaused`）；
 * - 凭据类目标严禁开放 `edit_settings` AI 编辑授权入口（绝不传递 `onRequestAiEdit`）；
 * - 直接复用 `PersonalBangumiAccount` / `PersonalTmdb`（及本机 `BangumiAccountSourceDetail`），
 *   不编写第二套表单或保存逻辑；
 * - 任何 Token / 凭据绝不进入卡片状态摘要、日志、存储或回调；
 * - 引导模式下严格区分已保存、保持现状、跳过、服务端确认不可用与加载失败（加载失败绝不算完成）。
 */
export function DataSourceSettingsCard(props: DataSourceSettingsCardProps) {
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
  return (
    <DataSourceSettingsCardInner
      key={`${props.sessionId ?? "default"}:${props.cardId}:${props.targetId}:${identityEpoch}`}
      {...props}
    />
  );
}

function DataSourceSettingsCardInner({
  cardId,
  targetId,
  title,
  mode = "chat",
  readOnly = false,
  readOnlySummary,
  defaultCollapsed = false,
  collapsed,
  onCollapsedChange,
  embeddedInModal = false,
  onStepOutcome,
}: DataSourceSettingsCardProps) {
  const meta = TARGET_META[targetId];
  const isTmdb = targetId === SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB;
  const isBangumi = targetId === SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT;

  const featureStatus = useFeatureStore((state) => state.status);
  const snapshot = useFeatureStore((state) => state.snapshot);
  const authStatus = useAuthStore((state) => state.status);

  const [formStatus, setFormStatus] = useState<InternalFormStatus>({
    phase: "loading",
    configured: false,
    savedInSession: false,
  });
  const [onboardingOutcome, setOnboardingOutcome] =
    useState<DataSourceOnboardingOutcome | null>(null);

  useEffect(() => {
    const handleIdentityChanged = () => {
      setFormStatus({ phase: "loading", configured: false, savedInSession: false });
      setOnboardingOutcome(null);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    };
  }, []);

  const gate: CapabilityGate = useMemo(() => {
    if (readOnly) return "unavailable";
    if (
      authStatus === "idle" ||
      authStatus === "checking" ||
      ((featureStatus === "idle" || featureStatus === "loading") && snapshot === null)
    ) {
      return "loading";
    }
    if (snapshot === null || snapshot.stale) {
      return "load_failed";
    }
    if (authStatus !== "authenticated") {
      return "no_permission";
    }

    const capabilities = snapshot.capabilities;
    const deploymentMode = capabilities?.deployment_mode ?? null;
    const dataSourcesAccess = snapshot.byId.get("data_sources")?.access ?? null;

    if (deploymentMode === "server_multi_user") {
      if (isBangumi) {
        return capabilities?.personal_bangumi === true
          ? "cloud_personal"
          : "unavailable";
      }
      return capabilities?.personal_tmdb === true
        ? "cloud_personal"
        : "unavailable";
    }

    if (deploymentMode === "local_single_user") {
      if (dataSourcesAccess === "available") {
        return "local_provider";
      }
      return "unavailable";
    }

    // Capabilities missing deployment_mode: fail-closed, never claim unavailable/completed.
    if (isBangumi && capabilities?.personal_bangumi === true) {
      return "cloud_personal";
    }
    if (isTmdb && capabilities?.personal_tmdb === true) {
      return "cloud_personal";
    }
    return "load_failed";
  }, [authStatus, featureStatus, isBangumi, isTmdb, readOnly, snapshot]);

  const handleBangumiStatus = useCallback((report: PersonalBangumiStatusReport) => {
    setFormStatus({
      phase: report.phase,
      configured: report.connected,
      savedInSession: report.savedInSession,
    });
  }, []);

  const handleTmdbStatus = useCallback((report: PersonalTmdbStatusReport) => {
    setFormStatus({
      phase: report.phase,
      configured: report.configured,
      savedInSession: report.savedInSession,
    });
  }, []);

  const isFormMountable = gate === "cloud_personal" || gate === "local_provider";
  const isReady = isFormMountable && formStatus.phase === "ready";
  const isLoadFailed =
    gate === "load_failed" || (isFormMountable && formStatus.phase === "load_failed");
  const isConfirmedUnavailable =
    gate === "unavailable" || (isFormMountable && formStatus.phase === "unavailable");
  const canMarkSaved = isReady && formStatus.configured && formStatus.savedInSession;

  const finalizeOnboarding = useCallback(
    (outcome: DataSourceOnboardingOutcome) => {
      if (readOnly || mode !== "onboarding" || onboardingOutcome !== null) return;
      if (outcome === "saved" && !canMarkSaved) return;
      if (outcome === "kept_current" && !isReady) return;
      if (outcome === "unavailable" && !isConfirmedUnavailable) return;

      const summary: DataSourceCardSanitizedSummary = {
        targetId,
        configured: isReady ? formStatus.configured : false,
        availability: isConfirmedUnavailable ? "unavailable" : "available",
      };
      setOnboardingOutcome(outcome);
      onStepOutcome?.(outcome, summary);
    },
    [
      canMarkSaved,
      formStatus.configured,
      isConfirmedUnavailable,
      isReady,
      mode,
      onStepOutcome,
      onboardingOutcome,
      readOnly,
      targetId,
    ],
  );

  const statusSummaryText = useMemo(() => {
    if (gate === "loading" || (isFormMountable && formStatus.phase === "loading")) {
      return "正在确认权限与当前配置状态…";
    }
    if (isLoadFailed) {
      return "状态加载失败（未完成）：请重试读取，加载失败不会自动计为已完成。";
    }
    if (gate === "no_permission") {
      return "当前账号尚未登录或无权限操作个人数据源凭据。";
    }
    if (isConfirmedUnavailable) {
      return "当前部署未开放此项配置，或当前账号无管理权限。";
    }
    if (isBangumi) {
      return formStatus.configured
        ? formStatus.savedInSession
          ? "当前状态：已连接并保存 Bangumi 个人账户"
          : "当前状态：已连接 Bangumi 个人账户"
        : "当前状态：尚未连接 Bangumi 个人账户";
    }
    return formStatus.configured
      ? formStatus.savedInSession
        ? "当前状态：已保存个人 TMDB 凭据"
        : "当前状态：已配置个人 TMDB 凭据"
      : "当前状态：尚未配置个人 TMDB 凭据";
  }, [
    formStatus.configured,
    formStatus.phase,
    formStatus.savedInSession,
    gate,
    isBangumi,
    isConfirmedUnavailable,
    isFormMountable,
    isLoadFailed,
  ]);

  const onboardingActions =
    mode === "onboarding" && !readOnly ? (
      onboardingOutcome !== null ? (
        <span
          className="text-xs font-medium"
          style={{ color: "var(--text-secondary)" }}
          data-testid="data-source-onboarding-outcome"
        >
          {OUTCOME_LABELS[onboardingOutcome]}
        </span>
      ) : isConfirmedUnavailable ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="primary"
            data-testid="data-source-onboarding-unavailable"
            onClick={() => finalizeOnboarding("unavailable")}
          >
            继续（当前不可用）
          </Button>
        </div>
      ) : gate === "no_permission" ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            data-testid="data-source-onboarding-skip"
            onClick={() => finalizeOnboarding("skipped")}
          >
            跳过
          </Button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            disabled={!isReady}
            data-testid="data-source-onboarding-keep-current"
            onClick={() => finalizeOnboarding("kept_current")}
          >
            保持现状
          </Button>
          <Button
            data-testid="data-source-onboarding-skip"
            onClick={() => finalizeOnboarding("skipped")}
          >
            跳过
          </Button>
          <Button
            type="primary"
            disabled={!canMarkSaved}
            data-testid="data-source-onboarding-complete"
            onClick={() => finalizeOnboarding("saved")}
          >
            完成此步
          </Button>
        </div>
      )
    ) : undefined;

  const bodyContent = (
    <div className="flex flex-col gap-3">
      {embeddedInModal ? (
        <p
          className="m-0 text-xs leading-5"
          style={{ color: "var(--text-secondary)" }}
          data-testid="data-source-user-only-notice"
        >
          {USER_ONLY_CREDENTIAL_NOTICE}
        </p>
      ) : (
        <div
          className="rounded-xl border px-3 py-2 text-xs leading-5"
          style={{
            borderColor: "var(--border-subtle)",
            background: "var(--surface-hover)",
            color: "var(--text-secondary)",
          }}
          data-testid="data-source-user-only-notice"
        >
          {USER_ONLY_CREDENTIAL_NOTICE}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span
          style={{
            color: isLoadFailed
              ? "var(--ant-color-error)"
              : "var(--text-secondary)",
          }}
          data-testid="data-source-card-status-summary"
        >
          {statusSummaryText}
        </span>
        {mode === "onboarding" && canMarkSaved && onboardingOutcome === null ? (
          <span
            className="font-medium"
            style={{ color: "var(--ant-color-success)" }}
            data-testid="data-source-onboarding-saved-badge"
          >
            已保存，可点击「完成此步」继续
          </span>
        ) : null}
      </div>

      {gate === "loading" ? (
        <p
          className="m-0 text-[13px]"
          style={{ color: "var(--text-secondary)" }}
          data-testid="data-source-card-loading"
          role="status"
        >
          正在确认数据源权限与状态…
        </p>
      ) : gate === "load_failed" ? (
        <Alert
          type="warning"
          showIcon
          data-testid="data-source-card-load-failed"
          message="暂时无法确认数据源权限"
          description="能力快照尚未就绪或已过期，请待连接恢复后重试。加载失败不会计为已完成。"
        />
      ) : gate === "no_permission" ? (
        <Alert
          type="warning"
          showIcon
          data-testid="data-source-card-no-permission"
          message="当前账号无权操作个人数据源"
          description="请先登录有效账号后再进行个人凭据或 Bangumi 账户配置。"
        />
      ) : gate === "unavailable" ? (
        <Alert
          type="info"
          showIcon
          data-testid="data-source-card-unavailable"
          message="当前不可用"
          description={meta.unavailableText}
        />
      ) : gate === "cloud_personal" ? (
        isBangumi ? (
          <PersonalBangumiAccount
            compact={embeddedInModal}
            onStatusChange={handleBangumiStatus}
          />
        ) : (
          <PersonalTmdb
            compact={embeddedInModal}
            onStatusChange={handleTmdbStatus}
          />
        )
      ) : isBangumi ? (
        <LocalBangumiAccountAdapter
          compact={embeddedInModal}
          onStatusChange={setFormStatus}
        />
      ) : (
        <LocalTmdbStatusAdapter onStatusChange={setFormStatus} />
      )}

      {isTmdb ? (
        <p
          className="m-0 text-xs"
          style={{ color: "var(--text-secondary)" }}
          data-testid="data-source-card-tmdb-attribution"
        >
          {TMDB_FALLBACK_ATTRIBUTION}
        </p>
      ) : null}
    </div>
  );

  if (embeddedInModal && !readOnly) {
    return (
      <div
        className="flex flex-col gap-3"
        data-testid={`data-source-settings-card-${isBangumi ? "bangumi" : "tmdb"}`}
        data-card-mode={mode}
      >
        {bodyContent}
        {onboardingActions ? (
          <div className="flex justify-end border-t border-[var(--border-subtle)] pt-3">
            {onboardingActions}
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <ChatSettingsCard
      cardId={cardId}
      targetId={targetId}
      title={title ?? meta.defaultTitle}
      status={readOnly ? "read_only" : "manual"}
      readOnly={readOnly}
      icon={
        isTmdb ? (
          <KeyRound size={18} strokeWidth={2} />
        ) : (
          <Database size={18} strokeWidth={2} />
        )
      }
      helpSlot={
        <SettingsHelpButton
          topicId={meta.helpTopicId}
          title={meta.helpTitle}
          content={meta.helpContent}
          ariaLabel={`查看${title ?? meta.defaultTitle}帮助`}
        />
      }
      readOnlySummary={
        <div className="flex flex-col gap-1.5">
          <p className="m-0 text-[13px]" data-testid="data-source-card-readonly-summary">
            {readOnlySummary ?? meta.defaultReadOnlySummary}
          </p>
          {isTmdb ? (
            <p
              className="m-0 text-xs"
              style={{ color: "var(--text-secondary)" }}
              data-testid="data-source-card-tmdb-attribution"
            >
              {TMDB_FALLBACK_ATTRIBUTION}
            </p>
          ) : null}
        </div>
      }
      defaultCollapsed={defaultCollapsed}
      collapsed={collapsed}
      onCollapsedChange={onCollapsedChange}
      // 严禁传递 onRequestAiEdit：凭据类设置禁止开放 edit_settings AI 编辑授权！
      actions={onboardingActions}
      testId={`data-source-settings-card-${isBangumi ? "bangumi" : "tmdb"}`}
    >
      {bodyContent}
    </ChatSettingsCard>
  );
}

export default DataSourceSettingsCard;
