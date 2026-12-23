"use client";

import { Button, Tag, message, theme } from "antd";
import { Check } from "lucide-react";
import type { ReactNode } from "react";
import { useRef, useState } from "react";
import { NekoMascot, NekoWordmark } from "@/components/brand";
import { useAppTheme } from "@/components/providers/LobeProvider";
import {
  DEFAULT_PRIMARY_COLOR,
  THEME_COLORS,
  accentForeground,
  isThemeColorActive,
} from "@/lib/themeColors";
import { idempotencyKeyFor } from "@/services/v2/http";
import { settingsService } from "@/services/v2/settings";
import {
  AppearanceModePreview,
  type AppearanceMode,
} from "./components/AppearancePreview";
import { SettingsSection, SettingsSwitch } from "./components/SettingsPrimitives";

const modes: ReadonlyArray<{ value: AppearanceMode; label: string }> = [
  { value: "light", label: "浅色" },
  { value: "dark", label: "深色" },
  { value: "auto", label: "跟随系统" },
];

export function AppearanceSettings() {
  const { appearance, setAppearance, primaryColor, setPrimaryColor } =
    useAppTheme();
  const { token } = theme.useToken();
  const writeKeys = useRef(new Map<string, string>());
  const themeIntent = useRef(0);
  const pendingTheme = useRef<{ value: "system" | "light" | "dark"; operation: string } | null>(null);
  const [pendingThemeOperation, setPendingThemeOperation] = useState<string | null>(null);
  const [themeSaving, setThemeSaving] = useState(false);
  const [previewChecked, setPreviewChecked] = useState(true);

  // 外观偏好以本设备保存的值为准，设置页只负责写入服务端记录，不在这里读取
  // 服务端值覆盖本地状态：侧栏主题切换只写本地，若此处用服务端旧值（如默认
  // system）覆盖，进入设置页就会把本地的深色改成浅色/跟随系统。

  const persistTheme = (pending: NonNullable<typeof pendingTheme.current>) => {
    setThemeSaving(true);
    const idempotencyKey = idempotencyKeyFor(writeKeys.current, pending.operation);
    void settingsService.update({ theme: pending.value }, { idempotencyKey }).then(() => {
      writeKeys.current.delete(pending.operation);
      if (pendingTheme.current?.operation === pending.operation) {
        pendingTheme.current = null;
        setPendingThemeOperation(null);
      }
    }).catch(() => {
      message.error("外观设置结果未确认。可重试同一请求，或刷新后重新读取设置。");
    }).finally(() => setThemeSaving(false));
  };

  const updateAppearance = (rawValue: string) => {
    const value = rawValue as AppearanceMode;
    setAppearance(value);
    const themeValue: "system" | "light" | "dark" = value === "auto" ? "system" : value;
    const operation = `settings:theme:${++themeIntent.current}:${themeValue}`;
    const pending = { value: themeValue, operation };
    pendingTheme.current = pending;
    setPendingThemeOperation(operation);
    persistTheme(pending);
  };

  const retryThemeUpdate = () => {
    if (pendingTheme.current) persistTheme(pendingTheme.current);
  };

  const previewRows: ReadonlyArray<{ label: string; control: ReactNode }> = [
    {
      label: "品牌与形象",
      control: (
        <div className="flex items-center gap-3">
          <NekoWordmark height={18} play="still" decorative />
          <NekoMascot action="tilt" play="still" size={32} decorative />
        </div>
      ),
    },
    {
      label: "主要按钮",
      control: <Button type="primary">确认</Button>,
    },
    {
      label: "交互开关",
      control: (
        <SettingsSwitch
          aria-label="预览开关"
          checked={previewChecked}
          onChange={setPreviewChecked}
        />
      ),
    },
    {
      label: "链接与标签",
      control: (
        <div className="flex items-center gap-3">
          <Button type="link" className="!h-auto !px-0 text-[13px]">
            查看详情
          </Button>
          <Tag
            style={{
              margin: 0,
              background: token.colorPrimaryBg,
              borderColor: token.colorPrimaryBorder,
              color: token.colorPrimaryText,
            }}
          >
            已选中
          </Tag>
        </div>
      ),
    },
  ];

  return (
    <div>
      <SettingsSection
        title="显示模式"
        description="更改后立即生效，并保存在此设备。"
      >
        <div
          role="radiogroup"
          aria-label="显示模式"
          className="grid grid-cols-3 gap-3"
        >
          {modes.map(({ value, label }) => (
            <AppearanceModePreview
              key={value}
              mode={value}
              label={label}
              selected={appearance === value}
              accentColor={token.colorPrimary}
              disabled={pendingThemeOperation !== null}
              onSelect={() => updateAppearance(value)}
            />
          ))}
        </div>
        {pendingThemeOperation !== null ? (
          <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
            <p
              role="status"
              className="m-0 text-sm"
              style={{ color: "var(--text-secondary)" }}
            >
              外观设置尚未确认。
            </p>
            <Button size="small" loading={themeSaving} onClick={retryThemeUpdate}>
              重试保存
            </Button>
          </div>
        ) : null}
      </SettingsSection>

      <SettingsSection
        title="主题颜色"
        extra={
          <Button
            type="text"
            size="small"
            className="!px-2 text-[13px]"
            onClick={() => setPrimaryColor(DEFAULT_PRIMARY_COLOR)}
          >
            恢复默认
          </Button>
        }
      >
        <div className="flex flex-wrap gap-x-2 gap-y-4">
          {THEME_COLORS.map((option) => {
            const selected = isThemeColorActive(primaryColor, option);
            return (
              <button
                key={option.value}
                type="button"
                aria-label={`${option.name}主题色`}
                aria-pressed={selected}
                onClick={() => setPrimaryColor(option.value)}
                className="group flex w-[72px] flex-col items-center gap-2 rounded-lg pt-1 pb-0.5 focus-visible:outline-2 focus-visible:outline-offset-2"
                style={{ outlineColor: token.colorPrimaryText }}
              >
                <span
                  aria-hidden="true"
                  className="flex h-8 w-8 items-center justify-center rounded-full transition-opacity group-hover:opacity-80"
                  style={{
                    background: option.hex,
                    color: accentForeground(option.hex),
                    boxShadow: selected
                      ? `0 0 0 3px var(--ds-surface-main), 0 0 0 5px ${option.hex}`
                      : "inset 0 0 0 1px rgba(24, 42, 76, 0.12)",
                  }}
                >
                  {selected ? <Check size={14} strokeWidth={3} /> : null}
                </span>
                <span
                  className={`text-center text-xs leading-4 ${
                    selected ? "font-medium" : ""
                  }`}
                  style={{
                    color: selected
                      ? "var(--text-primary)"
                      : "var(--text-secondary)",
                  }}
                >
                  {option.name}
                </span>
              </button>
            );
          })}
        </div>
      </SettingsSection>

      <SettingsSection
        title="效果预览"
        description="仅预览当前主题与显示模式下的组件效果，不会写入设置。"
      >
        <div
          className="overflow-hidden rounded-2xl border"
          style={{
            borderColor: "var(--ds-border-subtle)",
            background: "var(--ds-surface-raised)",
            boxShadow: "var(--ds-shadow-card)",
          }}
        >
          {previewRows.map((row, index) => (
            <div
              key={row.label}
              className={`flex min-h-[60px] items-center justify-between gap-4 px-4 ${
                index < previewRows.length - 1 ? "border-b" : ""
              }`}
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <span className="text-[13px]" style={{ color: "var(--text-secondary)" }}>
                {row.label}
              </span>
              <div className="flex shrink-0 items-center gap-3">{row.control}</div>
            </div>
          ))}
        </div>
      </SettingsSection>
    </div>
  );
}
