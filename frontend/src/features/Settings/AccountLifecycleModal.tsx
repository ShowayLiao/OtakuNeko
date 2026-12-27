"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Alert, Button, Input, Modal, Spin } from "antd";
import {
  AlertTriangle,
  CheckCircle2,
  Eraser,
  RefreshCw,
  ShieldAlert,
  UserX,
} from "lucide-react";

import { accountLifecycleService } from "@/services/v2/accountLifecycle";
import { ApiError } from "@/services/v2/http";
import type {
  AccountClearDataResult,
  AccountLifecycleAction,
  AccountLifecycleScopeInfo,
  AccountLifecycleSummary,
} from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";

export interface AccountLifecycleModalProps {
  open: boolean;
  mode: AccountLifecycleAction;
  onClose: () => void;
  onDataCleared?: (result: AccountClearDataResult) => void;
  onAccountDeleted?: () => void;
}

type DialogStep =
  | "confirm_scope"
  | "confirm_text"
  | "result"
  | "unknown_outcome";

interface EphemeralConfirmation {
  confirmRef: string;
  scopeVersion: string;
  expiresAtMs: number;
  confirmText: string;
}

const DEFERRED_STEP_LABELS: Readonly<Record<string, string>> = {
  database: "数据库记录清理",
  attachments: "附件文件清理",
  sessions: "对话会话清理",
  harness: "运行日志清理",
  assist_store: "辅助记录清理",
};

function formatDeferredStep(step: string): string {
  return DEFERRED_STEP_LABELS[step] ?? step;
}

function formatDuration(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(safe / 60);
  const seconds = safe % 60;
  if (minutes <= 0) return `${seconds} 秒`;
  if (seconds === 0) return `${minutes} 分钟`;
  return `${minutes} 分 ${seconds} 秒`;
}

function getRetentionNote(
  summary: AccountLifecycleSummary | null,
  summaryError: string | null,
): string {
  if (summaryError || !summary) {
    return "对话自动清理状态：暂不可用（请重新加载操作范围）。";
  }
  const retention = summary.conversation_retention;
  if (
    retention.status === "enabled" &&
    typeof retention.days === "number" &&
    retention.days > 0
  ) {
    return `对话自动清理策略：已启用，最后活跃 ${retention.days} 天后自动清理。`;
  }
  if (retention.status === "disabled") {
    return "对话自动清理策略：当前未启用自动清理。";
  }
  return "对话自动清理策略：暂不可用。";
}

function isUnknownOutcomeError(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  return error.status >= 500 || error.status === 0;
}

function describeVerifyError(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return "身份验证请求失败，请检查网络连接后重试。";
  }
  if (error.code === "invalid_credentials") {
    return "当前密码不正确，请核对后重试。";
  }
  if (error.code === "rate_limited") {
    return error.retryAfterSeconds
      ? `尝试过于频繁，请在 ${error.retryAfterSeconds} 秒后重试。`
      : "尝试过于频繁，请稍后重试。";
  }
  if (error.code === "authentication_required" || error.status === 401) {
    return "当前会话已失效，请重新登录后再试。";
  }
  if (error.code === "secure_transport_required") {
    return "当前连接不满足安全传输要求（需 HTTPS 或本机回环）。";
  }
  if (error.code === "csrf_rejected") {
    return "请求来源校验未通过，请刷新页面后重试。";
  }
  if (error.code === "permission_denied") {
    return "当前会话无权执行此操作，请使用账号本人密码登录会话。";
  }
  return "身份验证暂不可用，请稍后重试。";
}

function describeExecuteError(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return "操作结果暂不可确认，请勿盲目重试。请先刷新页面核对当前会话与账号状态。";
  }
  if (error.code === "authentication_required" || error.status === 401) {
    return "当前会话已失效，请重新登录后确认账号状态。";
  }
  if (error.code === "permission_denied") {
    return "当前会话无权执行此操作。";
  }
  return "操作未完成，请稍后刷新核对账号状态。";
}

