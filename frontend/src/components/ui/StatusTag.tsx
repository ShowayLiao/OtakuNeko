"use client";

import type { ReactNode } from "react";
import { theme } from "antd";

/**
 * F1 — 中性/状态标签。领域页面把状态映射为 tone，本组件只负责统一的
 * 尺寸、圆角、底色与文字色，不导入任何领域标签表。
 */
export type StatusTone = "neutral" | "success" | "warning" | "error" | "info";

export interface StatusTagProps {
  children: ReactNode;
  tone?: StatusTone;
  testId?: string;
}

export function StatusTag({
  children,
  tone = "neutral",
  testId,
}: StatusTagProps) {
  const { token } = theme.useToken();
  const color =
    tone === "success"
      ? token.colorSuccess
      : tone === "warning"
        ? token.colorWarning
        : tone === "error"
          ? token.colorError
          : tone === "info"
            ? token.colorPrimary
            : token.colorTextSecondary;

  return (
    <span
      data-testid={testId}
      className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs leading-5"
      style={{ background: "var(--surface-hover)", color }}
    >
      {children}
    </span>
  );
}
