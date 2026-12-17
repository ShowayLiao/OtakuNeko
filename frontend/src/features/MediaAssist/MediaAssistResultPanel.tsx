"use client";

import { Button, Spin } from "antd";
import { X } from "lucide-react";
import type { ReactNode } from "react";

export type MediaAssistPanelStatus = "loading" | "error" | "success";

export interface MediaAssistResultPanelProps {
  title: string;
  status: MediaAssistPanelStatus;
  /** Required while `status` is "error"; ignored otherwise. */
  errorMessage?: string | null;
  onRetry: () => void;
  onClose: () => void;
  /** Success content; the panel owns only the shared chrome and states. */
  children?: ReactNode;
}

/**
 * Shared inline panel for the media AI features. It deliberately does not own
 * request state: the parent decides which feature is expanded and keeps one
 * independent request/result per feature.
 */
export function MediaAssistResultPanel({
  title,
  status,
  errorMessage,
  onRetry,
  onClose,
  children,
}: MediaAssistResultPanelProps) {
  return (
    <section
      className="media-detail__assist-panel"
      aria-label={title}
      data-status={status}
    >
      <div className="media-detail__assist-panel-head">
        <span className="media-detail__assist-panel-title">{title}</span>
        <button
          type="button"
          className="media-detail__assist-panel-close"
          aria-label={`关闭${title}`}
          onClick={onClose}
        >
          <X size={14} aria-hidden="true" />
        </button>
      </div>
      <div className="media-detail__assist-panel-body">
        {status === "loading" ? (
          <div
            className="media-detail__assist-panel-loading"
            role="status"
            aria-live="polite"
          >
            <Spin size="small" />
            <span>正在生成，请稍候…</span>
          </div>
        ) : status === "error" ? (
          <div className="media-detail__assist-panel-error" role="alert">
            <p className="media-detail__assist-error">
              {errorMessage ?? "AI 请求失败，请重试。"}
            </p>
            <Button type="primary" size="small" onClick={onRetry}>
              重试
            </Button>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