interface ScopeListBlockProps {
  title: string;
  items: AccountLifecycleScopeInfo["cleared"];
  tone: "cleared" | "retained" | "untouched";
  testId: string;
}

function ScopeListBlock({ title, items, tone, testId }: ScopeListBlockProps) {
  const accentColor =
    tone === "cleared"
      ? "var(--ds-danger, #dc2626)"
      : tone === "retained"
        ? "var(--ds-success, #16a34a)"
        : "var(--ds-text-secondary)";

  return (
    <div
      className="rounded-xl border px-3.5 py-2.5"
      style={{
        borderColor: "var(--border-subtle)",
        background: "var(--ds-surface-subtle, var(--surface-hover))",
      }}
      data-testid={testId}
    >
      <div
        className="mb-1.5 text-[12px] font-semibold"
        style={{ color: accentColor }}
      >
        {title}
      </div>
      <ul className="m-0 list-disc space-y-1 pl-4 text-[12px] leading-5" style={{ color: "var(--ds-text-secondary)" }}>
        {items.map((item) => (
          <li key={item.id}>{item.label}</li>
        ))}
      </ul>
    </div>
  );
}

interface AccountLifecycleModalBodyProps {
  mode: AccountLifecycleAction;
  onClose: () => void;
  onDataCleared?: (result: AccountClearDataResult) => void;
  onAccountDeleted?: () => void;
}

