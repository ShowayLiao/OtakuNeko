import { NekoMascot } from '@/components/brand';
import { Avatar, Button, Flexbox, Popover, Tag, toast } from '@lobehub/ui';
import { createStaticStyles } from 'antd-style';
import {
  ChevronDown,
  Compass,
  Cpu,
  Download,
  Info,
  LogOut,
  LogIn,
  Film,
  Book,
  Gamepad2,
  Users,
} from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import LoginModal from '../Modal/LoginModal';
import ImportModal from '../Modal/ImportModal';
import { AboutModal } from './AboutModal';
import { dashboardService, type DashboardStats } from '@/services/dashboard';
import { useAuthStore } from '@/stores/useAuthStore';
import type { User as SignedInUser } from '@/services/v2/types';
import { openOnboardingChecklist } from '@/features/Onboarding/OnboardingChecklist';
import { getIdentityPresentation, type IdentityState } from './identityPresentation';

const MenuItem = ({ icon: Icon, children, onClick, loading = false }: { children: string; icon: React.ElementType; onClick?: () => void; loading?: boolean }) => (
  <Button
    block
    icon={loading ? undefined : <Icon size={16} />}
    loading={loading}
    style={{
      justifyContent: 'flex-start',
      padding: '10px 16px',
      transition: 'all 0.2s',
    }}
    type="text"
    onClick={onClick}
    disabled={loading}
  >
    {children}
  </Button>
);

const StatItem = ({
  icon: Icon,
  label,
  value,
  color,
}: {
  color: string;
  icon: React.ElementType;
  label: string;
  value: number;
}) => (
  <Flexbox
    gap={8}
    style={{
      background: 'var(--lobe-color-fill-tertiary)',
      borderRadius: 10,
      flex: 1,
      padding: '12px 14px',
      transition: 'all 0.2s',
    }}
  >
    <Flexbox align="center" gap={8} horizontal>
      <Icon size={16} style={{ color }} />
      <div style={{ fontSize: 20, fontWeight: 700 }}>{value}</div>
    </Flexbox>
    <div style={{ color: 'var(--lobe-color-text-3)', fontSize: 12, fontWeight: 500 }}>
      {label}
    </div>
  </Flexbox>
);

const styles = createStaticStyles(({ css }) => ({
  content: css`
    padding: 8px;
  `,
}));

