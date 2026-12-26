"use client";

import { Button, theme } from "antd";
import { Check } from "lucide-react";
import type { ReactNode } from "react";
import {
  DEFAULT_PRIMARY_COLOR,
  THEME_COLORS,
  accentForeground,
  isThemeColorActive,
  resolveThemeColorHex,
} from "@/lib/themeColors";
import {
  AppearanceModePreview,
  type AppearanceMode,
} from "./components/AppearancePreview";
import {
  SettingsHelpButton,
  SettingsSection,
  type SettingsControlProps,
} from "./components/SettingsPrimitives";

export type BackendTheme = "system" | "light" | "dark";

export interface AppearanceValue {
  appearance: AppearanceMode;
  primaryColor: string;
}

export interface AppearanceDraftDiff {
  appearance?: { from: AppearanceMode; to: AppearanceMode };
  primaryColor?: { from: string; to: string };
}

export const APPEARANCE_ALLOWED_FIELDS = ["appearance", "primaryColor"] as const;
export type AppearanceEditableField = (typeof APPEARANCE_ALLOWED_FIELDS)[number];

export const APPEARANCE_MODE_OPTIONS: ReadonlyArray<{
  value: AppearanceMode;
  label: string;
}> = [
  { value: "light", label: "浅色" },
  { value: "dark", label: "深色" },
  { value: "auto", label: "跟随系统" },
];

export const APPEARANCE_FIELD_LABELS: Readonly<Record<AppearanceEditableField, string>> = {
  appearance: "显示模式",
  primaryColor: "主题颜色",
};

/** 边界映射：前端 `appearance`（auto/light/dark）↔ 后端 `theme`（system/light/dark）。 */
export function appearanceToBackendTheme(appearance: AppearanceMode): BackendTheme {
  return appearance === "auto" ? "system" : appearance;
}

export function backendThemeToAppearance(themeValue: BackendTheme): AppearanceMode {
  return themeValue === "system" ? "auto" : themeValue;
}

export function formatAppearanceLabel(mode: AppearanceMode): string {
  if (mode === "light") return "浅色";
  if (mode === "dark") return "深色";
  return "跟随系统";
}

export function formatPrimaryColorLabel(color: string): string {
  const matched = THEME_COLORS.find((option) => isThemeColorActive(color, option));
  return matched ? matched.name : color;
}

export function isSameAppearanceValue(a: AppearanceValue, b: AppearanceValue): boolean {
  return (
    a.appearance === b.appearance &&
    resolveThemeColorHex(a.primaryColor).toLowerCase() ===
      resolveThemeColorHex(b.primaryColor).toLowerCase()
  );
}

export function computeAppearanceDiff(
  saved: AppearanceValue,
  draft: AppearanceValue,
): AppearanceDraftDiff {
  const diff: AppearanceDraftDiff = {};
  if (saved.appearance !== draft.appearance) {
    diff.appearance = { from: saved.appearance, to: draft.appearance };
  }
  if (
    resolveThemeColorHex(saved.primaryColor).toLowerCase() !==
    resolveThemeColorHex(draft.primaryColor).toLowerCase()
  ) {
    diff.primaryColor = { from: saved.primaryColor, to: draft.primaryColor };
  }
  return diff;
}

export function hasAppearanceDiff(diff: AppearanceDraftDiff): boolean {
  return Boolean(diff.appearance || diff.primaryColor);
}

/**
 * 严格校验 AI 草稿补丁：
 * - 拒绝非对象、空补丁与任何不在 `allowedFields` 白名单内的字段；
 * - 仅允许合法的显示模式与 `THEME_COLORS` 预设品牌色枚举。
 */