function AccountLifecycleModalBody({
  mode,
  onClose,
  onDataCleared,
  onAccountDeleted,
}: AccountLifecycleModalBodyProps) {
  const isDelete = mode === "delete_account";
  const pwdInputId = useId();
  const confirmInputId = useId();

  const [step, setStep] = useState<DialogStep>("confirm_scope");
  const [summary, setSummary] = useState<AccountLifecycleSummary | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [summaryAttempt, setSummaryAttempt] = useState(0);

  // Sensitive values exist strictly in React state and disappear on unmount/reset.
  const [currentPassword, setCurrentPassword] = useState("");
  const [confirmation, setConfirmation] = useState<EphemeralConfirmation | null>(null);
  const [remainingSeconds, setRemainingSeconds] = useState<number>(0);
  const [confirmInput, setConfirmInput] = useState("");

  const [verifying, setVerifying] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [clearResult, setClearResult] = useState<AccountClearDataResult | null>(null);
  const [unknownOutcomeMessage, setUnknownOutcomeMessage] = useState<string | null>(null);

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const wipeSensitiveState = useCallback(() => {
    setCurrentPassword("");
    setConfirmation(null);
    setConfirmInput("");
    setRemainingSeconds(0);
  }, []);

  const reloadSummary = useCallback(() => {
    setSummaryLoading(true);
    setSummaryError(null);
    setSummaryAttempt((count) => count + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    accountLifecycleService
      .summary(controller.signal)
      .then((data) => {
        if (cancelled) return;
        setSummary(data);
        setSummaryError(null);
      })
      .catch(() => {
        if (cancelled) return;
        setSummary(null);
        setSummaryError("暂时无法获取操作范围与保留策略，请重试后再继续。");
      })
      .finally(() => {
        if (!cancelled) setSummaryLoading(false);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [summaryAttempt]);

  useEffect(() => {
    if (step !== "confirm_text" || !confirmation) return;
    const timer = window.setInterval(() => {
      const next = Math.max(0, Math.ceil((confirmation.expiresAtMs - Date.now()) / 1000));
      setRemainingSeconds(next);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [step, confirmation]);

  const resetToStepOne = useCallback(
    (notice: string, shouldRefreshSummary: boolean) => {
      wipeSensitiveState();
      setStep("confirm_scope");
      setActionError(null);
      setActionNotice(notice);
      if (shouldRefreshSummary) {
        reloadSummary();
      }
    },
    [reloadSummary, wipeSensitiveState],
  );

  const handleClose = useCallback(() => {
    wipeSensitiveState();
    setActionError(null);
    setActionNotice(null);
    onClose();
  }, [onClose, wipeSensitiveState]);

  const scopeInfo: AccountLifecycleScopeInfo | null = summary
    ? isDelete
      ? summary.delete_account
      : summary.clear_data
    : null;

  const handleVerifyIdentity = async () => {
    if (!summary || !currentPassword || verifying) return;
    setVerifying(true);
    setActionError(null);
    setActionNotice(null);
    const pwdField = "current_password" as const;
    try {
      const result = await accountLifecycleService.confirmAction({
        action: mode,
        scope_version: summary.scope_version,
        [pwdField]: currentPassword,
      });
      if (!mountedRef.current) return;
      const parsedExpiry = Date.parse(result.expires_at);
      const expiresAtMs = Number.isNaN(parsedExpiry)
        ? Date.now() + summary.confirmation_ttl_seconds * 1000
        : parsedExpiry;
      const initialRemaining = Math.max(
        0,
        Math.ceil((expiresAtMs - Date.now()) / 1000),
      );
      setCurrentPassword("");
      setConfirmInput("");
      setConfirmation({
        confirmRef: result.confirmation_token,
        scopeVersion: result.scope_version,
        expiresAtMs,
        confirmText: result.confirm_text,
      });
      setRemainingSeconds(initialRemaining);
      setStep("confirm_text");
    } catch (error) {
      if (!mountedRef.current) return;
      if (error instanceof ApiError && error.code === "lifecycle_scope_outdated") {
        resetToStepOne(
          "操作范围已更新，已重新加载最新范围，请核对后重新验证密码。",
          true,
        );
        return;
      }
      setActionError(describeVerifyError(error));
    } finally {
      if (mountedRef.current) setVerifying(false);
    }
  };

  const handleExecute = async () => {
    if (!confirmation || executing) return;
    if (confirmInput !== confirmation.confirmText || remainingSeconds <= 0) return;

    const confirmRefField = "confirmation_token" as const;
    const payload = {
      scope_version: confirmation.scopeVersion,
      confirm_text: confirmInput,
      [confirmRefField]: confirmation.confirmRef,
    };

    setExecuting(true);
    setActionError(null);
    setActionNotice(null);
    try {
      if (isDelete) {
        await accountLifecycleService.deleteAccount(payload);
        if (!mountedRef.current) return;
        wipeSensitiveState();
        useAuthStore.getState().clearLocalSessionAfterDeletion();
        useTrialStore.getState().reset();
        useFeatureStore.getState().reset();
        onAccountDeleted?.();
      } else {
        const result = await accountLifecycleService.clearData(payload);
        if (!mountedRef.current) return;
        wipeSensitiveState();
        setClearResult(result);
        setStep("result");
        onDataCleared?.(result);
      }
    } catch (error) {
      if (!mountedRef.current) return;
      if (error instanceof ApiError && error.code === "lifecycle_scope_outdated") {
        resetToStepOne(
          "操作范围已更新，已重新加载最新范围，请重新确认并验证密码。",
          true,
        );
        return;
      }
      if (
        error instanceof ApiError &&
        (error.code === "confirmation_expired" ||
          error.code === "confirmation_invalid")
      ) {
        resetToStepOne(
          error.code === "confirmation_expired"
            ? "单次确认凭证已过期，请重新验证密码以继续。"
            : "单次确认凭证已失效（可能已被使用或服务已重启），请重新验证密码。",
          false,
        );
        return;
      }
      // Single-use token must be discarded after an execution attempt fails.
      wipeSensitiveState();
      if (isUnknownOutcomeError(error)) {
        setUnknownOutcomeMessage(
          isDelete
            ? "注销请求响应超时或网络中断，当前无法确认账号是否已删除。请勿盲目重试，先刷新页面核对会话状态。"
            : "清除请求响应超时或网络中断，当前无法确认清除是否已执行。请勿盲目重试，先刷新页面核对数据状态。",
        );
        setStep("unknown_outcome");
        return;
      }
      setActionError(describeExecuteError(error));
    } finally {
      if (mountedRef.current) setExecuting(false);
    }
  };

  const modeToneStyle = isDelete
    ? {
        borderColor: "var(--ds-danger, #dc2626)",
        color: "var(--ds-danger, #dc2626)",
        background: "rgba(220, 38, 38, 0.08)",
      }
    : {
        borderColor: "var(--ds-warning, #d97706)",
        color: "var(--ds-warning, #b45309)",
        background: "rgba(217, 119, 6, 0.1)",
      };

  const executeButtonDisabled =
    !confirmation ||
    confirmInput !== confirmation.confirmText ||
    remainingSeconds <= 0 ||
    executing;

  const isEphemeral =
    summary?.confirmation_storage === "single_process_ephemeral";

  return (
    <div
      className="flex flex-col gap-4"
      data-testid="account-lifecycle-modal-body"
      data-mode={mode}
      data-step={step}
    >
      <div
        className="flex items-start gap-2.5 rounded-xl border px-3.5 py-2.5 text-[13px] leading-5"
        style={modeToneStyle}
      >
        {isDelete ? (
          <UserX size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
        ) : (
          <Eraser size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
        )}
        <div>
          <div className="font-semibold">
            {isDelete
              ? "危险操作：永久注销账号并退出全部设备"
              : "高风险操作：保留当前账号并清除个人数据"}
          </div>
          <div className="text-[12px] opacity-90">
            {isDelete
              ? "完成后账号身份、登录凭据与所有会话将被删除，无法恢复。"
              : "完成后仍保持当前账号与登录状态，可继续使用本服务。"}
          </div>
        </div>
      </div>

      {actionNotice && (
        <Alert
          type="warning"
          showIcon
          title={actionNotice}
          data-testid="account-lifecycle-notice"
        />
      )}

      {actionError && (
        <Alert
          type="error"
          showIcon
          title={actionError}
          data-testid="account-lifecycle-error"
        />
      )}

      {step === "confirm_scope" && (
        <>
          {summaryLoading && (
            <div
              className="flex items-center justify-center gap-2 py-8 text-[13px]"
              style={{ color: "var(--ds-text-secondary)" }}
              data-testid="account-lifecycle-loading"
            >
              <Spin size="small" />
              <span>正在加载当前生效的操作范围…</span>
            </div>
          )}

          {!summaryLoading && summaryError && (
            <Alert
              type="warning"
              showIcon
              title={summaryError}
              data-testid="account-lifecycle-summary-error"
              action={
                <Button
                  size="small"
                  icon={<RefreshCw size={13} aria-hidden="true" />}
                  onClick={reloadSummary}
                >
                  重试
                </Button>
              }
            />
          )}

          {!summaryLoading && summary && scopeInfo && (
            <>
              <div className="grid gap-2.5">
                <ScopeListBlock
                  title="将会清除"
                  items={scopeInfo.cleared}
                  tone="cleared"
                  testId="account-lifecycle-scope-cleared"
                />
                <ScopeListBlock
                  title="将会保留"
                  items={scopeInfo.retained}
                  tone="retained"
                  testId="account-lifecycle-scope-retained"
                />
                <ScopeListBlock
                  title="不受影响"
                  items={scopeInfo.untouched}
                  tone="untouched"
                  testId="account-lifecycle-scope-untouched"
                />
              </div>

              <div
                className="space-y-1 rounded-xl border px-3.5 py-2.5 text-[12px] leading-5"
                style={{
                  borderColor: "var(--border-subtle)",
                  color: "var(--ds-text-secondary)",
                }}
              >
                <div data-testid="account-lifecycle-retention-note">
                  {getRetentionNote(summary, summaryError)}
                </div>
                <div data-testid="account-lifecycle-backup-note">
                  {summary.backup_retention_note}
                </div>
                <div className="text-[11px] opacity-80">
                  范围版本：<code className="font-mono">{summary.scope_version}</code>
                  {" · "}确认凭证有效期：{formatDuration(summary.confirmation_ttl_seconds)}
                  {isEphemeral ? "（单进程内存凭证，服务重启后需重新确认）" : ""}
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor={pwdInputId}
                  className="text-[13px] font-medium"
                  style={{ color: "var(--ds-text-primary)" }}
                >
                  输入当前密码以验证身份
                </label>
                <Input.Password
                  id={pwdInputId}
                  autoComplete="current-password"
                  placeholder="请输入当前账号密码"
                  value={currentPassword}
                  disabled={verifying}
                  data-testid="account-lifecycle-password-input"
                  onChange={(event) => setCurrentPassword(event.target.value)}
                  onPressEnter={() => void handleVerifyIdentity()}
                />
              </div>

              <div className="flex justify-end gap-2 pt-1">
                <Button
                  onClick={handleClose}
                  disabled={verifying}
                  data-testid="account-lifecycle-cancel"
                >
                  取消
                </Button>
                <Button
                  type="primary"
                  danger={isDelete}
                  loading={verifying}
                  disabled={!currentPassword}
                  style={
                    !isDelete && currentPassword
                      ? { background: "#d97706", borderColor: "#d97706" }
                      : undefined
                  }
                  data-testid="account-lifecycle-verify-button"
                  onClick={() => void handleVerifyIdentity()}
                >
                  验证身份并继续
                </Button>
              </div>
            </>
          )}

          {!summaryLoading && !summary && (
            <div className="flex justify-end pt-1">
              <Button onClick={handleClose} data-testid="account-lifecycle-cancel">
                关闭
              </Button>
            </div>
          )}
        </>
      )}

      {step === "confirm_text" && confirmation && (
        <>
          <Alert
            type={isDelete ? "error" : "warning"}
            showIcon
            icon={
              isDelete ? (
                <ShieldAlert size={16} aria-hidden="true" />
              ) : (
                <AlertTriangle size={16} aria-hidden="true" />
              )
            }
            data-testid="account-lifecycle-ttl-banner"
            title={
              remainingSeconds > 0
                ? `身份已验证，请在 ${formatDuration(remainingSeconds)} 内完成确认`
                : "单次确认凭证已过期，请返回重新验证密码"
            }
            description={
              summary
                ? `范围版本 ${confirmation.scopeVersion}。该凭证为单次有效${
                    isEphemeral ? "的单进程凭证，若服务重启需重新验证" : ""
                  }。`
                : `范围版本 ${confirmation.scopeVersion}。该凭证仅可使用一次。`
            }
          />

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor={confirmInputId}
              className="text-[13px] leading-5"
              style={{ color: "var(--ds-text-primary)" }}
            >
              请输入{" "}
              <code
                className="rounded px-1.5 py-0.5 font-mono text-[13px] font-semibold"
                style={{
                  background: "var(--ds-surface-subtle, var(--surface-hover))",
                }}
                data-testid="account-lifecycle-required-text"
              >
                {confirmation.confirmText}
              </code>{" "}
              以确认执行
            </label>
            <Input
              id={confirmInputId}
              autoComplete="off"
              placeholder={confirmation.confirmText}
              value={confirmInput}
              disabled={executing}
              data-testid="account-lifecycle-confirm-input"
              onChange={(event) => setConfirmInput(event.target.value)}
            />
          </div>

          <div className="flex justify-end gap-2 pt-1">
            <Button
              onClick={handleClose}
              disabled={executing}
              data-testid="account-lifecycle-cancel"
            >
              取消
            </Button>
            {remainingSeconds <= 0 && (
              <Button
                onClick={() =>
                  resetToStepOne("单次确认凭证已过期，请重新验证密码。", false)
                }
                data-testid="account-lifecycle-restart-button"
              >
                重新验证
              </Button>
            )}
            <Button
              type="primary"
              danger={isDelete}
              loading={executing}
              disabled={executeButtonDisabled}
              style={
                !isDelete && !executeButtonDisabled
                  ? { background: "#d97706", borderColor: "#d97706" }
                  : undefined
              }
              data-testid="account-lifecycle-submit-button"
              onClick={() => void handleExecute()}
            >
              {isDelete ? "确认注销账号" : "确认清除个人数据"}
            </Button>
          </div>
        </>
      )}

      {step === "result" && clearResult && (
        <>
          {clearResult.status === "completed" ? (
            <Alert
              type="success"
              showIcon
              icon={<CheckCircle2 size={16} aria-hidden="true" />}
              title="个人数据已清除"
              description="已清除你名下的个人业务数据与对话记录。你的账号身份、登录状态、协议同意凭证以及语言与外观偏好仍已保留。"
              data-testid="account-lifecycle-result-completed"
            />
          ) : (
            <Alert
              type="warning"
              showIcon
              title="数据库记录已清除，部分附加清理已延后"
              description={
                <div className="space-y-1.5 text-[12px] leading-5">
                  <p className="m-0">
                    你的账号身份、登录状态、协议同意凭证及外观偏好已保留，但以下步骤尚未完成物理清理，请勿将其视为已彻底删除：
                  </p>
                  <ul
                    className="m-0 list-disc space-y-0.5 pl-4"
                    data-testid="account-lifecycle-deferred-steps"
                  >
                    {clearResult.deferred_steps.map((deferred) => (
                      <li key={deferred}>{formatDeferredStep(deferred)}</li>
                    ))}
                  </ul>
                </div>
              }
              data-testid="account-lifecycle-result-deferred"
            />
          )}

          <div className="flex justify-end pt-1">
            <Button
              type="primary"
              onClick={handleClose}
              data-testid="account-lifecycle-done-button"
            >
              完成
            </Button>
          </div>
        </>
      )}

      {step === "unknown_outcome" && (
        <>
          <Alert
            type="warning"
            showIcon
            title="操作结果暂不可确认"
            description={
              unknownOutcomeMessage ??
              "请求未收到完整响应，请勿盲目重试。请先刷新页面核对当前会话与账号状态。"
            }
            data-testid="account-lifecycle-unknown-outcome"
          />
          <div className="flex justify-end pt-1">
            <Button
              type="primary"
              onClick={handleClose}
              data-testid="account-lifecycle-done-button"
            >
              我知道了
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

/**
 * 云端账号生命周期双步骤确认弹窗（保留账号清除个人数据 / 永久注销账号）。
 *
 * 关闭时卸载内部内容组件，确保密码与单次确认凭证只存在于弹窗打开期间的内存状态中，
 * 绝不写入 localStorage / sessionStorage。
 */
export function AccountLifecycleModal({
  open,
  mode,
  onClose,
  onDataCleared,
  onAccountDeleted,
}: AccountLifecycleModalProps) {
  const title = mode === "delete_account" ? "注销账号" : "清除个人数据";
  const [openSession, setOpenSession] = useState(0);
  const [prevOpen, setPrevOpen] = useState(open);
  if (open !== prevOpen) {
    setPrevOpen(open);
    if (open) {
      setOpenSession((value) => value + 1);
    }
  }

  return (
    <Modal
      centered
      destroyOnHidden
      footer={null}
      mask={{ closable: false }}
      open={open}
      title={title}
      width={560}
      styles={{
        body: { maxHeight: "72dvh", overflowY: "auto", paddingTop: 8 },
      }}
      onCancel={onClose}
    >
      {open ? (
        <AccountLifecycleModalBody
          key={`${mode}:${openSession}`}
          mode={mode}
          onClose={onClose}
          onDataCleared={onDataCleared}
          onAccountDeleted={onAccountDeleted}
        />
      ) : null}
    </Modal>
  );
}
