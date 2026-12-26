"use client";

import type { ComponentProps, KeyboardEvent, ReactNode } from "react";
import { useEffect, useId, useRef, useState } from "react";
import { Popover, Switch, theme } from "antd";
import type { TooltipPlacement } from "antd/es/tooltip";
import { ChevronDown, CircleHelp, type LucideIcon } from "lucide-react";
import {
  ConsolePageHeader,
  ConsoleScrollPage,
  type ConsolePageHeaderProps,
} from "@/features/AIConsole/ConsolePage";
import { EmptyState } from "@/components/ui/EmptyState";

/**
 * 可独立挂载的设置控件通用契约（RFC-67 §2）。
 *
 * 控件层不自行依赖侧栏、顶栏、路由或全局页面布局，供设置页、
 * P2 对话内设置卡片（ChatSettingsCard）与引导步骤卡片（OnboardingStepCard）复用。
 */
export type SettingsValidationErrorMap = Partial<Record<string, string>>;

export interface SettingsControlProps<TValue, TDiff = Partial<TValue>> {
  /** 当前展示值（手动模式为已保存值，草稿模式为草稿值）。 */
  value: TValue;
  /** 最近一次已保存值（用于差异提示与撤销回滚）。 */
  savedValue?: TValue;
  /** 相对于 `savedValue` 的字段差异摘要（无草稿差异时可省略）。 */
  draftDiff?: TDiff;
  /** 只读态（例如历史消息回放或无编辑权限）。 */
  readOnly?: boolean;
  /** 禁用态（例如保存中或依赖未就绪）。 */
  disabled?: boolean;
  /** 字段级校验错误映射。 */
  validationErrors?: SettingsValidationErrorMap;
  /** 值变更回调（纯受控更新，是否落盘由宿主决定）。 */
  onChange: (nextValue: TValue) => void;
  /** 可选：用户显式请求「让 AI 帮我调整」时触发（绝不自动保存）。 */
  onRequestAiEdit?: (allowedFields?: readonly string[]) => void;
  /** 可选：用户在可信 UI 显式点击「确认应用」时触发。 */
  onConfirmApply?: () => void | Promise<void>;
  /** 可选：取消草稿/编辑时触发。 */
  onCancel?: () => void;
  /** 关联的共享帮助主题 ID（如 `help.appearance`）。 */
  helpTopicId?: string;
  /** 关联的稳定设置目标 ID（如 `general.appearance`）。 */
  targetId?: string;
  className?: string;
}

export interface SettingsPageTitleProps {
  /** 前段深墨色文字（如「模型」「外部」「外」）。 */
  lead: ReactNode;
  /** 后段跟随主题色的语义文字（如「管理」「链接」「观」）。 */
  accent: ReactNode;
  /** 是否在末尾点缀一颗小金星装饰（默认 true）。 */
  star?: boolean;
  /** 渲染标签，默认 h1；嵌入卡片时可设为 h2 / span。 */
  as?: "h1" | "h2" | "span";
  id?: string;
  className?: string;
}

/**
 * 双色语义连排页标题组件（#60 视觉规范）。
 *
 * 采用 A 版清晰无衬线字体，前段深墨色、后段跟随 `--ds-accent-text`，
 * 末尾装饰小金星 `aria-hidden="true"`，保持完整可选中文本与单一语义标题。
 */
export function SettingsPageTitle({
  lead,
  accent,
  star = true,
  as: Tag = "h1",
  id,
  className = "",
}: SettingsPageTitleProps) {
  return (
    <Tag
      id={id}
      className={`inline-flex items-baseline gap-0 text-[22px] font-semibold leading-tight tracking-tight md:text-[25px] ${className}`}
      style={{
        fontFamily:
          '"Segoe UI Variable Text", "Segoe UI", "Noto Sans SC", "PingFang SC", "Microsoft YaHei UI", system-ui, -apple-system, sans-serif',
      }}
    >
      <span style={{ color: "var(--ds-text-primary)" }}>{lead}</span>
      <span style={{ color: "var(--ds-accent-text)" }}>{accent}</span>
      {star && (
        <svg
          aria-hidden="true"
          focusable="false"
          viewBox="0 0 20 20"
          className="ml-1 inline-block h-3.5 w-3.5 shrink-0 -translate-y-2"
        >
          <path
            d="M10 1.5C10.8 6.4 13.6 9.2 18.5 10C13.6 10.8 10.8 13.6 10 18.5C9.2 13.6 6.4 10.8 1.5 10C6.4 9.2 9.2 6.4 10 1.5Z"
            fill="var(--nm-star, #FFE28C)"
          />
        </svg>
      )}
    </Tag>
  );
}

export interface SettingsHelpButtonProps {
  /** 共享帮助主题 ID（对应 RFC-67 §8）。 */
  topicId: string;
  /** 说明标题。 */
  title: ReactNode;
  /** 说明正文（面向用户，不含内部实现/凭据）。 */
  content: ReactNode;
  /** 无障碍按钮标签，默认「查看帮助说明」。 */
  ariaLabel?: string;
  placement?: TooltipPlacement;
  className?: string;
  testId?: string;
}

/**
 * 可独立挂载的通用问号帮助按钮（键盘可达、点击/聚焦弹出说明）。
 *
 * 阻止冒泡以免误触发所在设置行的点击跳转；按 Escape 关闭并将焦点归还触发按钮。
 */
export function SettingsHelpButton({
  topicId,
  title,
  content,
  ariaLabel,
  placement = "top",
  className = "",
  testId,
}: SettingsHelpButtonProps) {
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLSpanElement | null>(null);
  const restoreFocusOnCloseRef = useRef(false);
  const contentId = useId();

  useEffect(() => {
    if (!open) {
      if (restoreFocusOnCloseRef.current) {
        restoreFocusOnCloseRef.current = false;
        wrapperRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
      }
      return;
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        restoreFocusOnCloseRef.current = true;
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open]);

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      restoreFocusOnCloseRef.current = true;
      setOpen(false);
    }
  };

  return (
    <span
      ref={wrapperRef}
      className={`inline-flex shrink-0 ${className}`}
      onClick={(event) => event.stopPropagation()}
    >
      <Popover
        open={open}
        onOpenChange={setOpen}
        trigger="click"
        placement={placement}
        title={
          <span className="text-[13px] font-semibold" style={{ color: "var(--ds-text-primary)" }}>
            {title}
          </span>
        }
        content={
          <div
            id={contentId}
            data-help-topic={topicId}
            className="max-w-[280px] text-[12px] leading-5"
            style={{ color: "var(--ds-text-secondary)" }}
            onClick={(event) => event.stopPropagation()}
          >
            {content}
          </div>
        }
      >
        <button
          type="button"
          data-testid={testId ?? `settings-help-${topicId}`}
          data-help-topic={topicId}
          aria-label={ariaLabel ?? "查看帮助说明"}
          aria-expanded={open}
          aria-controls={open ? contentId : undefined}
          aria-haspopup="dialog"
          onClick={(event) => event.stopPropagation()}
          onKeyDown={handleKeyDown}
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-(--surface-hover) focus-visible:outline-2 focus-visible:outline-offset-2"
          style={{ color: "var(--ds-text-secondary)" }}
        >
          <CircleHelp size={15} aria-hidden="true" />
        </button>
      </Popover>
    </span>
  );
}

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
