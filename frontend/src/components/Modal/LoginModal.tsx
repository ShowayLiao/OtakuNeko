'use client';

import { ActionIcon, Button, Flexbox, Input, InputPassword } from '@lobehub/ui';
import { ConfigProvider, Modal, theme } from 'antd';
import { ArrowLeft, X } from 'lucide-react';
import Image from 'next/image';
import { useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { authService } from '@/services/v2/auth';
import { ApiError } from '@/services/v2/http';

/** 与 ThemeSwitcher 中「初号机」紫色一致；仅作用于本弹窗，不改变全局主题。 */
const ACCENT_COLOR = '#BD54C6';

const LOOPBACK_ERROR = '仅允许从运行服务的设备访问，请在本机浏览器中重试。';

const srOnly: CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
  border: 0,
};

interface LoginModalProps {
  isOpen: boolean;
  onClose: () => void;
  onLoginSuccess: () => void;
}

type Mode = 'login' | 'setup';

function StatusNote({ children, tone }: { children: ReactNode; tone: 'info' | 'error' }) {
  const { token } = theme.useToken();
  const isError = tone === 'error';

  return (
    <div
      role={isError ? 'alert' : 'status'}
      style={{
        width: '100%',
        marginTop: 16,
        padding: '8px 12px',
        borderRadius: 10,
        background: isError ? token.colorErrorBg : token.colorFillQuaternary,
        color: isError ? token.colorErrorText : token.colorTextSecondary,
        fontSize: 13,
        lineHeight: 1.5,
      }}
    >
      {children}
    </div>
  );
}

