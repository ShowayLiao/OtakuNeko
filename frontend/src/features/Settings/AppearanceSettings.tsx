"use client";

import { Button, Tag, message, theme } from "antd";
import type { ReactNode } from "react";
import { useRef, useState } from "react";
import { NekoMascot, NekoWordmark } from "@/components/brand";
import { useAppTheme } from "@/components/providers/LobeProvider";
import { resolveThemeColorHex } from "@/lib/themeColors";
import { ApiError, idempotencyKeyFor } from "@/services/v2/http";
import { settingsService } from "@/services/v2/settings";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  AppearanceControl,
  appearanceToBackendTheme,
  type AppearanceValue,
  type BackendTheme,
} from "./AppearanceControl";
import { SettingsSection, SettingsSwitch } from "./components/SettingsPrimitives";

type PendingWrite<T> = {
  value: T;
  operation: string;
};

export function AppearanceSettings() {
  const { appearance, setAppearance, primaryColor, setPrimaryColor } =
    useAppTheme();
  const authStatus = useAuthStore((state) => state.status);
  const { token } = theme.useToken();
  const writeKeys = useRef(new Map<string, string>());
  const themeIntent = useRef(0);
  const colorIntent = useRef(0);
  const pendingTheme = useRef<PendingWrite<BackendTheme> | null>(null);
  const pendingColor = useRef<PendingWrite<string> | null>(null);
  const [pendingThemeOperation, setPendingThemeOperation] = useState<string | null>(null);
  const [pendingColorOperation, setPendingColorOperation] = useState<string | null>(null);
  const [themeSaving, setThemeSaving] = useState(false);
  const [colorSaving, setColorSaving] = useState(false);
  const [colorErrorMessage, setColorErrorMessage] = useState<string | null>(null);
  const [previewChecked, setPreviewChecked] = useState(true);

  // 外观偏好以本设备保存的值为准，设置页只负责写入服务端记录，不在这里读取
  // 服务端值覆盖本地状态：侧栏主题切换只写本地，若此处用服务端旧值（如默认
  // system）覆盖，进入设置页就会把本地的深色改成浅色/跟随系统。

  const persistTheme = (pending: PendingWrite<BackendTheme>) => {
    setThemeSaving(true);
    const idempotencyKey = idempotencyKeyFor(writeKeys.current, pending.operation);
    void settingsService
      .update({ theme: pending.value }, { idempotencyKey })
      .then(() => {
        writeKeys.current.delete(pending.operation);
        if (pendingTheme.current?.operation === pending.operation) {
          pendingTheme.current = null;
          setPendingThemeOperation(null);
        }
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 409) {
          writeKeys.current.delete(pending.operation);
          if (pendingTheme.current?.operation === pending.operation) {
            pendingTheme.current = null;
            setPendingThemeOperation(null);
          }
          message.error("外观设置已在其他位置更新，请刷新核对后再试。");
          return;
        }
        message.error("外观设置结果未确认。可重试同一请求，或刷新后重新读取设置。");
      })
      .finally(() => setThemeSaving(false));
  };

  const persistPrimaryColor = (pending: PendingWrite<string>) => {
    setColorSaving(true);
    setColorErrorMessage(null);
    const idempotencyKey = idempotencyKeyFor(writeKeys.current, pending.operation);
    void settingsService
      .update({ primary_color: pending.value }, { idempotencyKey })
      .then(() => {
        writeKeys.current.delete(pending.operation);
        if (pendingColor.current?.operation === pending.operation) {
          pendingColor.current = null;
          setPendingColorOperation(null);
          setColorErrorMessage(null);
        }
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 409) {
          writeKeys.current.delete(pending.operation);
          if (pendingColor.current?.operation === pending.operation) {
            pendingColor.current = null;
            setPendingColorOperation(null);
          }
          setColorErrorMessage("主题颜色已在其他位置更新，请刷新核对后再试。");
          return;
        }
        setColorErrorMessage("主题颜色同步结果未确认。可重试同一请求，或刷新后重新读取设置。");
      })
      .finally(() => setColorSaving(false));
  };

  const handleControlChange = (next: AppearanceValue) => {
    if (next.appearance !== appearance) {
      setAppearance(next.appearance);
      const themeValue = appearanceToBackendTheme(next.appearance);
      const operation = `settings:theme:${++themeIntent.current}:${themeValue}`;
      const pending = { value: themeValue, operation };
      pendingTheme.current = pending;
      setPendingThemeOperation(operation);
      persistTheme(pending);
      return;
    }

    if (
      resolveThemeColorHex(next.primaryColor).toLowerCase() !==
        resolveThemeColorHex(primaryColor).toLowerCase() ||
      next.primaryColor !== primaryColor
    ) {
      setPrimaryColor(next.primaryColor);
      // U1：认证态同步写入服务端 settings.primary_color；未登录时不触发无授权 PATCH。
      if (authStatus === "authenticated") {
        const operation = `settings:primary_color:${++colorIntent.current}:${next.primaryColor}`;
        const pending = { value: next.primaryColor, operation };
        pendingColor.current = pending;
        setPendingColorOperation(operation);
        persistPrimaryColor(pending);
      }
      return;
    }

    // 允许重新点击当前已选中的显示模式/颜色（保持既有即时写入语义）
    setAppearance(next.appearance);
    const themeValue = appearanceToBackendTheme(next.appearance);
    const operation = `settings:theme:${++themeIntent.current}:${themeValue}`;
    const pending = { value: themeValue, operation };
    pendingTheme.current = pending;
    setPendingThemeOperation(operation);
    persistTheme(pending);
  };

  const retryThemeUpdate = () => {
    if (pendingTheme.current) persistTheme(pendingTheme.current);
  };

  const retryColorUpdate = () => {
    if (pendingColor.current) persistPrimaryColor(pendingColor.current);
  };

  const previewRows: ReadonlyArray<{ label: string; control: ReactNode }> = [
    {
      label: "品牌与形象",
      control: (
        <div className="flex items-center justify-end gap-2.5 sm:gap-3">
          <NekoWordmark
            height={18}
            play="still"
            decorative
            className="h-[16px]! w-auto sm:h-[18px]!"
          />
          <NekoMascot action="tilt" play="still" size={30} decorative />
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
      <AppearanceControl
        value={{ appearance, primaryColor }}
        onChange={handleControlChange}
        modeDisabled={pendingThemeOperation !== null}
        colorDisabled={pendingColorOperation !== null}
        modeFooter={
          pendingThemeOperation !== null ? (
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
          ) : null
        }
        colorFooter={
          pendingColorOperation !== null || colorErrorMessage ? (
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
              <p
                role="status"
                className="m-0 text-sm"
                style={{ color: "var(--text-secondary)" }}
              >
                {colorErrorMessage ?? "主题颜色尚未确认。"}
              </p>
              {pendingColorOperation !== null ? (
                <Button size="small" loading={colorSaving} onClick={retryColorUpdate}>
                  重试保存颜色
                </Button>
              ) : null}
            </div>
          ) : null
        }
      />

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
              <span
                className="shrink-0 whitespace-nowrap text-[13px]"
                style={{ color: "var(--text-secondary)" }}
              >
                {row.label}
              </span>
              <div className="flex min-w-0 shrink-0 items-center justify-end gap-3">
                {row.control}
              </div>
            </div>
          ))}
        </div>
      </SettingsSection>
    </div>
  );
}
