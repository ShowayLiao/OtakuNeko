"use client";

import type { ComponentProps, ReactNode } from "react";
import { useId, useState } from "react";
import { Switch, theme } from "antd";
import { ChevronDown, type LucideIcon } from "lucide-react";
import {
  ConsolePageHeader,
  ConsoleScrollPage,
  type ConsolePageHeaderProps,
} from "@/features/AIConsole/ConsolePage";
import { EmptyState } from "@/components/ui/EmptyState";

/**
 * 设置页共享排版组件。
 *
 * 设置正文使用统一的 800px 居中宽度；分组与设置行只靠轻量分割线组织，
 * 不再为每个设置项包裹独立卡片。颜色统一读取 globals.css 的语义化
 * surface token，随明暗模式切换，不与主题强调色耦合。
 */

export type SettingsWidth = "standard" | "wide";

export interface SettingsLayoutProps {
  children: ReactNode;
  /** standard = 普通设置正文（800px）；wide = 复杂管理页面。 */
  width?: SettingsWidth;
}

/** 设置正文容器：整页滚动、内容水平居中。 */
export function SettingsLayout({ children, width = "standard" }: SettingsLayoutProps) {
  return <ConsoleScrollPage width={width}>{children}</ConsoleScrollPage>;
}

export interface SettingsPageHeaderProps extends ConsolePageHeaderProps {
  /** 可选的页面标识图标，与左侧设置导航的图标保持一致。 */
  icon?: LucideIcon;
}

/** 设置页标题：与 console 其他页面共用同一标题层级。 */
export function SettingsPageHeader({ icon: Icon, title, ...props }: SettingsPageHeaderProps) {
  if (!Icon) return <ConsolePageHeader title={title} {...props} />;

  return (
    <ConsolePageHeader
      {...props}
      title={
        <span className="flex items-center gap-3">
          <span
            aria-hidden="true"
            className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border"
            style={{
              color: "var(--ds-accent-text)",
              background: "var(--ds-accent-bg)",
              borderColor: "var(--ds-accent-border)",
            }}
          >
            <Icon size={21} />
          </span>
          <span>{title}</span>
        </span>
      }
    />
  );
}

export interface SettingsPanelProps {
  children: ReactNode;
  className?: string;
}

/** 设置面板：用轻边框与圆角把一组相关设置收拢为一张卡片。 */
export function SettingsPanel({ children, className = "" }: SettingsPanelProps) {
  return (
    <div
      className={`overflow-hidden rounded-2xl border ${className}`}
      style={{
        borderColor: "var(--border-subtle)",
        background: "var(--ds-surface-raised)",
        boxShadow: "var(--ds-shadow-card)",
      }}
    >
      {children}
    </div>
  );
}

export interface SettingsSectionProps {
  title: ReactNode;
  description?: ReactNode;
  extra?: ReactNode;
  children?: ReactNode;
  className?: string;
}

/** 设置分组：标题 + 可选说明 + 内容，分组之间留出间距。 */
export function SettingsSection({
  title,
  description,
  extra,
  children,
  className = "",
}: SettingsSectionProps) {
  const headingId = useId();

  return (
    <section
      aria-labelledby={headingId}
      className={`mb-8 last:mb-0 ${className}`}
    >
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <div className="min-w-0">
          <h2
            id={headingId}
            className="text-[15px] font-semibold leading-6"
            style={{ color: "var(--text-primary)" }}
          >
            {title}
          </h2>
          {description && (
            <p
              className="mt-1 text-[13px] leading-5"
              style={{ color: "var(--text-secondary)" }}
            >
              {description}
            </p>
          )}
        </div>
        {extra && <div className="flex shrink-0 items-center gap-2">{extra}</div>}
      </div>
      {children}
    </section>
  );
}

export interface SettingsRowProps {
  title: ReactNode;
  description?: ReactNode;
  /** 右侧控件；开关、按钮等由调用方决定。 */
  control?: ReactNode;
  children?: ReactNode;
  className?: string;
  /** 并排而非居中对齐，适合多行说明。 */
  align?: "center" | "start";
}

