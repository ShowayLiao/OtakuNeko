"use client";

import type { ReactNode } from "react";

/**
 * F1 — 详情页的元信息标签与「标签/值」行。
 *
 * - `MetaTag`：中性配置标签（服务来源、工具数、只读/可写等）。
 * - `MetaRow`：标签左、值右的两端对齐行（MCP 详情）。
 * - `InlineMetaRow`：固定标签列、值左对齐的行（数据源详情）。
 *
 * 全部为纯表现组件，不依赖 store、网络或权限。
 */
export interface MetaTagProps {
  children: ReactNode;
  testId?: string;
  /** URL、工具名等机器可读值使用等宽字体。 */
  mono?: boolean;
}

export function MetaTag({ children, testId, mono = false }: MetaTagProps) {
  return (
    <span
      data-testid={testId}
      className={`rounded-md px-1.5 py-0.5 text-xs leading-5 ${mono ? "font-mono" : ""}`}
      style={{
        background: "var(--surface-hover)",
        color: "var(--ds-text-secondary)",
      }}
    >
      {children}
    </span>
  );
}

export interface MetaRowProps {
  label: string;
  value: ReactNode;
  testId?: string;
}

/** 两端对齐的标签/值行。 */
export function MetaRow({ label, value, testId }: MetaRowProps) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
      <span style={{ color: "var(--ds-text-secondary)" }}>{label}</span>
      <span
        data-testid={testId}
        className="break-all text-right"
        style={{ color: "var(--ds-text-primary)" }}
      >
        {value}
      </span>
    </div>
  );
}

/** 固定标签列、值左对齐的标签/值行。 */
export function InlineMetaRow({ label, value, testId }: MetaRowProps) {
  return (
    <div className="flex flex-wrap items-baseline gap-2 text-sm">
      <span
        className="w-24 shrink-0 text-xs"
        style={{ color: "var(--ds-text-tertiary)" }}
      >
        {label}
      </span>
      <span data-testid={testId}>{value}</span>
    </div>
  );
}