const User: React.FC<{ dense?: boolean }> = ({ dense = false }) => {
  const pathname = usePathname();
  const router = useRouter();
  const status = useAuthStore((state) => state.status);
  const userInfo = useAuthStore((state) => state.user);
  const identityMode = useAuthStore((state) => state.identityMode);
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
  const [isLoginModalOpen, setIsLoginModalOpen] = useState(false);
  const [isImportModalOpen, setIsImportModalOpen] = useState(false);
  const [isAboutModalOpen, setIsAboutModalOpen] = useState(false);
  const [stats, setStats] = useState<{
    epoch: number;
    revision: number;
    data: DashboardStats;
  } | null>(null);
  const [statsRevision, setStatsRevision] = useState(0);
  const [popoverOpen, setPopoverOpen] = useState(false);

  // 应用身份由 Auth Store 统一管理，这里只负责展示。
  useEffect(() => {
    void useAuthStore.getState().ensureLoaded();
  }, []);

  // 收藏内容变化时，dashboardService 会清除聚合并递增版本；这里同步丢弃
  // 菜单内旧快照，打开状态立即重新拉取，关闭状态等下次打开再拉取。
  useEffect(
    () =>
      dashboardService.subscribe(() => {
        setStats(null);
        setStatsRevision((revision) => revision + 1);
      }),
    [],
  );

  // 统计数据按身份世代归档：身份一旦变化，旧数据自然不再展示。
  useEffect(() => {
    if (status !== 'authenticated') return;
    // 只在用户打开头像菜单时加载计数，避免每个页面挂载 Header 都遍历全库。
    if (!popoverOpen) return;
    if (stats?.epoch === identityEpoch && stats.revision === statsRevision) return;
    let cancelled = false;
    const requestVersion = dashboardService.version();
    dashboardService
      .getStats()
      .then((data) => {
        // 失效前发起、之后才返回的响应不得覆盖新统计。
        if (
          !cancelled &&
          dashboardService.version() === requestVersion
        ) {
          setStats({ epoch: identityEpoch, revision: statsRevision, data });
        }
      })
      .catch((err: unknown) => {
        console.error('Error fetching stats:', err);
      });
    return () => {
      cancelled = true;
    };
  }, [identityEpoch, popoverOpen, stats?.epoch, stats?.revision, statsRevision, status]);

  // 登录成功：Auth Store 会更新身份、递增 identityEpoch 并通知其他模块。
  const handleLoginSuccess = (signedInUser?: SignedInUser) => {
    void useAuthStore.getState().refreshAfterSignIn(signedInUser);
  };

  const handleLogout = () => {
    // Drop the account menu immediately so a mobile popover cannot cover the
    // next screen or keep the previous account's cached profile visible.
    setPopoverOpen(false);
    void useAuthStore
      .getState()
      .logout()
      .catch(() => {
        toast.error({ title: '退出失败', description: '请检查连接后重试。' });
      });
  };

  const identityState: IdentityState =
    status === 'authenticated'
      ? 'authenticated'
      : status === 'unauthenticated' || status === 'expired'
        ? 'unauthenticated'
        : status === 'error'
          ? 'error'
          : 'loading';
  if (identityState === 'unauthenticated') {
    return (
      <>
        <button type="button" onClick={() => setIsLoginModalOpen(true)}
          className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border border-[var(--ds-border-subtle)] bg-[var(--ds-accent-bg)] px-3 text-sm font-semibold text-[var(--ds-accent)] hover:border-current">
          <NekoMascot action="paws" play="loop" size={23} decorative />
          登录
        </button>
        <LoginModal isOpen={isLoginModalOpen} onClose={() => setIsLoginModalOpen(false)} onLoginSuccess={handleLoginSuccess} />
      </>
    );
  }

  const avatarUrl = 'https://cdn.jsdelivr.net/gh/Innei/static@master/avatar.png';
  const visibleStats = stats?.epoch === identityEpoch ? stats.data : null;
  const identity = getIdentityPresentation(identityState);
  const username = userInfo?.display_name || (
      identityState === 'loading' ? '加载中...' : '身份状态未知'
  );
  const userSign = identityState === 'authenticated'
    ? identityMode === 'server_multi_user'
      ? '云账户'
      : '本地账户'
    : '暂不可确认登录状态';

  return (
    <Flexbox align="center" justify="flex-start" style={{ padding: 0 }}>
      <Popover
        arrow={false}
        classNames={{
          content: styles.content,
        }}
        content={
          <Flexbox gap={12} style={{ width: 360, maxWidth: 'calc(100vw - 24px)' }}>
            {/* User Info Section with gradient background */}
            <Flexbox align="center" gap={14} horizontal style={{
                background: 'linear-gradient(135deg, var(--lobe-color-fill-secondary) 0%, var(--lobe-color-fill-tertiary) 100%)',
                borderRadius: 12,
                padding: '16px',
                width: '100%',
              }}>
              <Avatar
                avatar={avatarUrl}
                size={56}
                style={{ border: '3px solid var(--lobe-color-bg-container)', borderRadius: 14 }}
              />
              <Flexbox flex={1} gap={4} style={{ minWidth: 0 }}>
                <div style={{ fontSize: 17, fontWeight: 700, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {username}
                </div>
                <div style={{
                    color: 'var(--lobe-color-text-3)',
                    fontSize: 12,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}>
                  {userSign}
                </div>
              </Flexbox>
              <Tag color={identity.badge === 'authenticated' ? 'green' : 'gray'} style={{ fontWeight: 600 }}>
                {identity.label}
              </Tag>
            </Flexbox>

            {/* Stats Row with icons */}
            {identityState === 'authenticated' ? <Flexbox gap={10} horizontal>
              <StatItem
                color="var(--lobe-color-success)"
                icon={Film}
                label="动画"
                value={visibleStats?.anime || 0}
              />
              <StatItem
                color="var(--lobe-color-warning)"
                icon={Book}
                label="书籍"
                value={visibleStats?.books || 0}
              />
              <StatItem
                color="var(--lobe-color-error)"
                icon={Gamepad2}
                label="游戏"
                value={visibleStats?.games || 0}
              />
              <StatItem
                color="var(--lobe-color-info)"
                icon={Users}
                label="影视"
                value={visibleStats?.real || 0}
              />
            </Flexbox> : null}

            {/* Divider */}
            <div
              style={{
                background: 'var(--lobe-color-border)',
                height: 1,
                margin: '4px 0',
              }}
            />

            {/* Menu Items */}
            <Flexbox gap={2}>
              <MenuItem icon={Cpu} onClick={() => {
                setPopoverOpen(false);
                router.push('/console/models');
              }}>模型管理</MenuItem>
              <MenuItem icon={Download} onClick={() => {
                setIsImportModalOpen(true);
                setPopoverOpen(false);
              }}>添加媒体</MenuItem>
              <MenuItem icon={Compass} onClick={() => {
                openOnboardingChecklist();
                setPopoverOpen(false);
                if (pathname !== '/' && !pathname?.includes('/chat')) {
                  router.push('/');
                }
              }}>新手引导</MenuItem>
              <MenuItem icon={Info} onClick={() => {
                setIsAboutModalOpen(true);
                setPopoverOpen(false);
              }}>关于 NekoMeow</MenuItem>
            </Flexbox>

            {/* Divider */}
            <div
              style={{
                background: 'var(--lobe-color-border)',
                height: 1,
                margin: '4px 0',
              }}
            />

            {/* Login/Logout Button */}
            {identity.showLogin ? (
              <Button
                block
                icon={<LogIn size={16} />}
                style={{
                  color: 'var(--lobe-color-primary)',
                  justifyContent: 'flex-start',
                  padding: '10px 16px',
                }}
                type="text"
                onClick={() => {
                  setIsLoginModalOpen(true);
                  setPopoverOpen(false);
                }}
              >
                登录
              </Button>
            ) : identity.showLogout ? (
              <Button
                block
                icon={<LogOut size={16} />}
                style={{
                  color: 'var(--lobe-color-error)',
                  justifyContent: 'flex-start',
                  padding: '10px 16px',
                }}
                type="text"
                onClick={handleLogout}
              >
                退出登录
              </Button>
            ) : (
              <Button block disabled>
                {identity.label}
              </Button>
            )}
          </Flexbox>
        }
        placement="bottomRight"
        trigger="click"
        open={popoverOpen}
        onOpenChange={setPopoverOpen}
      >
        <button
          aria-label={`${username} · 账户与设置`}
          className={
            dense
              ? 'flex cursor-pointer items-center gap-1 rounded-[10px] px-1.5 py-[3px] whitespace-nowrap outline-none transition-all duration-200'
              : 'flex cursor-pointer items-center gap-1 rounded-[10px] px-1.5 py-1 whitespace-nowrap outline-none transition-all duration-200 sm:gap-3 sm:rounded-[14px] sm:px-4 sm:py-2.5'
          }
          style={{
            background: 'var(--lobe-color-fill-secondary)',
            border: '1px solid var(--lobe-color-border)',
          }}
          onClick={() => setPopoverOpen(!popoverOpen)}
        >
          <Avatar
            avatar={avatarUrl}
            size={dense ? 26 : 42}
            className={
              dense
                ? undefined
                : '!h-7 !w-7 !rounded-[7px] !shadow-none sm:!h-[42px] sm:!w-[42px] sm:!rounded-[12px] sm:!shadow-[0_2px_8px_rgba(0,0,0,0.1)]'
            }
            style={{
              borderRadius: dense ? 7 : 12,
              boxShadow: dense ? 'none' : '0 2px 8px rgba(0,0,0,0.1)',
            }}
          />
          <Flexbox align="center" gap={6} horizontal style={{ minWidth: 0 }}>
            {dense ? null : (
              <span
                className="hidden max-w-[120px] truncate sm:inline"
                style={{ fontSize: 15, fontWeight: 600, whiteSpace: 'nowrap' }}
              >
                {username}
              </span>
            )}
            <ChevronDown
              size={dense ? 14 : 16}
              style={{ color: 'var(--lobe-color-text-3)', transition: 'transform 0.2s' }}
            />
          </Flexbox>
        </button>
      </Popover>

      {/* Login Modal */}
      <LoginModal
        isOpen={isLoginModalOpen}
        onClose={() => setIsLoginModalOpen(false)}
        onLoginSuccess={handleLoginSuccess}
      />

      {/* Import Modal */}
      <ImportModal
        isOpen={isImportModalOpen}
        onClose={() => setIsImportModalOpen(false)}
      />

      {/* About Modal */}
      <AboutModal
        open={isAboutModalOpen}
        onClose={() => setIsAboutModalOpen(false)}
      />
    </Flexbox>
  );
};

User.displayName = 'User';

export default User;
