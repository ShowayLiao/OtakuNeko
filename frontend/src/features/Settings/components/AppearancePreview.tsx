"use client";

import { Check } from "lucide-react";
import { accentForeground } from "@/lib/themeColors";

/** 外观模式取值，与 useAppTheme().appearance 保持一致。 */
export type AppearanceMode = "light" | "dark" | "auto";

interface WindowPalette {
  surface: string;
  bar: string;
  border: string;
  line: string;
  lineSoft: string;
  dot: string;
}

/** 浅色迷你界面的固定冷调纸感色阶；预览只示意明暗，不跟随当前主题色。 */
const LIGHT_WINDOW: WindowPalette = {
  surface: "#ffffff",
  bar: "#eef1f7",
  border: "#e3e8f1",
  line: "#d3dbe8",
  lineSoft: "#eef1f7",
  dot: "#bcc6d8",
};

/** 深色迷你界面的固定冷调墨色阶。 */
const DARK_WINDOW: WindowPalette = {
  surface: "#1a1e28",
  bar: "#101219",
  border: "#303749",
  line: "#3d465c",
  lineSoft: "#282f40",
  dot: "#59647a",
};

/** 抽象缩略图内容：左侧栏 + 主内容区 + 聊天消息，对应 NekoMeow 的实际布局。 */
function AppContent({ palette }: { palette: WindowPalette }) {
  return (
    <div className="flex h-full" style={{ background: palette.surface }}>
      <div
        className="flex w-[24%] shrink-0 flex-col gap-1 border-r p-1.5"
        style={{ background: palette.bar, borderColor: palette.border }}
      >
        <span
          className="block h-1 w-4/5 rounded-full"
          style={{ background: palette.dot }}
        />
        <span
          className="block h-1 w-3/5 rounded-full"
          style={{ background: palette.lineSoft }}
        />
        <span
          className="block h-1 w-2/3 rounded-full"
          style={{ background: palette.lineSoft }}
        />
      </div>
      <div className="flex min-w-0 flex-1 flex-col justify-center gap-1 p-1.5">
        <span
          className="block h-1 w-2/5 rounded-full"
          style={{ background: palette.line }}
        />
        <span
          className="block h-2 w-3/5 rounded-sm"
          style={{ background: palette.lineSoft }}
        />
        <span
          className="ml-auto block h-2 w-1/2 rounded-sm"
          style={{ background: palette.line }}
        />
        <span
          className="block h-2 w-2/5 rounded-sm"
          style={{ background: palette.lineSoft }}
        />
      </div>
    </div>
  );
}

/** 单一明暗的迷你界面。 */
function MiniApp({ palette }: { palette: WindowPalette }) {
  return (
    <div
      aria-hidden="true"
      className="h-[60px] overflow-hidden rounded-md border"
      style={{ borderColor: palette.border }}
    >
      <AppContent palette={palette} />
    </div>
  );
}

/** 跟随系统的分屏示意：左半浅色、右半深色。 */
function SplitApp() {
  return (
    <div
      aria-hidden="true"
      className="flex h-[60px] overflow-hidden rounded-md border"
      style={{ borderColor: LIGHT_WINDOW.border }}
    >
      <div
        className="w-1/2 border-r"
        style={{ borderColor: LIGHT_WINDOW.border }}
      >
        <AppContent palette={LIGHT_WINDOW} />
      </div>
      <div className="w-1/2">
        <AppContent palette={DARK_WINDOW} />
      </div>
    </div>
  );
}

export interface AppearanceModePreviewProps {
  mode: AppearanceMode;
  /** 可访问名称，同时作为卡片下方的可见标签。 */
  label: string;
  selected: boolean;
  /** 当前主题色，仅用于选中外框与勾选角标。 */
  accentColor: string;
  disabled?: boolean;
  onSelect: () => void;
}

/**
 * 显示模式预览卡：用 CSS 绘制迷你界面，保留 radiogroup/radio 语义，
 * 键盘 Enter/Space 由原生 button 行为提供。选中态只加细外框与角标，
 * 不做大面积填充。
 */
export function AppearanceModePreview({
  mode,
  label,
  selected,
  accentColor,
  disabled = false,
  onSelect,
}: AppearanceModePreviewProps) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      aria-label={label}
      disabled={disabled}
      onClick={onSelect}
      className="relative flex flex-col gap-2 rounded-2xl border p-2 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
      style={{
        background: selected ? "var(--ds-accent-bg)" : "var(--ds-surface-raised)",
        borderColor: selected ? accentColor : "var(--ds-border-subtle)",
        boxShadow: selected ? `0 0 0 1px ${accentColor}` : "var(--ds-shadow-card)",
        outlineColor: accentColor,
      }}
    >
      {mode === "auto" ? (
        <SplitApp />
      ) : (
        <MiniApp palette={mode === "dark" ? DARK_WINDOW : LIGHT_WINDOW} />
      )}
      <span
        className="text-[13px] leading-5"
        style={{ color: "var(--text-primary)" }}
      >
        {label}
      </span>
      {selected ? (
        <span
          aria-hidden="true"
          className="absolute right-1.5 top-1.5 flex h-4 w-4 items-center justify-center rounded-full"
          style={{ background: accentColor, color: accentForeground(accentColor) }}
        >
          <Check size={10} strokeWidth={3} />
        </span>
      ) : null}
    </button>
  );
}