export default function LoginModal({ isOpen, onClose, onLoginSuccess }: LoginModalProps) {
  const { token } = theme.useToken();
  const [mode, setMode] = useState<Mode>('login');
  const [displayName, setDisplayName] = useState('');
  const [setupSecret, setSetupSecret] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const localLoginKey = useRef<string | null>(null);
  const localSetupKey = useRef<string | null>(null);
  // 每次请求或关闭都会递增；用于丢弃关闭后才返回的旧响应。
  const requestGeneration = useRef(0);

  const isSetup = mode === 'setup';

  const handleClose = () => {
    requestGeneration.current += 1;
    localLoginKey.current = null;
    localSetupKey.current = null;
    setMode('login');
    setDisplayName('');
    setSetupSecret('');
    setError(null);
    setNotice(null);
    setLoading(false);
    onClose();
  };

  const showSetup = () => {
    setMode('setup');
    setError(null);
    setNotice(null);
  };

  const showLogin = () => {
    setMode('login');
    setSetupSecret('');
    localSetupKey.current = null;
    setError(null);
    setNotice(null);
  };

  const handleSubmit = async () => {
    if (loading || (isSetup && (!displayName.trim() || !setupSecret))) return;

    const generation = requestGeneration.current + 1;
    requestGeneration.current = generation;
    setLoading(true);
    setError(null);
    setNotice(null);

    try {
      if (isSetup) {
        const idempotencyKey = localSetupKey.current ?? globalThis.crypto.randomUUID();
        localSetupKey.current = idempotencyKey;
        await authService.setup(displayName.trim(), setupSecret, { idempotencyKey });
        localSetupKey.current = null;
        setSetupSecret('');
      } else {
        const idempotencyKey = localLoginKey.current ?? globalThis.crypto.randomUUID();
        localLoginKey.current = idempotencyKey;
        await authService.loginLocal({ idempotencyKey });
        localLoginKey.current = null;
      }
      // 会话已建立，但身份以父组件随后请求 /me 的结果为准。
      onLoginSuccess();
      if (generation === requestGeneration.current) handleClose();
    } catch (rawError) {
      if (generation !== requestGeneration.current) return;
      const code = rawError instanceof ApiError ? rawError.code : 'request_failed';
      if (code === 'local_owner_not_initialized') {
        setMode('setup');
        setNotice('尚未初始化本地账户，请先完成初始化。');
        return;
      }
      if (code === 'setup_already_completed') {
        setMode('login');
        setNotice('本地账户已完成初始化，请直接登录。');
        return;
      }
      if (code === 'local_setup_loopback_only') {
        setError(LOOPBACK_ERROR);
        return;
      }
      if (isSetup && code === 'authentication_required') {
        setError('初始化密钥不正确，请核对应用启动时配置的 Setup Secret。');
        return;
      }
      if (isSetup && code === 'invalid_display_name') {
        setError('显示名称不能为空，且不能超过 128 个字符。');
        return;
      }
      setError(isSetup ? '初始化失败，请确认本地服务已启动后重试。' : '登录失败，请确认本地服务已启动后重试。');
    } finally {
      if (generation === requestGeneration.current) setLoading(false);
    }
  };

  const header = (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        width: '100%',
        height: 24,
      }}
    >
      {isSetup ? (
        <ActionIcon aria-label="返回" icon={ArrowLeft} size={20} title="返回" onClick={showLogin} />
      ) : (
        <span />
      )}
      <ActionIcon aria-label="关闭" icon={X} size={20} title="关闭" onClick={handleClose} />
    </div>
  );

  const loginBody = (
    <Flexbox align="center" style={{ width: '100%' }}>
      <div
        style={{
          marginTop: 8,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: 56,
          height: 56,
          borderRadius: 16,
          background: token.colorFillTertiary,
        }}
      >
        <Image alt="OtakuNeko" height={40} src="/Icon.png" style={{ objectFit: 'contain' }} width={40} />
      </div>
      <h2
        style={{
          margin: '16px 0 0',
          fontSize: 20,
          fontWeight: 600,
          lineHeight: 1.4,
          color: token.colorText,
          textAlign: 'center',
        }}
      >
        欢迎回来
      </h2>
      <p
        style={{
          margin: '6px 0 0',
          fontSize: 14,
          lineHeight: 1.5,
          color: token.colorTextSecondary,
          textAlign: 'center',
        }}
      >
        使用此设备的本地账户继续
      </p>
      {notice && <StatusNote tone="info">{notice}</StatusNote>}
      {error && <StatusNote tone="error">{error}</StatusNote>}
      <Button
        block
        loading={loading}
        style={{ marginTop: 20, height: 44, borderRadius: 22, fontSize: 15, fontWeight: 500 }}
        type="primary"
        onClick={handleSubmit}
      >
        进入 OtakuNeko
      </Button>
      <Button
        disabled={loading}
        style={{ marginTop: 8, color: token.colorTextSecondary, fontSize: 13 }}
        type="text"
        onClick={showSetup}
      >
        首次使用？初始化本地账户
      </Button>
    </Flexbox>
  );

  const setupBody = (
    <Flexbox style={{ width: '100%' }}>
      <h2
        style={{
          margin: '8px 0 0',
          fontSize: 20,
          fontWeight: 600,
          lineHeight: 1.4,
          color: token.colorText,
        }}
      >
        初始化本地账户
      </h2>
      <p style={{ margin: '6px 0 0', fontSize: 14, lineHeight: 1.5, color: token.colorTextSecondary }}>
        输入应用启动时配置的 Setup Secret，完成账户初始化。
      </p>
      {notice && <StatusNote tone="info">{notice}</StatusNote>}
      {error && <StatusNote tone="error">{error}</StatusNote>}
      <label style={{ marginTop: 18, fontSize: 13, color: token.colorTextSecondary }}>
        显示名称
        <Input
          aria-label="显示名称"
          autoComplete="name"
          disabled={loading}
          placeholder="输入显示名称"
          style={{ marginTop: 6 }}
          value={displayName}
          onChange={(event) => {
            localSetupKey.current = null;
            setError(null);
            setDisplayName(event.target.value);
          }}
        />
      </label>
      <label style={{ marginTop: 14, fontSize: 13, color: token.colorTextSecondary }}>
        Setup Secret
        <InputPassword
          aria-label="Setup Secret"
          autoComplete="off"
          disabled={loading}
          placeholder="输入初始化密钥"
          style={{ marginTop: 6 }}
          value={setupSecret}
          onChange={(event) => {
            localSetupKey.current = null;
            setError(null);
            setSetupSecret(event.target.value);
          }}
        />
      </label>
      <Button
        block
        disabled={!displayName.trim() || !setupSecret}
        loading={loading}
        style={{ marginTop: 20, height: 44, borderRadius: 22, fontSize: 15, fontWeight: 500 }}
        type="primary"
        onClick={handleSubmit}
      >
        初始化账户
      </Button>
    </Flexbox>
  );

  return (
    <ConfigProvider
      theme={{ token: { colorBgElevated: token.colorBgContainer, colorPrimary: ACCENT_COLOR } }}
    >
      <Modal
        centered
        closable={false}
        footer={null}
        mask={{ closable: !loading }}
        open={isOpen}
        styles={{
          body: { maxHeight: '75dvh', overflow: 'hidden auto', padding: 0 },
          container: {
            border: `1px solid ${token.colorSplit}`,
            borderRadius: 16,
            maxWidth: 'calc(100vw - 32px)',
            overflow: 'hidden',
            padding: 0,
          },
          // 保留标题文本作为弹窗可访问名称，但视觉上隐藏默认头部。
          header: { height: 0, padding: 0, overflow: 'hidden', border: 0 },
        }}
        title={<span style={srOnly}>{isSetup ? '初始化本地账户' : '登录 OtakuNeko'}</span>}
        width={440}
        onCancel={handleClose}
      >
        <Flexbox style={{ width: '100%', padding: '12px 24px 24px' }}>
          {header}
          {isSetup ? setupBody : loginBody}
        </Flexbox>
      </Modal>
    </ConfigProvider>
  );
}
