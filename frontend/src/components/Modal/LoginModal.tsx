'use client';

import { ActionIcon, Button, Flexbox, Input, InputPassword } from '@lobehub/ui';
import { ConfigProvider, Modal, theme } from 'antd';
import { ArrowLeft, X } from 'lucide-react';
import { NekoMascot, NekoWordmark } from '@/components/brand';
import LegalDocumentsModal, { type LegalDocumentTab } from './LegalDocumentsModal';
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { authService } from '@/services/v2/auth';
import { ApiError } from '@/services/v2/http';
import type { AuthBootstrap, LegalDocumentInfo, User } from '@/services/v2/types';
import { useAuthStore } from '@/stores/useAuthStore';


const LOOPBACK_ERROR = '仅允许从运行服务的设备访问，请在本机浏览器中重试。';
const BOOTSTRAP_ERROR = '无法确认登录方式，请确认服务已启动后重试。';
const LEGAL_FETCH_ERROR = '暂时无法获取最新协议信息，请重试。';
const LEGAL_REQUIRED_ERROR = '请先阅读并勾选同意《用户协议》和《隐私政策》后再继续。';
const LEGAL_OUTDATED_ERROR = '协议版本已更新，请重新阅读并勾选最新《用户协议》和《隐私政策》。';
const REGISTER_UNKNOWN_ERROR = '注册请求超时或网络中断，暂未确认账户是否已创建。为避免重复注册，不会自动重试，请先尝试登录或稍后检查网络。';
const GENERIC_CLOUD_ERROR = '操作失败，请确认网络连接后重试。';

function isAmbiguousTransportError(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  return error.status === 0 || error.status === 502 || error.status === 503 || error.status === 504;
}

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

export type LoginModalInitialMode = 'login' | 'setup' | 'register';

interface LoginModalProps {
  isOpen: boolean;
  onClose: () => void;
  /** Cloud login/register pass the server-returned user; local auth passes none. */
  onLoginSuccess: (signedInUser?: User) => void;
  /** Optional pre-fetched deployment bootstrap; otherwise fetched on open. */
  bootstrap?: AuthBootstrap;
  /** Optional initial mode hint when opened from the guest welcome screen. */
  initialMode?: LoginModalInitialMode;
}

type Mode = 'login' | 'setup' | 'register' | 'recover' | 'recovery_code';
type RecoveryOrigin = 'register' | 'recover';

const primaryButtonStyle: CSSProperties = {
  marginTop: 20,
  height: 44,
  borderRadius: 22,
  fontSize: 15,
  fontWeight: 500,
};

const headingStyle: CSSProperties = {
  margin: '8px 0 0',
  fontSize: 20,
  fontWeight: 600,
  lineHeight: 1.4,
};

/** Static, credential-free messages: raw server/error text is never shown. */
function cloudErrorMessage(error: unknown, bootstrap: AuthBootstrap | null): string {
  const code = error instanceof ApiError ? error.code : 'request_failed';
  switch (code) {
    case 'invalid_credentials':
      return '用户名或密码不正确，请重试。';
    case 'username_already_taken':
      return '该用户名已被占用，请更换用户名或直接登录。';
    case 'invalid_username':
      return '用户名格式不正确：需为 3–32 位字母、数字、下划线或连字符，且以字母或数字开头和结尾。';
    case 'invalid_password': {
      const minLength = bootstrap?.mode === 'server_multi_user' ? bootstrap.password_policy.min_length : 8;
      const maxBytes = bootstrap?.mode === 'server_multi_user' ? bootstrap.password_policy.max_bytes : 128;
      return `密码不符合要求：至少 ${minLength} 个字符，且 UTF-8 编码不超过 ${maxBytes} 字节。`;
    }
    case 'rate_limited': {
      const seconds = error instanceof ApiError ? error.retryAfterSeconds : null;
      return seconds !== null && seconds > 0
        ? `请求过于频繁，请在 ${seconds} 秒后重试。`
        : '请求过于频繁，请稍后重试。';
    }
    case 'registration_disabled':
      return '当前未开放注册，请联系管理员。';
    case 'invalid_recovery_code':
      return '恢复码不正确或已失效，请核对后重试。';
    case 'legal_consent_required':
      return LEGAL_REQUIRED_ERROR;
    case 'legal_version_outdated':
      return LEGAL_OUTDATED_ERROR;
    default:
      return GENERIC_CLOUD_ERROR;
  }
}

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