export function sanitizeAppearancePatch(
  patch: unknown,
  allowedFields: readonly string[],
): Partial<AppearanceValue> | null {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) return null;
  const record = patch as Record<string, unknown>;
  const allowed = new Set(allowedFields);
  const next: Partial<AppearanceValue> = {};

  for (const [key, raw] of Object.entries(record)) {
    if (!allowed.has(key)) return null;
    if (key === "appearance") {
      if (raw === "light" || raw === "dark" || raw === "auto") {
        next.appearance = raw;
      } else if (raw === "system") {
        next.appearance = "auto";
      } else {
        return null;
      }
    } else if (key === "primaryColor") {
      if (typeof raw !== "string") return null;
      const option = THEME_COLORS.find(
        (candidate) => candidate.value === raw || isThemeColorActive(raw, candidate),
      );
      if (!option) return null;
      next.primaryColor = option.value;
    } else {
      return null;
    }
  }

  return Object.keys(next).length > 0 ? next : null;
}

export interface AppearanceControlProps
  extends SettingsControlProps<AppearanceValue, AppearanceDraftDiff> {
  /** `page` 用于设置中心，`compact` 用于对话/新手引导卡片。 */
  layout?: "page" | "compact";
  /** 显示模式分组说明文案（`page` 默认提示即时生效，草稿模式由宿主传入）。 */
  modeDescription?: ReactNode;
  /** 是否显示「恢复默认」按钮（默认 true）。 */
  showResetDefault?: boolean;
  /** 是否显示问号帮助按钮（默认 false，由页面或卡片标题按需开启）。 */
  showHelpButton?: boolean;
  /** 单独禁用显示模式选择器（例如主题保存状态未确认时）。 */
  modeDisabled?: boolean;
  /** 单独禁用主题色选择器（例如颜色保存状态未确认时）。 */
  colorDisabled?: boolean;
  /** 显示模式下方附加区域（如未确认重试状态）。 */
  modeFooter?: ReactNode;
  /** 主题色下方附加区域（如未确认重试状态）。 */
  colorFooter?: ReactNode;
  /** 预览色值覆盖（仅用于高亮选中态，不产生任何副作用）。 */
  previewAccentColor?: string;
}

/**
 * 纯受控外观控件（RFC-67 §2）。
 *
 * 供设置中心（`AppearanceSettings`）与对话/新手引导卡片
 * （`AppearanceSettingsCard`）共同复用：
 * - 不自行写入 `localStorage`；
 * - 不自行发起任何网络请求；
 * - 不依赖路由、侧栏或全局页面布局。
 */