/** 单列设置行：左侧名称与辅助说明，右侧控件，行与行之间仅一条轻分割线。 */
export function SettingsRow({
  title,
  description,
  control,
  children,
  className = "",
  align = "center",
}: SettingsRowProps) {
  return (
    <div
      className={`flex justify-between gap-x-6 gap-y-2 border-b py-3.5 last:border-b-0 ${
        align === "start" ? "items-start" : "items-center"
      } ${className}`}
      style={{ borderColor: "var(--border-subtle)" }}
    >
      <div className="min-w-0">
        <div className="text-sm leading-6" style={{ color: "var(--text-primary)" }}>
          {title}
        </div>
        {description && (
          <div
            className="mt-0.5 text-[13px] leading-5"
            style={{ color: "var(--text-secondary)" }}
          >
            {description}
          </div>
        )}
      </div>
      {(control || children) && (
        <div className="flex shrink-0 items-center gap-3">
          {control}
          {children}
        </div>
      )}
    </div>
  );
}

/** 尺寸统一的开关：设置行右侧固定使用同一种开关规格。 */
export function SettingsSwitch(props: ComponentProps<typeof Switch>) {
  return <Switch className="shrink-0" {...props} />;
}

export interface SettingsKeyValueProps {
  items: Array<{ label: ReactNode; value: ReactNode }>;
  className?: string;
}

/** 只读信息列表：用于把结构化信息以「名称 — 值」呈现，替代原始 JSON。 */
export function SettingsKeyValue({ items, className = "" }: SettingsKeyValueProps) {
  return (
    <dl className={`grid gap-x-6 gap-y-2 sm:grid-cols-[max-content_minmax(0,1fr)] ${className}`}>
      {items.map((item, index) => (
        <div key={index} className="contents">
          <dt className="text-[13px] leading-5" style={{ color: "var(--text-secondary)" }}>
            {item.label}
          </dt>
          <dd className="m-0 text-[13px] leading-5" style={{ color: "var(--text-primary)" }}>
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export interface AdvancedSettingsDisclosureProps {
  children: ReactNode;
  /** 折叠标题，默认「高级信息」。 */
  title?: ReactNode;
  defaultOpen?: boolean;
  className?: string;
}

/** 默认折叠的高级信息区：版本、更新时间等技术细节收纳于此。 */
export function AdvancedSettingsDisclosure({
  children,
  title = "高级信息",
  defaultOpen = false,
  className = "",
}: AdvancedSettingsDisclosureProps) {
  const { token } = theme.useToken();
  const [open, setOpen] = useState(defaultOpen);
  const contentId = useId();

  return (
    <div className={className}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex min-h-8 items-center gap-1.5 rounded-lg py-1 text-[13px] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2"
        style={{
          color: token.colorTextSecondary,
          transition: "color var(--ds-motion-fast) var(--ds-ease-standard)",
        }}
      >
        <ChevronDown
          size={14}
          aria-hidden="true"
          style={{
            transform: open ? "rotate(180deg)" : undefined,
            transition: "transform var(--ds-motion-fast) var(--ds-ease-standard)",
          }}
        />
        <span>{title}</span>
      </button>
      {open && (
        <div
          id={contentId}
          className="mt-2 rounded-lg border p-3.5 md:p-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          {children}
        </div>
      )}
    </div>
  );
}

export interface CompactEmptyStateProps {
  children: ReactNode;
  testId?: string;
  action?: ReactNode;
  className?: string;
}

/** 轻量空状态：保持一行高度，不用大块占位容器。 */
export function CompactEmptyState({
  children,
  testId,
  action,
  className = "",
}: CompactEmptyStateProps) {
  return (
    <EmptyState variant="compact" testId={testId} action={action} className={className}>
      {children}
    </EmptyState>
  );
}
