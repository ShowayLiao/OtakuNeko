"use client";
import { usePathname, useRouter } from 'next/navigation';
import { MessageSquare, Grid, CalendarDays, Settings } from 'lucide-react';
import { ActionIcon, Flexbox, SideNav } from '@lobehub/ui';
import { theme } from 'antd';
import { ThemeModeSwitcher } from '@/features/Theme/ThemeModeSwitcher';
import { SETTINGS_APPEARANCE_PATH } from '@/features/Settings/nav';

export const DesktopSidebar = () => {
  const pathname = usePathname();
  const router = useRouter();
  const { token } = theme.useToken();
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
        background: "var(--surface-navigation)",
        borderRight: "1px solid var(--border-subtle)",
        height: '100vh'
      }}
      topActions={
        <>
          <ActionIcon
            active={activeKey === '/'}
            color={activeKey === '/' ? token.colorPrimary : undefined}
            icon={MessageSquare }
            onClick={() => handleSelect('/')}
            size="large"
          />
          <ActionIcon
            active={activeKey === '/collections'}
            color={activeKey === '/collections' ? token.colorPrimary : undefined}
            icon={Grid} data-guide="library" aria-label="我的收藏"
            onClick={() => handleSelect('/collections')}
            size="large"
          />
          <ActionIcon
            active={activeKey === '/Timetable'}
            color={activeKey === '/Timetable' ? token.colorPrimary : undefined}
            icon={CalendarDays} data-guide="plan" aria-label="周计划"
            onClick={() => handleSelect('/Timetable')}
            size="large"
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
            color={isSettingsActive ? token.colorPrimary : undefined}
            icon={Settings}
            onClick={() => handleSelect(SETTINGS_APPEARANCE_PATH)}
            size="large"
            aria-label="自定义设置"
            title="自定义设置"
          />
        </Flexbox>
      }
    />
  );
};
