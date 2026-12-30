"use client";

import type { ReactNode } from "react";
import { AlertCircle, X } from "lucide-react";

import styles from "./ChatErrorNotice.module.css";

export interface ChatErrorFeedback {
  message: string;
  code?: string | null;
  detail?: string | null;
}

interface ChatErrorNoticeProps extends ChatErrorFeedback {
  role?: "alert" | "status";
  onDismiss?: () => void;
  action?: ReactNode;
  className?: string;
  bottomMargin?: boolean;
}

/**
 * 统一的聊天错误反馈卡片。
 *
 * 用于消息流内失败的 Run 与输入框上方请求级错误，展示可读说明及安全的
 * 错误代码 / HTTP 状态 / 预算维度，避免暴露原始堆栈或刺眼的红框。
 */
export function ChatErrorNotice({
  message,
  code = null,
  detail = null,
  role = "alert",
  onDismiss,
  action,
  className,
  bottomMargin = false,
}: ChatErrorNoticeProps) {
  const codeText = code && code.trim().length > 0 ? code.trim() : null;
  const detailText = detail && detail.trim().length > 0 ? detail.trim() : null;
  const badgeText =
    codeText && detailText
      ? `错误码: ${codeText} · ${detailText}`
      : codeText
        ? `错误码: ${codeText}`
        : detailText
          ? detailText
          : null;

  const classes = [
    styles.notice,
    bottomMargin ? styles.noticeWithMargin : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div role={role} className={classes} data-testid="chat-error-notice">
      <AlertCircle size={16} strokeWidth={1.75} className={styles.icon} aria-hidden="true" />
      <div className={styles.body}>
        <span className={styles.message}>{message}</span>
        {badgeText ? (
          <div className={styles.meta}>
            <span className={styles.codeBadge} data-testid="chat-error-code">
              {badgeText}
            </span>
          </div>
        ) : null}
        {action ? <div className={styles.action}>{action}</div> : null}
      </div>
      {onDismiss ? (
        <button
          type="button"
          className={styles.dismiss}
          aria-label="关闭错误提示"
          onClick={onDismiss}
        >
          <X size={14} strokeWidth={1.75} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}
