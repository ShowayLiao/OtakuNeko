'use client';

import type { CSSProperties, ReactNode } from 'react';
import { Book, Clock, Film, Tv } from 'lucide-react';
import type { MediaCardData } from '@/components/collection/MediaCard';

export const EMPTY_IMAGE = 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';

// 样式配置表 (Light/Dark 分离，物理隔离)
const CATEGORY_STYLES: Record<string, { light: string; dark: string }> = {
  Meal: {
    light: 'bg-orange-50/90 border-orange-200 text-orange-900',
    dark: 'bg-orange-500/10 border-orange-400/20 shadow-[0_0_15px_-3px_rgba(249,115,22,0.15)]',
  },
  Backlog: {
    light: 'bg-blue-50/90 border-blue-200 text-blue-900',
    dark: 'bg-blue-500/10 border-blue-400/20 shadow-[0_0_15px_-3px_rgba(59,130,246,0.15)]',
  },
  Reading: {
    light: 'bg-emerald-50/90 border-emerald-200 text-emerald-900',
    dark: 'bg-emerald-500/10 border-emerald-400/20 shadow-[0_0_15px_-3px_rgba(16,185,129,0.15)]',
  },
  New: {
    light: 'bg-purple-50/90 border-purple-200 text-purple-900',
    dark: 'bg-purple-500/10 border-purple-400/20 shadow-[0_0_15px_-3px_rgba(168,85,247,0.15)]',
  },
  default: {
    light: 'bg-[var(--ds-surface-raised)] border-[var(--ds-border-subtle)] text-[var(--ds-text-primary)]',
    dark: 'bg-[var(--ds-surface-raised)] border-[var(--ds-border-subtle)] text-[var(--ds-text-primary)]',
  },
};

export interface MediaCardThemeOptions {
  transparent?: boolean;
  noBorder?: boolean;
}

/** 作品卡主题类名：collection 卡片与时间表卡片共用同一套分类配色。 */
export const mediaCardThemeClass = (
  category: string | undefined,
  isDarkMode: boolean,
  options: MediaCardThemeOptions = {},
): string => {
  const styleConfig = CATEGORY_STYLES[category || 'default'] || CATEGORY_STYLES.default;
  const activeStyle = isDarkMode ? styleConfig.dark : styleConfig.light;
  const { transparent = false, noBorder = false } = options;
  return `
    ${transparent ? 'bg-transparent' : activeStyle}
    backdrop-blur-md
    ${noBorder || transparent ? 'border-none' : 'border'}
    ${transparent ? 'shadow-none' : 'shadow-sm hover:shadow-md'}
    rounded-xl
    overflow-hidden
    transition-all duration-[var(--ds-motion-panel)]
  `;
};

export const mediaCardTitle = (data: MediaCardData): string => {
  const subject = data.subject || data;
  return subject?.name_cn || subject?.name || data.title || '';
};

export const mediaCardCover = (data: MediaCardData): string | undefined => {
  const subject = data.subject || data;
  const rawCover = subject?.images?.large || data.cover;
  // 遇到豆瓣图片，使用本地代理接口
  return rawCover?.includes('doubanio.com')
    ? `/api/proxy-image?url=${encodeURIComponent(rawCover)}`
    : rawCover;
};

export const mediaCardCategoryIcon = (category: string | undefined, size: number): ReactNode => {
  switch (category) {
    case 'Meal':
      return <Tv size={size} />;
    case 'Backlog':
      return <Film size={size} />;
    case 'Reading':
      return <Book size={size} />;
    default:
      return <Clock size={size} />;
  }
};

export const mediaCardDeleteIconStyle = (_isDarkMode?: boolean): CSSProperties => ({
  color: 'var(--ds-text-secondary)',
  backgroundColor: 'transparent',
  border: 'none',
});