export function AppearanceControl({
  value,
  readOnly = false,
  disabled = false,
  validationErrors,
  onChange,
  helpTopicId = "help.appearance",
  targetId = "general.appearance",
  className = "",
  layout = "page",
  modeDescription,
  showResetDefault = true,
  showHelpButton = false,
  modeDisabled = false,
  colorDisabled = false,
  modeFooter,
  colorFooter,
  previewAccentColor,
}: AppearanceControlProps) {
  const { token } = theme.useToken();
  const accentColor = previewAccentColor ?? token.colorPrimary;
  const isModeDisabled = readOnly || disabled || modeDisabled;
  const isColorDisabled = readOnly || disabled || colorDisabled;
  const isCompact = layout === "compact";

  const helpButton = showHelpButton ? (
    <SettingsHelpButton
      topicId={helpTopicId}
      title="外观设置说明"
      content="显示模式可切换浅色、深色或跟随系统；主题颜色仅改变界面强调色与图标主色。在对话卡片中调整仅产生实时预览，点击「确认应用」后才会保存。"
      ariaLabel="查看外观设置帮助"
    />
  ) : null;

  const modeGroup = (
    <>
      <div
        role="radiogroup"
        aria-label="显示模式"
        className={`grid grid-cols-3 ${isCompact ? "gap-2" : "gap-3"}`}
      >
        {APPEARANCE_MODE_OPTIONS.map(({ value: modeValue, label }) => (
          <AppearanceModePreview
            key={modeValue}
            mode={modeValue}
            label={label}
            selected={value.appearance === modeValue}
            accentColor={accentColor}
            disabled={isModeDisabled}
            onSelect={() => {
              if (isModeDisabled) return;
              onChange({ ...value, appearance: modeValue });
            }}
          />
        ))}
      </div>
      {validationErrors?.appearance ? (
        <p role="alert" className="mt-2 text-xs" style={{ color: "var(--ds-error, #dc2626)" }}>
          {validationErrors.appearance}
        </p>
      ) : null}
      {modeFooter}
    </>
  );

  const colorSwatches = (
    <>
      <div className={`flex flex-wrap ${isCompact ? "gap-x-1.5 gap-y-3" : "gap-x-2 gap-y-4"}`}>
        {THEME_COLORS.map((option) => {
          const selected = isThemeColorActive(value.primaryColor, option);
          return (
            <button
              key={option.value}
              type="button"
              aria-label={`${option.name}主题色`}
              aria-pressed={selected}
              disabled={isColorDisabled}
              onClick={() => {
                if (isColorDisabled) return;
                onChange({ ...value, primaryColor: option.value });
              }}
              className={`group flex flex-col items-center gap-1.5 rounded-lg pt-1 pb-0.5 focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-60 ${
                isCompact ? "w-[60px]" : "w-[72px] gap-2"
              }`}
              style={{ outlineColor: token.colorPrimaryText }}
            >
              <span
                aria-hidden="true"
                className={`flex items-center justify-center rounded-full transition-opacity group-hover:opacity-80 ${
                  isCompact ? "h-7 w-7" : "h-8 w-8"
                }`}
                style={{
                  background: option.hex,
                  color: accentForeground(option.hex),
                  boxShadow: selected
                    ? `0 0 0 3px var(--ds-surface-main), 0 0 0 5px ${option.hex}`
                    : "inset 0 0 0 1px rgba(24, 42, 76, 0.12)",
                }}
              >
                {selected ? <Check size={isCompact ? 12 : 14} strokeWidth={3} /> : null}
              </span>
              <span
                className={`text-center text-xs leading-4 ${selected ? "font-medium" : ""}`}
                style={{
                  color: selected ? "var(--text-primary)" : "var(--text-secondary)",
                }}
              >
                {option.name}
              </span>
            </button>
          );
        })}
      </div>
      {validationErrors?.primaryColor ? (
        <p role="alert" className="mt-2 text-xs" style={{ color: "var(--ds-error, #dc2626)" }}>
          {validationErrors.primaryColor}
        </p>
      ) : null}
      {colorFooter}
    </>
  );

  const resetButton =
    showResetDefault && !readOnly ? (
      <Button
        type="text"
        size="small"
        disabled={isColorDisabled}
        className="!px-2 text-[13px]"
        onClick={() => {
          if (isColorDisabled) return;
          onChange({ ...value, primaryColor: DEFAULT_PRIMARY_COLOR });
        }}
      >
        恢复默认
      </Button>
    ) : null;

  if (isCompact) {
    return (
      <div
        data-target-id={targetId}
        data-testid="appearance-control"
        className={`flex flex-col gap-4 ${className}`}
      >
        <div>
          <div className="mb-2 flex items-center justify-between gap-2">
            <span
              className="text-[13px] font-medium leading-5"
              style={{ color: "var(--text-primary)" }}
            >
              显示模式
            </span>
            {helpButton}
          </div>
          {modeGroup}
        </div>
        <div>
          <div className="mb-2 flex items-center justify-between gap-2">
            <span
              className="text-[13px] font-medium leading-5"
              style={{ color: "var(--text-primary)" }}
            >
              主题颜色
            </span>
            {resetButton}
          </div>
          {colorSwatches}
        </div>
      </div>
    );
  }

  return (
    <div data-target-id={targetId} data-testid="appearance-control" className={className}>
      <SettingsSection
        title="显示模式"
        description={modeDescription ?? "更改后立即生效，并保存在此设备。"}
        extra={helpButton}
      >
        {modeGroup}
      </SettingsSection>

      <SettingsSection title="主题颜色" extra={resetButton}>
        {colorSwatches}
      </SettingsSection>
    </div>
  );
}
