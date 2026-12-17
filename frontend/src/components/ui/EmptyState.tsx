"use client";

import type { ReactNode } from "react";
import { theme } from "antd";

/**
 * F1 — 两个域共用的空状态。
 *
 * - `line`：列表区块的一行次要提示（AI 控制台）；
 * - `compact`：带可选操作的单行空状态（设置页）。
 *
 * 纯表现组件：不判断数据是否存在，由调用方决定是否渲染。
 */
export interface EmptyStateProps {
  children: ReactNode;
  testId?: string;
  action?: ReactNode;
  className?: string;
  variant?: "line" | "compact";
}

export function EmptyState({
  children,
  testId,
  action,
  className = "",
  variant = "line",
}: EmptyStateProps) {
  const { token } = theme.useToken();

  if (variant === "compact") {
    return (
      <div
        data-testid={testId}
        className={`flex flex-wrap items-center justify-center gap-x-3 gap-y-2 py-6 text-center text-[13px] ${className}`}
        style={{ color: token.colorTextTertiary }}
      >
        <span>{children}</span>
        {action}
      </div>
    );
  }

  return (
    <p
      data-testid={testId}
      className={`py-6 text-center text-[13px] ${className}`}
      style={{ color: token.colorTextTertiary }}
    >
      {children}
    </p>
  );
}
