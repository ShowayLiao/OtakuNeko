"use client";

import type { CSSProperties, MouseEvent, ReactNode } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { EmptyState } from "@/components/ui/EmptyState";

/**
 * AI 控制台右侧正文的共享排版组件。
 * 统一内容宽度、标题层级、返回入口与轻量卡片，避免各功能模块各自
 * 发明一套页面框架。
 */

const MAX_WIDTH = {
  standard: 800,
  wide: 1120,
} as const;

export interface ConsoleScrollPageProps {
  children: ReactNode;
  width?: keyof typeof MAX_WIDTH;
}

/** 常规内容页：整页高度内滚动，内容水平居中。 */
export function ConsoleScrollPage({
  children,
  width = "standard",
}: ConsoleScrollPageProps) {
  return (
    <div className="h-full overflow-y-auto overscroll-contain">
      <div
        className="mx-auto w-full px-4 py-6 md:px-8 md:py-8"
        style={{ maxWidth: MAX_WIDTH[width] }}
      >
        {children}
      </div>
    </div>
  );
}

export interface ConsolePageHeaderProps {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  back?: {
    href: string;
    label: string;
    onClick?: (event: MouseEvent<HTMLAnchorElement>) => void;
  };
}

export function ConsolePageHeader({
  title,
  subtitle,
  actions,
  back,
}: ConsolePageHeaderProps) {
  return (
    <header className="mb-7">
      {back && (
        <Link
          href={back.href}
          onClick={back.onClick}
          className="mb-4 inline-flex min-h-8 items-center gap-1.5 rounded-lg pr-2 text-sm transition-colors hover:underline focus-visible:outline-2 focus-visible:outline-offset-2"
          style={{ color: "var(--text-secondary)" }}
        >
          <ArrowLeft size={16} aria-hidden="true" />
          <span>{back.label}</span>
        </Link>
      )}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1
            className="text-[24px] font-semibold leading-8 tracking-tight"
            style={{ color: "var(--text-primary)" }}
          >
            {title}
          </h1>
          {subtitle && (
            <p
              className="mt-1.5 max-w-[64ch] text-[13px] leading-5"
              style={{ color: "var(--text-secondary)" }}
            >
              {subtitle}
            </p>
          )}
        </div>
        {actions && (
          <div className="flex shrink-0 flex-wrap items-center gap-2 pt-0.5">
            {actions}
          </div>
        )}
      </div>
    </header>
  );
}

export interface ConsoleSectionHeaderProps {
  title: ReactNode;
  meta?: ReactNode;
  extra?: ReactNode;
  className?: string;
}

/** 分组标题行：左侧标题与数量/标签，右侧可放次要操作。 */
export function ConsoleSectionHeader({
  title,
  meta,
  extra,
  className = "",
}: ConsoleSectionHeaderProps) {
  return (
    <div
      className={`mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 ${className}`}
    >
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
        <h2
          className="text-base font-semibold"
          style={{ color: "var(--text-primary)" }}
        >
          {title}
        </h2>
        {meta && (
          <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
            {meta}
          </span>
        )}
      </div>
      {extra && <div className="flex items-center gap-2">{extra}</div>}
    </div>
  );
}

export interface ConsoleCardProps {
  children: ReactNode;
  className?: string;
  padding?: "none" | "sm" | "md";
  /** 选中态：仅用细主色边框与极浅主色底，保持卡片主体为中性 Surface。 */
  selected?: boolean;
  style?: CSSProperties;
}

/** 列表与详情共用的轻量卡片：细边框 + 圆角，不使用重阴影。 */
export function ConsoleCard({
  children,
  className = "",
  padding = "md",
  selected = false,
  style,
}: ConsoleCardProps) {
  const paddingClass =
    padding === "none" ? "" : padding === "sm" ? "p-3 md:p-4" : "p-4 md:p-5";

  return (
    <div
      className={`rounded-xl border transition-colors ${paddingClass} ${className}`}
      style={{
        borderColor: selected
          ? "var(--ant-color-primary, #0072f5)"
          : "var(--border-subtle)",
        background: selected
          ? "var(--ant-color-primary-bg, rgba(0, 114, 245, 0.08))"
          : "var(--surface-main)",
        ...style,
      }}
    >
      {children}
    </div>
  );
}

export interface ConsoleEmptyHintProps {
  children: ReactNode;
  testId?: string;
  className?: string;
}

/** 列表区块的空状态提示：一行次要文字，不额外包裹大块容器。 */
export function ConsoleEmptyHint({
  children,
  testId,
  className = "",
}: ConsoleEmptyHintProps) {
  return (
    <EmptyState testId={testId} className={className}>
      {children}
    </EmptyState>
  );
}
