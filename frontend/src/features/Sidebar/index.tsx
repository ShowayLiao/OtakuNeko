"use client";
import { usePathname, useRouter } from 'next/navigation';
import { MessageSquare, Grid, CalendarDays, Settings } from 'lucide-react';
import { ActionIcon, Flexbox, SideNav } from '@lobehub/ui';
import { ThemeModeSwitcher } from '@/features/Theme/ThemeModeSwitcher';
import { SETTINGS_APPEARANCE_PATH } from '@/features/Settings/nav';

const activeNavStyle = (active: boolean) =>
  active
    ? {
        background: 'var(--ds-accent-bg)',
        border: '1px solid var(--ds-accent-border)',
        borderRadius: 'var(--ds-radius-lg)',
        color: 'var(--ds-accent)',
      }
    : {
        border: '1px solid transparent',
        borderRadius: 'var(--ds-radius-lg)',
      };

export const DesktopSidebar = () => {
  const pathname = usePathname();
  const router = useRouter();
  // 以路由为唯一高亮来源，避免导航栏之外的跳转（如头像菜单进入模型管理）
  // 停留在旧本地状态上，导致多个图标同时高亮。
  const activeKey = pathname || '';
  const isSettingsActive = Boolean(
    pathname?.startsWith('/console') || pathname?.startsWith('/settings'),
  );

  const handleSelect = (key: string) => {
    router.push(key);
  };

  return (
    <SideNav
      style={{
        background: "var(--ds-surface-navigation)",
        borderRight: "1px solid var(--ds-border-subtle)",
        height: '100vh'
      }}
      topActions={
        <>
          <ActionIcon
            active={activeKey === '/'}
            icon={MessageSquare}
            onClick={() => handleSelect('/')}
            size="large"
            style={activeNavStyle(activeKey === '/')}
            aria-label="对话"
            title="对话"
          />
          <ActionIcon
            active={activeKey === '/collections'}
            icon={Grid}
            data-guide="library"
            onClick={() => handleSelect('/collections')}
            size="large"
            style={activeNavStyle(activeKey === '/collections')}
            aria-label="收藏"
            title="收藏"
          />
          <ActionIcon
            active={activeKey === '/Timetable'}
            icon={CalendarDays}
            data-guide="plan"
            onClick={() => handleSelect('/Timetable')}
            size="large"
            style={activeNavStyle(activeKey === '/Timetable')}
            aria-label="周计划"
            title="周计划"
          />
        </>
      }
      bottomActions={
        <Flexbox
          direction="vertical"
          gap={8}
          style={{ padding: '8px 0' }}
        >
          <ThemeModeSwitcher />
          <ActionIcon
            active={isSettingsActive}
            icon={Settings}
            onClick={() => handleSelect(SETTINGS_APPEARANCE_PATH)}
            size="large"
            style={activeNavStyle(isSettingsActive)}
            aria-label="自定义设置"
            title="自定义设置"
          />
        </Flexbox>
      }
    />
  );
};
