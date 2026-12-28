'use client';

import { theme } from 'antd';
import { CalendarDays, PanelLeft, RefreshCw, Upload } from 'lucide-react';

import { Header } from '@/components/header/Header';
import { cn } from '@/lib/utils';

interface WeeklyPlanHeaderProps {
  libraryOpen: boolean;
  onToggleLibrary: () => void;
  onPlaceholderAction: (message: string) => void;
}

const toolbarButtonClassName =
  'flex h-9 flex-none items-center gap-1.5 rounded-lg border border-[var(--wp-border)] bg-[var(--surface-main)] px-3 text-[13px] text-[var(--wp-text-body)] transition-colors hover:border-[var(--wp-border-strong)] hover:bg-[var(--wp-surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]';

export function WeeklyPlanHeader({
  libraryOpen,
  onToggleLibrary,
  onPlaceholderAction,
}: WeeklyPlanHeaderProps) {
  // 主题色取 antd 已解析的 token（useAppTheme().primaryColor 可能是颜色名）
  const { token } = theme.useToken();

  return (
    <Header
      leftArea={
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          <CalendarDays
            size={20}
            className="flex-none"
            style={{ color: token.colorPrimaryText }}
            aria-hidden="true"
          />
          <span
            className="whitespace-nowrap text-[17px] font-bold font-sans leading-none tracking-tight sm:text-xl"
            style={{ color: token.colorPrimaryText }}
          >
            周计划
          </span>

          {/* 页面操作入口放在标题旁，右侧只保留用户信息 */}
          <div className="flex flex-none items-center gap-1.5 sm:gap-2 sm:pl-1">
            {/* 移动端让位给标题与头像：同步/导出目前只是占位入口，先隐藏 */}
            <div className="hidden items-center gap-2 sm:flex">
              <button
                type="button"
                onClick={() => onPlaceholderAction('同步将在后续阶段接入。')}
                className={toolbarButtonClassName}
                aria-label="同步"
              >
                <RefreshCw
                  size={15}
                  className="text-[var(--wp-text-secondary)]"
                  aria-hidden="true"
                />
                <span className="hidden sm:inline">同步</span>
              </button>
              <button
                type="button"
                onClick={() => onPlaceholderAction('导出将在后续阶段接入。')}
                className={toolbarButtonClassName}
                aria-label="导出"
              >
                <Upload size={15} className="text-[var(--wp-text-secondary)]" aria-hidden="true" />
                <span className="hidden sm:inline">导出</span>
              </button>
            </div>
            <button
              type="button"
              aria-label="资源库"
              aria-pressed={libraryOpen}
              onClick={onToggleLibrary}
              className={cn(
                toolbarButtonClassName,
                'px-2 sm:px-3',
                libraryOpen &&
                  'border-[var(--wp-border-strong)] bg-[var(--wp-surface-selected)] text-[var(--wp-text-strong)] hover:border-[var(--wp-border-strong)] hover:bg-[var(--wp-surface-selected)]',
              )}
            >
              <PanelLeft
                size={15}
                className={cn(
                  'text-[var(--wp-text-secondary)]',
                  libraryOpen && 'text-[var(--wp-text-body)]',
                )}
                aria-hidden="true"
              />
              <span className="hidden sm:inline">资源库</span>
            </button>
          </div>
        </div>
      }
    />
  );
}
