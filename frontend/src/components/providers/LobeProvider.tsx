'use client';

import React, { createContext, useCallback, useContext, ReactNode, useEffect, useState, useMemo, useSyncExternalStore } from 'react';
import { ThemeProvider } from '@lobehub/ui';
import { ConfigProvider, App, theme as antTheme } from 'antd';
import type { NeutralColors } from '@lobehub/ui';
import {
  accentForeground,
  accentTextColor,
  deriveNekoPalette,
  mixColor,
  resolveThemeColorHex,
  shiftAccentText,
  withAlpha,
} from '@/lib/themeColors';
import { ANTD_MOTION } from '@/lib/theme/tokens';

// 类型定义
export type ThemeAppearance = 'auto' | 'light' | 'dark';

export interface ThemePreviewOverride {
  appearance?: ThemeAppearance;
  primaryColor?: string;
}

interface AppThemeContextType {
  appearance: ThemeAppearance;        // 已保存的用户偏好：自动/亮/暗（兼容现有调用方）
  savedAppearance: ThemeAppearance;   // 已保存的用户偏好（显式别名）
  setAppearance: (mode: ThemeAppearance) => void;
  isDarkMode: boolean;               // 实际渲染结果：由 effectiveAppearance 决定
  primaryColor: string;              // 已保存的主色（兼容现有调用方）
  savedPrimaryColor: string;         // 已保存的主色（显式别名）
  setPrimaryColor: (color: string) => void;
  neutralColor: NeutralColors;
  setNeutralColor: (color: NeutralColors) => void;
  /** 纯内存临时预览覆层（禁写 localStorage、禁发网络请求）。 */
  previewOverride: ThemePreviewOverride | null;
  setPreviewOverride: (override: ThemePreviewOverride | null) => void;
  clearPreviewOverride: () => void;
}

const AppThemeContext = createContext<AppThemeContextType | undefined>(undefined);

export const useAppTheme = () => {
  const context = useContext(AppThemeContext);
  if (!context) throw new Error('useAppTheme must be used within LobeProvider');
  return context;
};

// --- 辅助函数：获取系统是否为暗色 ---
const getSystemIsDarkMode = () => {
  if (typeof window === 'undefined') return false;
  return window.matchMedia('(prefers-color-scheme: dark)').matches;
};

const subscribeToSystemTheme = (onChange: () => void) => {
  if (typeof window === 'undefined') return () => {};
  const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
  try {
    mediaQuery.addEventListener('change', onChange);
  } catch {
    mediaQuery.addListener(onChange);
  }
  return () => {
    try {
      mediaQuery.removeEventListener('change', onChange);
    } catch {
      mediaQuery.removeListener(onChange);
    }
  };
};

const APPEARANCE_KEY = 'APP_THEME_APPEARANCE';
const PRIMARY_COLOR_KEY = 'APP_PRIMARY_COLOR';
const DEFAULT_APPEARANCE: ThemeAppearance = 'auto';
const DEFAULT_PRIMARY_COLOR = '#0072F5';

const themePrefListeners = new Set<() => void>();
const subscribeToThemePrefs = (onChange: () => void) => {
  if (typeof window === 'undefined') return () => {};
  themePrefListeners.add(onChange);
  const handleStorage = (event: StorageEvent) => {
    if (event.key === APPEARANCE_KEY || event.key === PRIMARY_COLOR_KEY || event.key === null) {
      onChange();
    }
  };
  window.addEventListener('storage', handleStorage);
  return () => {
    themePrefListeners.delete(onChange);
    window.removeEventListener('storage', handleStorage);
  };
};
const notifyThemePrefs = () => {
  for (const listener of themePrefListeners) listener();
};
const getStoredAppearance = (): ThemeAppearance => {
  if (typeof window === 'undefined') return DEFAULT_APPEARANCE;
  const saved = localStorage.getItem(APPEARANCE_KEY);
  return saved === 'light' || saved === 'dark' || saved === 'auto' ? saved : DEFAULT_APPEARANCE;
};
const getStoredPrimaryColor = (): string => {
  if (typeof window === 'undefined') return DEFAULT_PRIMARY_COLOR;
  return localStorage.getItem(PRIMARY_COLOR_KEY) || DEFAULT_PRIMARY_COLOR;
};

const subscribeToMount = () => () => {};

