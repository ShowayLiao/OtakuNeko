'use client';

import React, { createContext, useContext, ReactNode, useEffect, useState, useMemo, useSyncExternalStore } from 'react';
import { ThemeProvider } from '@lobehub/ui';
import { ConfigProvider, App, theme as antTheme } from 'antd';
import type { NeutralColors } from '@lobehub/ui';
import {
  accentForeground,
  accentTextColor,
  mixColor,
  resolveThemeColorHex,
  shiftAccentText,
  withAlpha,
} from '@/lib/themeColors';
import { ANTD_MOTION } from '@/lib/theme/tokens';

// 类型定义
type ThemeAppearance = 'auto' | 'light' | 'dark';

interface AppThemeContextType {
  appearance: ThemeAppearance;        // 用户偏好：自动/亮/暗
  setAppearance: (mode: ThemeAppearance) => void; 
  isDarkMode: boolean;               // 实际渲染结果：是否为暗色
  primaryColor: string;
  setPrimaryColor: (color: string) => void;
  neutralColor: NeutralColors;
  setNeutralColor: (color: NeutralColors) => void;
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

const subscribeToMount = () => () => {};


export const LobeProvider = ({ children }: { children: ReactNode }) => {
  // 1. 核心状态：用户偏好 (默认为 auto)
  const [appearance, setAppearance] = useState<ThemeAppearance>(() =>
    typeof window === 'undefined'
      ? 'auto'
      : (localStorage.getItem('APP_THEME_APPEARANCE') as ThemeAppearance | null) || 'auto'
  );
  const systemIsDark = useSyncExternalStore(subscribeToSystemTheme, getSystemIsDarkMode, () => false);
  
  const [primaryColor, setPrimaryColor] = useState<string>(() =>
    typeof window === 'undefined' ? '#0072F5' : localStorage.getItem('APP_PRIMARY_COLOR') || '#0072F5'
  );
  const [neutralColor, setNeutralColor] = useState<NeutralColors>('slate');
  const isMounted = useSyncExternalStore(subscribeToMount, () => true, () => false);

  // --- 持久化存储 ---
  useEffect(() => {
    if (isMounted) {
      localStorage.setItem('APP_THEME_APPEARANCE', appearance);
      localStorage.setItem('APP_PRIMARY_COLOR', primaryColor);
    }
  }, [appearance, primaryColor, isMounted]);

  // --- 核心逻辑：计算最终其实际是 light 还是 dark ---
  const isDarkMode = useMemo(() => {
    if (appearance === 'auto') return systemIsDark;
    return appearance === 'dark';
  }, [appearance, systemIsDark]);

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
  const accentHex = useMemo(() => resolveThemeColorHex(primaryColor), [primaryColor]);
  const accentTokens = useMemo(() => {
    const surface = isDarkMode ? '#141414' : '#ffffff';
    const designToken = antTheme.getDesignToken({
      token: { colorPrimary: accentHex },
      algorithm: isDarkMode ? antTheme.darkAlgorithm : antTheme.defaultAlgorithm,
    });
    const colorPrimary = designToken.colorPrimary;
    const text = accentTextColor(accentHex, surface);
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
      } as Record<string, string>,
    };
  }, [accentHex, isDarkMode]);

  // @lobehub/ui 的全局样式会用 !important 把实心主按钮文字固定为它自己估算的颜色，
  // 浅色主题下会退化成白字。把按对比度挑选的前景色和门户组件要用的主色写到根节点，
  // 前者供 globals.css 的覆盖规则使用，后者修正 portal 到 body 组件的强调色。
  useEffect(() => {
    const root = document.documentElement;
    const vars: Record<string, string> = {
      ...accentTokens.cssVars,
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

  if (!isMounted) return null;

  return (
    <AppThemeContext.Provider value={{ 
      appearance, 
      setAppearance, 
      isDarkMode,
      primaryColor, 
      setPrimaryColor, 
      neutralColor, 
      setNeutralColor 
    }}>
      <ThemeProvider 
        themeMode={resolvedMode} 
        customTheme={customTheme as React.ComponentProps<typeof ThemeProvider>['customTheme']}
      >
        <ConfigProvider
          theme={{
            token: {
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
