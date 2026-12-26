import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  bootstrap: vi.fn(),
  legal: vi.fn(),
  setup: vi.fn(),
  loginLocal: vi.fn(),
  register: vi.fn(),
  login: vi.fn(),
  recover: vi.fn(),
  changePassword: vi.fn(),
  logout: vi.fn(),
  logoutAll: vi.fn(),
  me: vi.fn(),
}));

vi.mock('@/services/v2/auth', () => ({ authService: mocks }));

vi.mock('next/image', async () => {
  const React = await import('react');
  return {
    default: ({ alt, src }: { alt?: string; src?: string }) =>
      React.createElement('img', { alt, src }),
  };
});

vi.mock('antd', async () => {
  const React = await import('react');
  const token = {
    colorBgContainer: '#ffffff',
    colorPrimary: '#1677ff',
    colorPrimaryBg: '#e6f4ff',
    colorText: '#111111',
    colorTextSecondary: '#666666',
    colorFillTertiary: '#f5f5f5',
    colorFillQuaternary: '#fafafa',
    colorSplit: '#dddddd',
    colorErrorBg: '#ffeeee',
    colorErrorText: '#990000',
  };
  return {
    Button: ({
      children,
      onClick,
      disabled,
      'aria-label': ariaLabel,
    }: {
      children?: ReactNode;
      onClick?: () => void;
      disabled?: boolean;
      'aria-label'?: string;
    }) => React.createElement('button', { type: 'button', onClick, disabled, 'aria-label': ariaLabel }, children),
    ConfigProvider: ({ children }: { children?: ReactNode }) =>
      React.createElement(React.Fragment, null, children),
    Modal: ({ open, title, children, footer }: { open?: boolean; title?: ReactNode; children?: ReactNode; footer?: ReactNode }) =>
      open
        ? React.createElement(
            'div',
            { role: 'dialog', 'aria-modal': 'true' },
            React.createElement('span', { style: { display: 'none' } }, title),
            children,
            footer,
          )
        : null,
    theme: { useToken: () => ({ token }) },
  };
});

vi.mock('@lobehub/ui', async () => {
  const React = await import('react');
  const h = React.createElement;
  type ControlProps = {
    children?: ReactNode;
    onClick?: () => void;
    disabled?: boolean;
    loading?: boolean;
    icon?: unknown;
    block?: boolean;
    type?: string;
    size?: number;
    title?: string;
    style?: Record<string, unknown>;
    [key: string]: unknown;
  };
  const Button = ({ children, onClick, disabled, loading, style }: ControlProps) =>
    h('button', { type: 'button', disabled: disabled || loading, onClick, style }, children);
  const ActionIcon = ({ onClick, disabled, title, style, 'aria-label': ariaLabel }: ControlProps) =>
    h('button', { type: 'button', disabled, onClick, style, 'aria-label': ariaLabel }, title ?? null);
  const Flexbox = ({ children, style }: ControlProps) => h('div', { style }, children);
  const Input = ({ value, onChange, ...rest }: ControlProps) =>
    h('input', { ...rest, value: value ?? '', onChange });
  const InputPassword = ({ value, onChange, ...rest }: ControlProps) =>
    h('input', { ...rest, type: 'password', value: value ?? '', onChange });
  return { ActionIcon, Button, Flexbox, Input, InputPassword };
});

import LoginModal from './LoginModal';
import { ApiError } from '@/services/v2/http';
import { setIdentityMode } from '@/services/agent/identity';
import { API_KEYS_STORAGE_KEY, DEFAULT_PROVIDER_CONFIG, useApiStore } from '@/store/useApiStore';
import { useAuthStore } from '@/stores/useAuthStore';
import type { AuthBootstrap } from '@/services/v2/types';

