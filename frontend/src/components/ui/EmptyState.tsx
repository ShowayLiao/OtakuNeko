"use client";

import type { ReactNode } from "react";
import {
  NekoMascot,
  type NekoActionKey,
  type NekoPlayMode,
} from "@/components/brand";

/**
 * F1 — 两个域共用的空状态。
 *
 * - `line`：列表区块的一行次要提示（AI 控制台）；
 * - `compact`：带可选操作的单行空状态（设置页）；
 * - `banner`：NekoMeow 圆角凹槽提示条（36px 小猫 + 文案 + 可选操作）。
 *
 * 纯表现组件：不判断数据是否存在，由调用方决定是否渲染。
 */
export interface EmptyStateProps {
  children: ReactNode;
  testId?: string;
  action?: ReactNode;
  className?: string;
  variant?: "line" | "compact" | "banner";
  /** 可选 NekoMeow 动作（仅在 banner 或显式传入时展示）。 */
  mascot?: NekoActionKey;
  /** 可选动作播放模式；默认遵循素材建议或静态。 */
  mascotPlay?: NekoPlayMode;
}

export function EmptyState({
  children,
  testId,
  action,
  className = "",
  variant = "line",
  mascot,
  mascotPlay = "still",
}: EmptyStateProps) {
  if (variant === "banner" || mascot !== undefined) {
    return (
      <div
        data-testid={testId}
        className={`flex flex-wrap items-center justify-center gap-3 px-4 py-3 text-[13px] ${className}`}
        style={{
          borderRadius: "var(--ds-radius-lg)",
          background: "var(--ds-surface-track)",
          color: "var(--ds-text-primary)",
        }}
      >
        <NekoMascot
          action={mascot ?? "tilt"}
          play={mascotPlay}
          size={36}
          decorative
        />
        <span className="min-w-0 text-center sm:text-left">{children}</span>
        {action}
      </div>
    );
  }

  if (variant === "compact") {
    return (
      <div
        data-testid={testId}
        className={`flex flex-wrap items-center justify-center gap-x-3 gap-y-2 py-6 text-center text-[13px] ${className}`}
        style={{ color: "var(--ds-text-tertiary)" }}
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
      style={{ color: "var(--ds-text-tertiary)" }}
    >
      {children}
    </p>
  );
}