export default function LoginModal({
  isOpen,
  onClose,
  onLoginSuccess,
  bootstrap: bootstrapProp,
  initialMode,
}: LoginModalProps) {
  const { token } = theme.useToken();
  const [mode, setMode] = useState<Mode>('login');
  const initialModeRef = useRef(initialMode);
  initialModeRef.current = initialMode;
  const [copiedRecovery, setCopiedRecovery] = useState(false);
  const [bootstrap, setBootstrap] = useState<AuthBootstrap | null>(null);
  const [bootstrapLoading, setBootstrapLoading] = useState(false);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [bootstrapAttempt, setBootstrapAttempt] = useState(0);
  const [displayName, setDisplayName] = useState('');
  const [setupSecret, setSetupSecret] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [recoveryInput, setRecoveryInput] = useState('');
  const [newPassword, setNewPassword] = useState('');
  // One-time recovery code lives only in component memory; never persisted or logged.
  const [recoveryCode, setRecoveryCode] = useState<string | null>(null);
  const [recoveryOrigin, setRecoveryOrigin] = useState<RecoveryOrigin>('register');
  const [registerSessionRecovered, setRegisterSessionRecovered] = useState(false);
  // Cloud legal consent lives strictly in component memory and resets on close/mode switch.
  const [legalInfo, setLegalInfo] = useState<LegalDocumentInfo | null>(null);
  const [legalLoading, setLegalLoading] = useState(false);
  const [legalError, setLegalError] = useState<string | null>(null);
  const [legalAttempt, setLegalAttempt] = useState(0);
  const [legalAccepted, setLegalAccepted] = useState(false);
  const [legalModalOpen, setLegalModalOpen] = useState(false);
  const [legalModalTab, setLegalModalTab] = useState<LegalDocumentTab>('terms');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const legalCheckboxRef = useRef<HTMLInputElement | null>(null);
  const pendingRegisteredUserRef = useRef<User | null>(null);
  const localLoginKey = useRef<string | null>(null);
  const localSetupKey = useRef<string | null>(null);
  const providedBootstrap = useRef(bootstrapProp);
  providedBootstrap.current = bootstrapProp;
  // 每次请求或关闭都会递增；用于丢弃关闭后才返回的旧响应。
  const requestGeneration = useRef(0);

  const isCloud = bootstrap?.mode === 'server_multi_user';
  const isLocal = bootstrap?.mode === 'local_single_user';
  const isSetup = mode === 'setup' && isLocal;
  const registrationOpen = bootstrap?.mode === 'server_multi_user' && bootstrap.registration_open;
  const passwordMinLength =
    bootstrap?.mode === 'server_multi_user' ? bootstrap.password_policy.min_length : 8;
  const passwordMaxBytes =
    bootstrap?.mode === 'server_multi_user' ? bootstrap.password_policy.max_bytes : 128;

  // Every open starts from a clean in-memory form and (unless injected) fetches
  // the deployment mode before showing either local or Cloud sign-in UI.
  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    requestGeneration.current += 1;
    localLoginKey.current = null;
    localSetupKey.current = null;
    setMode('login');
    setDisplayName('');
    setSetupSecret('');
    setUsername('');
    setPassword('');
    setRecoveryInput('');
    setNewPassword('');
    setRecoveryCode(null);
    setCopiedRecovery(false);
    setRecoveryOrigin('register');
    setRegisterSessionRecovered(false);
    pendingRegisteredUserRef.current = null;
    setLegalInfo(null);
    setLegalLoading(false);
    setLegalError(null);
    setLegalAccepted(false);
    setLegalModalOpen(false);
    setLegalModalTab('terms');
    setError(null);
    setNotice(null);
    setLoading(false);
    setBootstrap(null);
    setBootstrapError(null);

    const applyInitialMode = (result: AuthBootstrap) => {
      const requested = initialModeRef.current;
      if (!requested) return;
      if (result.mode === 'server_multi_user' && requested === 'register' && result.registration_open) {
        setMode('register');
      } else if (result.mode === 'local_single_user' && requested === 'setup') {
        setMode('setup');
      }
    };

    const provided = providedBootstrap.current;
    if (provided) {
      setBootstrap(provided);
      setBootstrapLoading(false);
      applyInitialMode(provided);
      useAuthStore.getState().applyBootstrap(provided);
      return () => {
        cancelled = true;
      };
    }

    setBootstrapLoading(true);
    authService
      .bootstrap()
      .then((result) => {
        if (cancelled) return;
        setBootstrap(result);
        applyInitialMode(result);
        useAuthStore.getState().applyBootstrap(result);
      })
      .catch(() => {
        if (cancelled) return;
        setBootstrapError(BOOTSTRAP_ERROR);
      })
      .finally(() => {
        if (!cancelled) setBootstrapLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, bootstrapAttempt]);

  // Fetch public legal policy info only in Cloud mode; local mode never requests or renders it.
  useEffect(() => {
    if (!isOpen || !isCloud) return;
    let cancelled = false;
    setLegalLoading(true);
    setLegalError(null);
    authService
      .legal()
      .then((result) => {
        if (cancelled) return;
        setLegalInfo(result);
      })
      .catch(() => {
        if (cancelled) return;
        setLegalError(LEGAL_FETCH_ERROR);
      })
      .finally(() => {
        if (!cancelled) setLegalLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, isCloud, legalAttempt]);

  const finishPendingRegistration = () => {
    const pendingUser = pendingRegisteredUserRef.current;
    pendingRegisteredUserRef.current = null;
    setRegisterSessionRecovered(false);
    setRecoveryCode(null);
    if (pendingUser) onLoginSuccess(pendingUser);
  };

  const handleClose = () => {
    const shouldFinalizeRegistration =
      mode === 'recovery_code' &&
      recoveryOrigin === 'register' &&
      pendingRegisteredUserRef.current !== null;
    requestGeneration.current += 1;
    localLoginKey.current = null;
    localSetupKey.current = null;
    setMode('login');
    setDisplayName('');
    setSetupSecret('');
    setUsername('');
    setPassword('');
    setRecoveryInput('');
    setNewPassword('');
    setRecoveryCode(null);
    setCopiedRecovery(false);
    setRecoveryOrigin('register');
    setLegalAccepted(false);
    setLegalModalOpen(false);
    setError(null);
    setNotice(null);
    setLoading(false);
    if (shouldFinalizeRegistration) {
      finishPendingRegistration();
    } else {
      pendingRegisteredUserRef.current = null;
      setRegisterSessionRecovered(false);
    }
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

  const showCloudLogin = () => {
    setMode('login');
    setPassword('');
    setRecoveryInput('');
    setNewPassword('');
    setRecoveryCode(null);
    setRegisterSessionRecovered(false);
    setLegalAccepted(false);
    setError(null);
    setNotice(null);
  };

  const showRegister = () => {
    if (!isCloud || !registrationOpen) return;
    setMode('register');
    setPassword('');
    setLegalAccepted(false);
    setError(null);
    setNotice(null);
  };

  const showRecover = () => {
    if (!isCloud) return;
    setMode('recover');
    setPassword('');
    setRecoveryInput('');
    setNewPassword('');
    setError(null);
    setNotice(null);
  };

  const openLegalModal = (tab: LegalDocumentTab) => {
    setLegalModalTab(tab);
    setLegalModalOpen(true);
  };

  const handleRecoveryAcknowledged = () => {
    const origin = recoveryOrigin;
    if (origin === 'register') {
      handleClose();
      return;
    }
    setRecoveryCode(null);
    showCloudLogin();
    setNotice('密码已重置，请使用新密码登录。');
  };

  const resolveLegalVersions = (): { terms_version: string; privacy_version: string } | null => {
    if (legalError) return null;
    const termsVersion =
      legalInfo?.terms_version ??
      (bootstrap?.mode === 'server_multi_user' ? bootstrap.legal?.terms_version ?? null : null);
    const privacyVersion =
      legalInfo?.privacy_version ??
      (bootstrap?.mode === 'server_multi_user' ? bootstrap.legal?.privacy_version ?? null : null);
    if (!termsVersion || !privacyVersion) return null;
    return { terms_version: termsVersion, privacy_version: privacyVersion };
  };

  const submitCloud = async (
    generation: number,
    legalConsent?: { legal_accepted: true; terms_version: string; privacy_version: string },
  ): Promise<void> => {
    const hadUserBeforeRegister = useAuthStore.getState().user !== null;
    try {
      if (mode === 'login') {
        const result = await authService.login({
          username: username.trim(),
          password,
          ...legalConsent,
        });
        setPassword('');
        // The Cloud login response already carries the authoritative user.
        onLoginSuccess(result.user);
        if (generation === requestGeneration.current) handleClose();
      } else if (mode === 'register') {
        const result = await authService.register({
          username: username.trim(),
          password,
          ...legalConsent,
        });
        if (generation === requestGeneration.current) {
          // Defer onLoginSuccess until the user acknowledges the one-time
          // recovery code so GuestChat does not unmount this modal early.
          pendingRegisteredUserRef.current = result.user;
          setPassword('');
          setRegisterSessionRecovered(false);
          setRecoveryCode(result.recovery_code);
          setRecoveryOrigin('register');
          setMode('recovery_code');
        } else {
          onLoginSuccess(result.user);
        }
      } else if (mode === 'recover') {
        const result = await authService.recover({
          username: username.trim(),
          recovery_code: recoveryInput.trim(),
          new_password: newPassword,
        });
        if (generation === requestGeneration.current) {
          setRecoveryInput('');
          setNewPassword('');
          setPassword('');
          setRecoveryCode(result.recovery_code);
          setRecoveryOrigin('recover');
          setMode('recovery_code');
        }
      }
    } catch (rawError) {
      if (generation !== requestGeneration.current) return;
      if (mode === 'register' && !hadUserBeforeRegister && isAmbiguousTransportError(rawError)) {
        try {
          const confirmedUser = await authService.me();
          if (generation !== requestGeneration.current) return;
          pendingRegisteredUserRef.current = confirmedUser;
          setPassword('');
          setRecoveryCode(null);
          setRegisterSessionRecovered(true);
          setRecoveryOrigin('register');
          setMode('recovery_code');
          return;
        } catch {
          if (generation !== requestGeneration.current) return;
          setError(REGISTER_UNKNOWN_ERROR);
          return;
        }
      }
      const code = rawError instanceof ApiError ? rawError.code : 'request_failed';
      if (code === 'legal_version_outdated') {
        setLegalAccepted(false);
        setLegalAttempt((value) => value + 1);
      } else if (code === 'legal_consent_required') {
        setLegalAccepted(false);
        legalCheckboxRef.current?.focus();
      }
      setError(cloudErrorMessage(rawError, bootstrap));
    } finally {
      if (generation === requestGeneration.current) setLoading(false);
    }
  };

  const handleSubmit = async () => {
    if (loading) return;

    if (isCloud && bootstrap) {
      if (mode === 'login' && (!username.trim() || !password)) return;
      if (mode === 'register' && (!registrationOpen || !username.trim() || !password)) return;
      if (mode === 'recover' && (!username.trim() || !recoveryInput.trim() || !newPassword)) return;
      if (mode !== 'login' && mode !== 'register' && mode !== 'recover') return;

      let legalConsent:
        | { legal_accepted: true; terms_version: string; privacy_version: string }
        | undefined;
      if (mode === 'login' || mode === 'register') {
        if (!legalAccepted) {
          setError(LEGAL_REQUIRED_ERROR);
          legalCheckboxRef.current?.focus();
          return;
        }
        const versions = resolveLegalVersions();
        if (!versions) {
          setError(legalError ?? '正在获取最新协议版本，请稍后再试。');
          return;
        }
        legalConsent = { legal_accepted: true, ...versions };
      }

      const generation = requestGeneration.current + 1;
      requestGeneration.current = generation;
      setLoading(true);
      setError(null);
      setNotice(null);
      await submitCloud(generation, legalConsent);
      return;
    }

    if (!isLocal || (mode !== 'login' && mode !== 'setup')) return;
    const localSetupMode = mode === 'setup';
    if (localSetupMode && (!displayName.trim() || !setupSecret)) return;

    const generation = requestGeneration.current + 1;
    requestGeneration.current = generation;
    setLoading(true);
    setError(null);
    setNotice(null);

    try {
      if (localSetupMode) {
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
      if (localSetupMode && code === 'authentication_required') {
        setError('初始化密钥不正确，请核对应用启动时配置的 Setup Secret。');
        return;
      }
      if (localSetupMode && code === 'invalid_display_name') {
        setError('显示名称不能为空，且不能超过 128 个字符。');
        return;
      }
      setError(localSetupMode ? '初始化失败，请确认本地服务已启动后重试。' : '登录失败，请确认本地服务已启动后重试。');
    } finally {
      if (generation === requestGeneration.current) setLoading(false);
    }
  };

  const canGoBack = isSetup || (isCloud && (mode === 'register' || mode === 'recover'));
  const dialogTitle = isSetup
    ? '初始化本地账户'
    : isCloud && mode === 'register'
      ? '注册 NekoMeow 账户'
      : isCloud && mode === 'recover'
        ? '找回云账户'
        : isCloud && mode === 'recovery_code'
          ? '保存恢复码'
          : '登录 NekoMeow';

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
      {canGoBack ? (
        <ActionIcon
          aria-label="返回"
          icon={ArrowLeft}
          size={20}
          title="返回"
          onClick={isSetup ? showLogin : showCloudLogin}
        />
      ) : (
        <span />
      )}
      <ActionIcon aria-label="关闭" icon={X} size={20} title="关闭" onClick={handleClose} />
    </div>
  );

  const loginBody = (
    <Flexbox align="center" style={{ width: '100%' }}>
      <NekoMascot action="wink" play="loop" size={56} label="NekoMeow" style={{ marginTop: 8 }} />
      <NekoWordmark
        height={26}
        variant={loading ? 'wave' : 'chase'}
        play="loop"
        decorative
        testId="login-wordmark"
        style={{ marginTop: 14 }}
      />
      <h2
        style={{
          margin: '10px 0 0',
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
        进入 NekoMeow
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
      <p style={{ margin: '8px 0 0', fontSize: 12, lineHeight: 1.5, color: token.colorTextSecondary }}>
        不知道 Setup Secret？查看应用启动终端或本地 <code>.env.local</code> 中的 <code>OTAKUNEKO_LOCAL_SETUP_SECRET</code>。
      </p>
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

  const loadingBody = (
    <Flexbox align="center" justify="center" style={{ width: '100%', minHeight: 160 }}>
      <p style={{ margin: 0, fontSize: 14, color: token.colorTextSecondary }}>正在确认登录方式…</p>
    </Flexbox>
  );

  const bootstrapErrorBody = (
    <Flexbox style={{ width: '100%' }}>
      <h2 style={{ ...headingStyle, color: token.colorText }}>无法打开登录</h2>
      <StatusNote tone="error">{bootstrapError ?? BOOTSTRAP_ERROR}</StatusNote>
      <Button block style={primaryButtonStyle} type="primary" onClick={() => setBootstrapAttempt((value) => value + 1)}>
        重试
      </Button>
    </Flexbox>
  );

  const legalConsentControl = (
    <div style={{ marginTop: 14, width: '100%' }}>
      <label
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          gap: 8,
          fontSize: 12.5,
          lineHeight: 1.5,
          color: token.colorTextSecondary,
          cursor: loading ? 'not-allowed' : 'pointer',
        }}
      >
        <input
          ref={legalCheckboxRef}
          type="checkbox"
          checked={legalAccepted}
          disabled={loading}
          aria-label="我已阅读并同意《用户协议》和《隐私政策》"
          style={{ marginTop: 3, flexShrink: 0 }}
          onChange={(event) => {
            setLegalAccepted(event.target.checked);
            if (event.target.checked && error === LEGAL_REQUIRED_ERROR) setError(null);
          }}
        />
        <span>
          我已阅读并同意
          <button
            type="button"
            onClick={(event) => {
              event.preventDefault();
              openLegalModal('terms');
            }}
            style={{
              background: 'none',
              border: 0,
              padding: '0 2px',
              color: token.colorPrimary,
              cursor: 'pointer',
              fontSize: 'inherit',
              textDecoration: 'underline',
            }}
          >
            《用户协议》
          </button>
          和
          <button
            type="button"
            onClick={(event) => {
              event.preventDefault();
              openLegalModal('privacy');
            }}
            style={{
              background: 'none',
              border: 0,
              padding: '0 2px',
              color: token.colorPrimary,
              cursor: 'pointer',
              fontSize: 'inherit',
              textDecoration: 'underline',
            }}
          >
            《隐私政策》
          </button>
        </span>
      </label>
      {legalError ? (
        <div
          style={{
            marginTop: 6,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            fontSize: 12,
            color: token.colorErrorText,
          }}
        >
          <span>{legalError}</span>
          <Button size="small" type="text" onClick={() => setLegalAttempt((value) => value + 1)}>
            重试
          </Button>
        </div>
      ) : null}
    </div>
  );

  const cloudLoginBody = (
    <Flexbox style={{ width: '100%' }}>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, marginTop: 8 }}>
        <NekoMascot action="wink" play="loop" size={56} label="NekoMeow" />
        <NekoWordmark height={24} variant={loading ? 'wave' : 'chase'} play="loop" decorative />
      </div>
      <h2 style={{ ...headingStyle, marginTop: 12, color: token.colorText, textAlign: 'center' }}>欢迎回来</h2>
      <p style={{ margin: '6px 0 0', fontSize: 14, lineHeight: 1.5, color: token.colorTextSecondary, textAlign: 'center' }}>
        把想体验的作品排进周计划 · 登录 NekoMeow 云账户以继续
      </p>
      {notice && <StatusNote tone="info">{notice}</StatusNote>}
      {error && <StatusNote tone="error">{error}</StatusNote>}
      <label style={{ marginTop: 18, fontSize: 13, color: token.colorTextSecondary }}>
        用户名
        <Input
          aria-label="用户名"
          autoComplete="username"
          disabled={loading}
          placeholder="输入用户名"
          style={{ marginTop: 6 }}
          value={username}
          onChange={(event) => {
            setError(null);
            setUsername(event.target.value);
          }}
        />
      </label>
      <label style={{ marginTop: 14, fontSize: 13, color: token.colorTextSecondary }}>
        密码
        <InputPassword
          aria-label="密码"
          autoComplete="current-password"
          disabled={loading}
          placeholder="输入密码"
          style={{ marginTop: 6 }}
          value={password}
          onChange={(event) => {
            setError(null);
            setPassword(event.target.value);
          }}
        />
      </label>
      {legalConsentControl}
      <Button
        block
        disabled={!username.trim() || !password}
        loading={loading}
        style={primaryButtonStyle}
        type="primary"
        onClick={handleSubmit}
      >
        登录
      </Button>
      {registrationOpen && (
        <Button
          disabled={loading}
          style={{ marginTop: 8, color: token.colorTextSecondary, fontSize: 13 }}
          type="text"
          onClick={showRegister}
        >
          还没有账户？注册
        </Button>
      )}
      <Button
        disabled={loading}
        style={{ marginTop: registrationOpen ? 0 : 8, color: token.colorTextSecondary, fontSize: 13 }}
        type="text"
        onClick={showRecover}
      >
        忘记密码？使用恢复码找回
      </Button>
    </Flexbox>
  );

  const cloudRegisterBody = (
    <Flexbox style={{ width: '100%' }}>
      <h2 style={{ ...headingStyle, color: token.colorText }}>注册 NekoMeow 账户</h2>
      <p style={{ margin: '6px 0 0', fontSize: 14, lineHeight: 1.5, color: token.colorTextSecondary }}>
        创建云账户并立即登录。注册成功后会生成恢复码，仅显示一次，请立即妥善保存。
      </p>
      {notice && <StatusNote tone="info">{notice}</StatusNote>}
      {error && <StatusNote tone="error">{error}</StatusNote>}
      <label style={{ marginTop: 18, fontSize: 13, color: token.colorTextSecondary }}>
        用户名
        <Input
          aria-label="用户名"
          autoComplete="username"
          disabled={loading}
          placeholder="3–32 位字母、数字、下划线或连字符"
          style={{ marginTop: 6 }}
          value={username}
          onChange={(event) => {
            setError(null);
            setUsername(event.target.value);
          }}
        />
      </label>
      <label style={{ marginTop: 14, fontSize: 13, color: token.colorTextSecondary }}>
        密码
        <InputPassword
          aria-label="密码"
          autoComplete="new-password"
          disabled={loading}
          placeholder="输入密码"
          style={{ marginTop: 6 }}
          value={password}
          onChange={(event) => {
            setError(null);
            setPassword(event.target.value);
          }}
        />
      </label>
      <p style={{ margin: '6px 0 0', fontSize: 12, lineHeight: 1.5, color: token.colorTextSecondary }}>
        密码至少 {passwordMinLength} 个字符，且 UTF-8 编码不超过 {passwordMaxBytes} 字节。
      </p>
      {legalConsentControl}
      <Button
        block
        disabled={!registrationOpen || !username.trim() || !password}
        loading={loading}
        style={primaryButtonStyle}
        type="primary"
        onClick={handleSubmit}
      >
        注册并登录
      </Button>
      <Button
        disabled={loading}
        style={{ marginTop: 8, color: token.colorTextSecondary, fontSize: 13 }}
        type="text"
        onClick={showCloudLogin}
      >
        已有账户？返回登录
      </Button>
    </Flexbox>
  );

  const cloudRecoverBody = (
    <Flexbox style={{ width: '100%' }}>
      <h2 style={{ ...headingStyle, color: token.colorText }}>使用恢复码重置密码</h2>
      <p style={{ margin: '6px 0 0', fontSize: 14, lineHeight: 1.5, color: token.colorTextSecondary }}>
        输入用户名、恢复码和新密码。重置后所有登录会话将失效，并生成新的恢复码（仅显示一次）。
      </p>
      {notice && <StatusNote tone="info">{notice}</StatusNote>}
      {error && <StatusNote tone="error">{error}</StatusNote>}
      <label style={{ marginTop: 18, fontSize: 13, color: token.colorTextSecondary }}>
        用户名
        <Input
          aria-label="用户名"
          autoComplete="username"
          disabled={loading}
          placeholder="输入用户名"
          style={{ marginTop: 6 }}
          value={username}
          onChange={(event) => {
            setError(null);
            setUsername(event.target.value);
          }}
        />
      </label>
      <label style={{ marginTop: 14, fontSize: 13, color: token.colorTextSecondary }}>
        恢复码
        <Input
          aria-label="恢复码"
          autoComplete="off"
          disabled={loading}
          placeholder="输入恢复码"
          style={{ marginTop: 6 }}
          value={recoveryInput}
          onChange={(event) => {
            setError(null);
            setRecoveryInput(event.target.value);
          }}
        />
      </label>
      <label style={{ marginTop: 14, fontSize: 13, color: token.colorTextSecondary }}>
        新密码
        <InputPassword
          aria-label="新密码"
          autoComplete="new-password"
          disabled={loading}
          placeholder="输入新密码"
          style={{ marginTop: 6 }}
          value={newPassword}
          onChange={(event) => {
            setError(null);
            setNewPassword(event.target.value);
          }}
        />
      </label>
      <p style={{ margin: '6px 0 0', fontSize: 12, lineHeight: 1.5, color: token.colorTextSecondary }}>
        新密码至少 {passwordMinLength} 个字符，且 UTF-8 编码不超过 {passwordMaxBytes} 字节。
      </p>
      <Button
        block
        disabled={!username.trim() || !recoveryInput.trim() || !newPassword}
        loading={loading}
        style={primaryButtonStyle}
        type="primary"
        onClick={handleSubmit}
      >
        重置密码
      </Button>
      <Button
        disabled={loading}
        style={{ marginTop: 8, color: token.colorTextSecondary, fontSize: 13 }}
        type="text"
        onClick={showCloudLogin}
      >
        返回登录
      </Button>
    </Flexbox>
  );

  const recoveryCodeBody = recoveryCode ? (
    <Flexbox style={{ width: '100%' }}>
      <h2 style={{ ...headingStyle, color: token.colorText }}>请保存恢复码</h2>
      <StatusNote tone="info">
        恢复码仅显示一次，关闭后将无法再次查看，也不会保存在浏览器中。
        {recoveryOrigin === 'register'
          ? '账户已创建并登录，请保存后继续。'
          : '密码已重置，请保存新的恢复码后使用新密码登录。'}
      </StatusNote>
      <p style={{ margin: '16px 0 0', fontSize: 13, color: token.colorTextSecondary }}>新的恢复码</p>
      <div
        role="group"
        aria-label="新的恢复码"
        style={{
          marginTop: 6,
          padding: '10px 12px',
          borderRadius: 10,
          border: `1px dashed ${token.colorSplit}`,
          background: token.colorFillTertiary,
          color: token.colorText,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <code data-testid="recovery-code" style={{ fontSize: 14, wordBreak: 'break-all', userSelect: 'all', flex: 1 }}>
          {recoveryCode}
        </code>
        <Button
          size="small"
          type="text"
          onClick={() => {
            if (typeof navigator !== 'undefined' && navigator.clipboard) {
              void navigator.clipboard.writeText(recoveryCode).then(() => {
                setCopiedRecovery(true);
                setTimeout(() => setCopiedRecovery(false), 1800);
              });
            }
          }}
        >
          {copiedRecovery ? '已复制' : '复制'}
        </Button>
      </div>
      <Button block loading={loading} style={primaryButtonStyle} type="primary" onClick={handleRecoveryAcknowledged}>
        {recoveryOrigin === 'register' ? '我已保存，进入 NekoMeow' : '我已保存，返回登录'}
      </Button>
    </Flexbox>
  ) : registerSessionRecovered ? (
    <Flexbox style={{ width: '100%' }}>
      <h2 style={{ ...headingStyle, color: token.colorText }}>注册会话已建立</h2>
      <StatusNote tone="info">
        已检测到当前登录会话生效，无需重复注册或重新登录。由于网络中断，未能显示本次一次性恢复码，建议进入应用后在账号设置中处理。
      </StatusNote>
      <Button block loading={loading} style={primaryButtonStyle} type="primary" onClick={handleRecoveryAcknowledged}>
        进入 NekoMeow
      </Button>
    </Flexbox>
  ) : null;

  const modalBody = bootstrapLoading
    ? loadingBody
    : bootstrapError
      ? bootstrapErrorBody
      : bootstrap === null
        ? loadingBody
        : bootstrap.mode === 'local_single_user'
          ? isSetup
            ? setupBody
            : loginBody
          : mode === 'register'
            ? cloudRegisterBody
            : mode === 'recover'
              ? cloudRecoverBody
              : mode === 'recovery_code'
                ? (recoveryCodeBody ?? cloudLoginBody)
                : cloudLoginBody;


  return (
    <ConfigProvider
      theme={{ token: { colorBgElevated: token.colorBgContainer } }}
    >
      <Modal
        centered
        closable={false}
        footer={null}
        mask={{ closable: !loading && mode !== 'recovery_code' }}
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
        title={<span style={srOnly}>{dialogTitle}</span>}
        width={440}
        onCancel={handleClose}
      >
        <Flexbox style={{ width: '100%', padding: '12px 24px 24px' }}>
          {header}
          {modalBody}
        </Flexbox>
      </Modal>
      {isCloud ? (
        <LegalDocumentsModal
          open={legalModalOpen}
          activeTab={legalModalTab}
          onTabChange={setLegalModalTab}
          onClose={() => setLegalModalOpen(false)}
          legalInfo={legalInfo}
          loading={legalLoading}
          error={legalError}
          onRetry={() => setLegalAttempt((value) => value + 1)}
        />
      ) : null}
    </ConfigProvider>
  );
}