const localBootstrap: AuthBootstrap = { mode: 'local_single_user', owner_initialized: true };
const cloudBootstrap: AuthBootstrap = {
  mode: 'server_multi_user',
  registration_open: true,
  auth_methods: ['password'],
  password_policy: { min_length: 8, max_bytes: 128 },
  recovery_code_supported: true,
  legal: {
    required: true,
    terms_version: '2026-12-25.v1',
    privacy_version: '2026-12-25.v1',
  },
};
const cloudLegal = {
  mode: 'server_multi_user' as const,
  required: true,
  terms_version: '2026-12-25.v1',
  privacy_version: '2026-12-25.v1',
  operator_name: 'NekoMeow 测试维护者',
  contact_email: 'contact@example.test',
  conversation_retention: { status: 'disabled' as const, days: 0 },
};
const cloudUser = { user_id: 'user-cloud-1', tenant_id: 'tenant-cloud-1', display_name: 'Alice', status: 'active' };

function storageContains(storage: Storage, needle: string): boolean {
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index);
    if (key === null) continue;
    if (key.includes(needle) || (storage.getItem(key) ?? '').includes(needle)) return true;
  }
  return false;
}

function renderModal(props: Partial<ComponentProps<typeof LoginModal>> = {}) {
  const onClose = vi.fn();
  const onLoginSuccess = vi.fn();
  const view = render(
    <LoginModal isOpen onClose={onClose} onLoginSuccess={onLoginSuccess} {...props} />,
  );
  return { ...view, onClose, onLoginSuccess };
}