export const LobeProvider = ({ children }: { children: ReactNode }) => {
  // @lobehub/ui 的 ThemeProvider 会在 SSR 内联插入 Emotion <style data-emotion="css-global">，
  // 导致 App Router 水合时客户端树与服务端 HTML 节点不一致；仅在挂载后渲染 Provider 树，
  // 挂载前返回不依赖 AntD/Emotion 的轻量主题色骨架，避免白屏与 Hydration mismatch。
  const isMounted = useSyncExternalStore(subscribeToMount, () => true, () => false);
  // 1. 核心状态：用户偏好 (默认为 auto)
  // 用 useSyncExternalStore 让 SSR 与首轮 hydration 使用同一默认值，
  // 避免必须 `if (!isMounted) return null` 导致整页白屏。
  const appearance = useSyncExternalStore(
    subscribeToThemePrefs,
    getStoredAppearance,
    () => DEFAULT_APPEARANCE,
  );
  const systemIsDark = useSyncExternalStore(subscribeToSystemTheme, getSystemIsDarkMode, () => false);
  const primaryColor = useSyncExternalStore(
    subscribeToThemePrefs,
    getStoredPrimaryColor,
    () => DEFAULT_PRIMARY_COLOR,
  );
  const [neutralColor, setNeutralColor] = useState<NeutralColors>('slate');
  // 纯内存态临时预览覆层：用于对话/AI 草稿实时预览，绝不写入 localStorage 或触发网络请求。
  const [previewOverride, setPreviewOverrideState] = useState<ThemePreviewOverride | null>(null);

  const setPreviewOverride = useCallback((override: ThemePreviewOverride | null) => {
    setPreviewOverrideState(override);
  }, []);

  const clearPreviewOverride = useCallback(() => {
    setPreviewOverrideState(null);
  }, []);

  const setAppearance = useCallback((mode: ThemeAppearance) => {
    localStorage.setItem(APPEARANCE_KEY, mode);
    notifyThemePrefs();
  }, []);

  const setPrimaryColor = useCallback((color: string) => {
    localStorage.setItem(PRIMARY_COLOR_KEY, color);
    notifyThemePrefs();
  }, []);

  const effectiveAppearance: ThemeAppearance = previewOverride?.appearance ?? appearance;
  const effectivePrimaryColor: string = previewOverride?.primaryColor ?? primaryColor;

  // --- 核心逻辑：计算最终其实际是 light 还是 dark ---
  const isDarkMode = useMemo(() => {
    if (effectiveAppearance === 'auto') return systemIsDark;
    return effectiveAppearance === 'dark';
  }, [effectiveAppearance, systemIsDark]);

  // 这里的 mode 专门传给 UI 组件库
  const resolvedMode = isDarkMode ? 'dark' : 'light';

  // 将最终解析出的明暗结果写到 <html>，供 globals.css 的语义化 surface token
  // 选择对应取值；<html> 上的 data-theme 是旧版强调色主题，不表示明暗。
  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute('data-appearance', resolvedMode);
    return () => root.removeAttribute('data-appearance');
  }, [resolvedMode]);

  // --- 主题色 token ---
  // 主题色本身保持既有取值，只补语义化 token：主题色背景上的前景色、
  // 普通背景上的强调文字、强调边框与键盘焦点外圈，避免浅色主题配白字
  // 对比度不足。暗色模式使用 antd 解析后的主色来计算前景色。
  const accentHex = useMemo(() => resolveThemeColorHex(effectivePrimaryColor), [effectivePrimaryColor]);
  const accentTokens = useMemo(() => {
    const surface = isDarkMode ? '#141720' : '#ffffff';
    const designToken = antTheme.getDesignToken({
      token: { colorPrimary: accentHex },
      algorithm: isDarkMode ? antTheme.darkAlgorithm : antTheme.defaultAlgorithm,
    });
    const colorPrimary = designToken.colorPrimary;
    const text = accentTextColor(accentHex, surface);
    const neko = deriveNekoPalette(accentHex, isDarkMode);
    return {
      text,
      textHover: shiftAccentText(text, surface, 0.18),
      textActive: shiftAccentText(text, surface, 0.32),
      border: mixColor(colorPrimary, surface, 0.35),
      borderHover: mixColor(colorPrimary, surface, 0.15),
      focusRing: withAlpha(text, 0.35),
      foreground: accentForeground(colorPrimary),
      // @lobehub/ui 的 ThemeProvider 只接受调色板名，传入 hex 强调色时它的
      // primary 调色板查找失败，整体退化成灰阶：根节点的 --ant-color-primary
      // 在暗色是 #eeeeee、亮色是 #222222。portal 到 body 的组件（如 Toast）
      // 读不到本层 ConfigProvider 的 token，只能用这组坏掉的变量，深色模式下
      // 就成了浅灰底白字的主按钮。这里把按当前明暗算法解析出的强调色写回
      // 根节点，让这些 portal 组件与应用内部保持一致。
      cssVars: {
        '--ant-color-primary': colorPrimary,
        '--ant-color-primary-hover': designToken.colorPrimaryHover,
        '--ant-color-primary-active': designToken.colorPrimaryActive,
        // CSS 侧 --ds-accent-bg/--ds-accent-border 的取值来源（design-tokens.css）。
        '--ant-color-primary-bg': designToken.colorPrimaryBg,
        '--ant-color-primary-border': designToken.colorPrimaryBorder,
        '--ant-color-text-light-solid': accentForeground(colorPrimary),
        // NekoMeow 吉祥物与字标保底对比度色板（见 lib/themeColors.ts）。
        '--nm-primary': neko.primary,
        '--nm-edge': neko.edge,
        '--nm-soft': neko.soft,
        '--nm-star': neko.star,
        '--nm-ink': neko.ink,
        '--nm-word': neko.word,
      } as Record<string, string>,
    };
  }, [accentHex, isDarkMode]);

  const neutralTokens = useMemo(
    () =>
      isDarkMode
        ? {
            colorBgLayout: '#101219',
            colorBgContainer: '#1a1e28',
            colorBgElevated: '#1c212c',
            colorBorder: '#394257',
            colorBorderSecondary: '#303749',
            colorSplit: '#303749',
            colorText: '#f5f7ff',
            colorTextSecondary: '#aeb9cd',
            colorTextTertiary: '#8894aa',
            colorFillTertiary: '#282f40',
            colorFillQuaternary: '#1f2533',
          }
        : {
            colorBgLayout: '#f5f7fb',
            colorBgContainer: '#ffffff',
            colorBgElevated: '#ffffff',
            colorBorder: '#d3dbe8',
            colorBorderSecondary: '#e3e8f1',
            colorSplit: '#e3e8f1',
            colorText: '#1d2334',
            colorTextSecondary: '#626d81',
            colorTextTertiary: '#7f899c',
            colorFillTertiary: '#eef1f7',
            colorFillQuaternary: '#f5f7fb',
          },
    [isDarkMode],
  );

  // @lobehub/ui 的全局样式会用 !important 把实心主按钮文字固定为它自己估算的颜色，
  // 浅色主题下会退化成白字。把按对比度挑选的前景色和门户组件要用的主色写到根节点，
  // 前者供 globals.css 的覆盖规则使用，后者修正 portal 到 body 组件的强调色。
  useEffect(() => {
    const root = document.documentElement;
    const vars: Record<string, string> = {
      ...accentTokens.cssVars,
      // Contrast-safe accent FOREGROUND on neutral surfaces and on accent fills.
      // Original --ant-color-primary stays untouched for decorative fills/borders.
      '--accent-text': accentTokens.text,
      '--accent-text-hover': accentTokens.textHover,
      '--accent-text-active': accentTokens.textActive,
      '--ant-color-primary-text': accentTokens.text,
      '--accent-foreground': accentTokens.foreground,
    };
    for (const [name, value] of Object.entries(vars)) {
      root.style.setProperty(name, value);
    }
    return () => {
      for (const name of Object.keys(vars)) {
        root.style.removeProperty(name);
      }
    };
  }, [accentTokens]);

  // --- 样式逻辑 (使用 resolveThemeColorHex 处理 primaryColor) ---
  const customTheme = useMemo(() => ({
      neutralColor,
      primaryColor: accentHex,
    }), [accentHex, neutralColor]);

  if (!isMounted) {
    return (
      <div
        aria-busy="true"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: '100vw',
          height: '100dvh',
          background: 'var(--surface-main)',
          color: 'var(--text-secondary)',
          fontSize: 13,
        }}
      >
        NekoMeow
      </div>
    );
  }

  return (
    <AppThemeContext.Provider value={{
      appearance,
      savedAppearance: appearance,
      setAppearance,
      isDarkMode,
      primaryColor,
      savedPrimaryColor: primaryColor,
      setPrimaryColor,
      neutralColor,
      setNeutralColor,
      previewOverride,
      setPreviewOverride,
      clearPreviewOverride,
    }}>
      <ThemeProvider 
        themeMode={resolvedMode} 
        customTheme={customTheme as React.ComponentProps<typeof ThemeProvider>['customTheme']}
      >
        <ConfigProvider
          theme={{
            token: {
              ...neutralTokens,
              colorPrimary: accentHex,
              colorInfo: accentHex,
              colorLink: accentTokens.text,
              colorLinkHover: accentTokens.textHover,
              colorLinkActive: accentTokens.textActive,
              colorPrimaryText: accentTokens.text,
              colorPrimaryTextHover: accentTokens.textHover,
              colorPrimaryTextActive: accentTokens.textActive,
              colorPrimaryBorder: accentTokens.border,
              colorPrimaryBorderHover: accentTokens.borderHover,
              controlOutline: accentTokens.focusRing,
              // F6：动效时长/缓动统一走 lib/theme/tokens.ts，与 design-tokens.css 同源。
              motionDurationFast: ANTD_MOTION.fast,
              motionDurationMid: ANTD_MOTION.mid,
              motionDurationSlow: ANTD_MOTION.slow,
              motionEaseOut: ANTD_MOTION.easeOut,
              motionEaseInOut: ANTD_MOTION.easeInOut,
            },
            components: {
              // 主题色实心按钮上的文字/图标使用按对比度挑选的前景色。
              Button: { primaryColor: accentTokens.foreground },
            },
            cssVar: { key: 'app' },
            algorithm: isDarkMode ? antTheme.darkAlgorithm : antTheme.defaultAlgorithm,
          }}
        >
          <App style={{ minHeight: 'inherit', width: 'inherit', display: 'flex', flexDirection: 'column' }}>
            {children}
          </App>
        </ConfigProvider>
      </ThemeProvider>
    </AppThemeContext.Provider>
  );
};