describe('LoginModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.legal.mockResolvedValue(cloudLegal);
    setIdentityMode(null);
    useAuthStore.setState({
      status: 'idle',
      user: null,
      identityMode: null,
      bootstrap: null,
      identityEpoch: 0,
      error: null,
    });
    useApiStore.setState({ config: JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)) });
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it('keeps the existing local login/setup UI and hides Cloud-only fields', async () => {
    mocks.bootstrap.mockResolvedValue(localBootstrap);
    const { onLoginSuccess, onClose } = renderModal();

    await screen.findByRole('heading', { name: '欢迎回来' });
    expect(mocks.bootstrap).toHaveBeenCalledTimes(1);
    expect(mocks.legal).not.toHaveBeenCalled();
    expect(screen.queryByRole('checkbox', { name: /用户协议/ })).toBeNull();
    expect(screen.queryByLabelText('用户名')).toBeNull();
    expect(screen.queryByRole('button', { name: /注册/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '首次使用？初始化本地账户' }));
    expect(screen.getByRole('heading', { name: '初始化本地账户' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '返回' }));

    mocks.loginLocal.mockResolvedValue({ authenticated: true });
    fireEvent.click(screen.getByRole('button', { name: '进入 NekoMeow' }));
    await waitFor(() => expect(onLoginSuccess).toHaveBeenCalledTimes(1));
    expect(mocks.loginLocal).toHaveBeenCalledWith({ idempotencyKey: expect.any(String) });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('fetches Cloud bootstrap on open, shows registration only when open, and hides local setup', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    renderModal();

    await screen.findByRole('heading', { name: '欢迎回来' });
    expect(screen.getByLabelText('用户名')).toBeTruthy();
    expect(screen.getByLabelText('密码')).toBeTruthy();
    expect(screen.getByRole('button', { name: '还没有账户？注册' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '忘记密码？使用恢复码找回' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /初始化本地账户/ })).toBeNull();
    expect(screen.queryByText('使用此设备的本地账户继续')).toBeNull();
    expect(useAuthStore.getState().identityMode).toBe('server_multi_user');
  });

  it('hides the register entry when Cloud registration is closed and accepts an injected bootstrap', async () => {
    renderModal({ bootstrap: { ...cloudBootstrap, registration_open: false } });

    await screen.findByRole('heading', { name: '欢迎回来' });
    expect(mocks.bootstrap).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '还没有账户？注册' })).toBeNull();
    expect(screen.getByRole('button', { name: '忘记密码？使用恢复码找回' })).toBeTruthy();
  });

  it('logs in with username/password and notifies the existing sign-in callback', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.login.mockResolvedValue({ authenticated: true, user: cloudUser });
    const { onLoginSuccess, onClose } = renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'alice_01' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Login-Password-123' } });
    fireEvent.click(screen.getByRole('button', { name: '登录' }));
    await screen.findByText('请先阅读并勾选同意《用户协议》和《隐私政策》后再继续。');
    expect(mocks.login).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('checkbox', { name: /我已阅读并同意/ }));
    fireEvent.click(screen.getByRole('button', { name: '登录' }));

    await waitFor(() => expect(onLoginSuccess).toHaveBeenCalledTimes(1));
    expect(onLoginSuccess).toHaveBeenCalledWith(cloudUser);
    expect(mocks.login).toHaveBeenCalledWith({
      username: 'alice_01',
      password: 'Login-Password-123',
      legal_accepted: true,
      terms_version: '2026-12-25.v1',
      privacy_version: '2026-12-25.v1',
    });
    expect(mocks.loginLocal).not.toHaveBeenCalled();
    expect(mocks.setup).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('maps invalid_credentials to a friendly error without echoing the password', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.login.mockRejectedValue(new ApiError(401, 'invalid_credentials', 'POST /api/v2/auth/login'));
    renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'alice_01' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Never-Echo-This-Password' } });
    fireEvent.click(screen.getByRole('checkbox', { name: /我已阅读并同意/ }));
    fireEvent.click(screen.getByRole('button', { name: '登录' }));

    await screen.findByText('用户名或密码不正确，请重试。');
    expect(document.body.textContent).not.toContain('Never-Echo-This-Password');
  });

  it('registers, shows the new recovery code once in memory, and never persists or logs it', async () => {
    const recoveryCode = 'RECOVERY-ONCE-SECRET-ABC123';
    const consoleLog = vi.spyOn(console, 'log').mockImplementation(() => undefined);
    const consoleWarn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    try {
      mocks.bootstrap.mockResolvedValue(cloudBootstrap);
      mocks.register.mockResolvedValue({ user: cloudUser, recovery_code: recoveryCode });
      const { onLoginSuccess, onClose } = renderModal();
      await screen.findByRole('heading', { name: '欢迎回来' });
      fireEvent.click(screen.getByRole('button', { name: '还没有账户？注册' }));
      expect(screen.getByRole('heading', { name: '注册 NekoMeow 账户' })).toBeTruthy();
      expect(screen.getByText(/恢复码，仅显示一次/)).toBeTruthy();

      fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'new_user' } });
      fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Register-Password-123' } });
      fireEvent.click(screen.getByRole('checkbox', { name: /我已阅读并同意/ }));
      fireEvent.click(screen.getByRole('button', { name: '注册并登录' }));

      await screen.findByText(recoveryCode);
      expect(mocks.register).toHaveBeenCalledWith({
        username: 'new_user',
        password: 'Register-Password-123',
        legal_accepted: true,
        terms_version: '2026-12-25.v1',
        privacy_version: '2026-12-25.v1',
      });
      // Deferred until acknowledgement so GuestChat will not unmount the modal before the user saves the code.
      expect(onLoginSuccess).not.toHaveBeenCalled();
      expect(onClose).not.toHaveBeenCalled();
      expect(screen.getByText(/恢复码仅显示一次/)).toBeTruthy();
      expect(storageContains(window.localStorage, recoveryCode)).toBe(false);
      expect(storageContains(window.sessionStorage, recoveryCode)).toBe(false);
      expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
      for (const spy of [consoleLog, consoleWarn, consoleError]) {
        expect(JSON.stringify(spy.mock.calls)).not.toContain(recoveryCode);
      }

      fireEvent.click(screen.getByRole('button', { name: '我已保存，进入 NekoMeow' }));
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      expect(onLoginSuccess).toHaveBeenCalledTimes(1);
      expect(onLoginSuccess).toHaveBeenCalledWith(cloudUser);
      expect(mocks.login).not.toHaveBeenCalled();
      expect(screen.queryByText(recoveryCode)).toBeNull();
    } finally {
      consoleLog.mockRestore();
      consoleWarn.mockRestore();
      consoleError.mockRestore();
    }
  });

  it('recovers with a recovery code, shows Retry-After, rotates the code, and returns to login', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    const { onLoginSuccess } = renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });
    fireEvent.click(screen.getByRole('button', { name: '忘记密码？使用恢复码找回' }));
    expect(screen.getByRole('heading', { name: '使用恢复码重置密码' })).toBeTruthy();

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'alice_01' } });
    fireEvent.change(screen.getByLabelText('恢复码'), { target: { value: 'OLD-RECOVERY-CODE-XYZ' } });
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'New-Password-456' } });
    mocks.recover.mockRejectedValueOnce(
      new ApiError(429, 'rate_limited', 'POST /api/v2/auth/password/recover', null, null, 30),
    );
    fireEvent.click(screen.getByRole('button', { name: '重置密码' }));
    await screen.findByText('请求过于频繁，请在 30 秒后重试。');
    expect(document.body.textContent).not.toContain('OLD-RECOVERY-CODE-XYZ');
    expect(document.body.textContent).not.toContain('New-Password-456');

    mocks.recover.mockResolvedValueOnce({ recovery_code: 'NEW-RECOVERY-CODE-789' });
    fireEvent.click(screen.getByRole('button', { name: '重置密码' }));
    await screen.findByText('NEW-RECOVERY-CODE-789');
    expect(mocks.recover).toHaveBeenLastCalledWith({
      username: 'alice_01',
      recovery_code: 'OLD-RECOVERY-CODE-XYZ',
      new_password: 'New-Password-456',
    });
    expect(onLoginSuccess).not.toHaveBeenCalled();
    expect(screen.getByText(/仅显示一次/)).toBeTruthy();
    expect(storageContains(window.localStorage, 'NEW-RECOVERY-CODE-789')).toBe(false);
    expect(storageContains(window.sessionStorage, 'NEW-RECOVERY-CODE-789')).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: '我已保存，返回登录' }));
    expect(screen.getByRole('heading', { name: '欢迎回来' })).toBeTruthy();
    expect(screen.queryByText('NEW-RECOVERY-CODE-789')).toBeNull();
    expect(screen.getByText('密码已重置，请使用新密码登录。')).toBeTruthy();
  });

  it.each([
    ['username_already_taken', '该用户名已被占用，请更换用户名或直接登录。'],
    ['invalid_username', '用户名格式不正确：需为 3–32 位字母、数字、下划线或连字符，且以字母或数字开头和结尾。'],
    ['invalid_password', '密码不符合要求：至少 8 个字符，且 UTF-8 编码不超过 128 字节。'],
    ['registration_disabled', '当前未开放注册，请联系管理员。'],
  ])('maps %s during registration without leaking credentials', async (code, message) => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.register.mockRejectedValue(new ApiError(400, code, 'POST /api/v2/auth/register'));
    renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });
    fireEvent.click(screen.getByRole('button', { name: '还没有账户？注册' }));
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'candidate_user' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Candidate-Password-999' } });
    fireEvent.click(screen.getByRole('checkbox', { name: /我已阅读并同意/ }));
    fireEvent.click(screen.getByRole('button', { name: '注册并登录' }));

    await screen.findByText(message);
    expect(document.body.textContent).not.toContain('Candidate-Password-999');
    expect(screen.getByRole('heading', { name: '注册 NekoMeow 账户' })).toBeTruthy();
  });

  it('shows a retry state instead of local setup when bootstrap fails', async () => {
    mocks.bootstrap.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    renderModal();

    await screen.findByText('无法确认登录方式，请确认服务已启动后重试。');
    expect(screen.queryByRole('button', { name: '首次使用？初始化本地账户' })).toBeNull();
    expect(screen.queryByRole('heading', { name: '欢迎回来' })).toBeNull();
    mocks.bootstrap.mockResolvedValueOnce(localBootstrap);
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    await screen.findByRole('heading', { name: '欢迎回来' });
    expect(mocks.bootstrap).toHaveBeenCalledTimes(2);
  });

  it('opens legal documents modal without clearing inputs or persisting password, and shows server retention status', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });
    await waitFor(() => expect(mocks.legal).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'keep_user' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Keep-In-Memory-Only-1' } });
    fireEvent.click(screen.getByRole('button', { name: '《用户协议》' }));

    await screen.findByRole('tabpanel', { name: '用户协议正文' });
    expect(screen.getAllByText(/个人非营利项目/).length).toBeGreaterThan(0);
    expect(screen.getByText(/NekoMeow 测试维护者/)).toBeTruthy();
    expect(screen.getByText(/contact@example.test/)).toBeTruthy();
    expect(screen.getByText(/未启用/)).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: '隐私政策' }));
    await screen.findByRole('tabpanel', { name: '隐私政策正文' });
    expect(screen.getByText(/sessionStorage/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '返回表单' }));
    expect((screen.getByLabelText('用户名') as HTMLInputElement).value).toBe('keep_user');
    expect((screen.getByLabelText('密码') as HTMLInputElement).value).toBe('Keep-In-Memory-Only-1');
    expect(storageContains(window.localStorage, 'Keep-In-Memory-Only-1')).toBe(false);
    expect(storageContains(window.sessionStorage, 'Keep-In-Memory-Only-1')).toBe(false);
  });

  it('resets consent checkbox and refetches legal info on legal_version_outdated', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.legal
      .mockResolvedValueOnce(cloudLegal)
      .mockResolvedValueOnce({
        ...cloudLegal,
        terms_version: '2026-12-26.v2',
        privacy_version: '2026-12-26.v2',
        conversation_retention: { status: 'enabled', days: 14 },
      });
    mocks.login.mockRejectedValueOnce(new ApiError(409, 'legal_version_outdated', 'POST /api/v2/auth/login'));

    renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'alice_01' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Valid-Password-123' } });
    const checkbox = screen.getByRole('checkbox', { name: /我已阅读并同意/ }) as HTMLInputElement;
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole('button', { name: '登录' }));

    await screen.findByText('协议版本已更新，请重新阅读并勾选最新《用户协议》和《隐私政策》。');
    await waitFor(() => expect(mocks.legal).toHaveBeenCalledTimes(2));
    expect(checkbox.checked).toBe(false);
    expect((screen.getByLabelText('用户名') as HTMLInputElement).value).toBe('alice_01');
    expect((screen.getByLabelText('密码') as HTMLInputElement).value).toBe('Valid-Password-123');
  });

  it('checks current session instead of resending register on timeout or lost response', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.register.mockRejectedValueOnce(new TypeError('Network timeout'));
    mocks.me.mockResolvedValueOnce(cloudUser);
    const { onLoginSuccess, onClose } = renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });
    fireEvent.click(screen.getByRole('button', { name: '还没有账户？注册' }));
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'new_user' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Timeout-Password-123' } });
    fireEvent.click(screen.getByRole('checkbox', { name: /我已阅读并同意/ }));
    fireEvent.click(screen.getByRole('button', { name: '注册并登录' }));

    await screen.findByRole('heading', { name: '注册会话已建立' });
    expect(mocks.register).toHaveBeenCalledTimes(1);
    expect(mocks.me).toHaveBeenCalledTimes(1);
    expect(onLoginSuccess).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '进入 NekoMeow' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(onLoginSuccess).toHaveBeenCalledWith(cloudUser);
  });

  it('does not resend register or mark signed in when session check also fails after timeout', async () => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.register.mockRejectedValueOnce(new TypeError('Network timeout'));
    mocks.me.mockRejectedValueOnce(new ApiError(401, 'authentication_required', 'GET /api/v2/me'));
    const { onLoginSuccess } = renderModal();
    await screen.findByRole('heading', { name: '欢迎回来' });
    fireEvent.click(screen.getByRole('button', { name: '还没有账户？注册' }));
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'new_user' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'Timeout-Password-123' } });
    fireEvent.click(screen.getByRole('checkbox', { name: /我已阅读并同意/ }));
    fireEvent.click(screen.getByRole('button', { name: '注册并登录' }));

    await screen.findByText(/不会自动重试/);
    expect(mocks.register).toHaveBeenCalledTimes(1);
    expect(mocks.me).toHaveBeenCalledTimes(1);
    expect(onLoginSuccess).not.toHaveBeenCalled();
  });
});
