import { afterEach, describe, expect, it, vi } from 'vitest';
import { authService } from './auth';

const user = {
  user_id: 'user-1',
  tenant_id: 'tenant-1',
  display_name: 'Owner',
  status: 'active',
};

function mockResponse(value: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => (status === 204 ? '' : JSON.stringify(value)),
    json: async () => value,
  } as Response;
}

afterEach(() => vi.restoreAllMocks());

describe('local browser authentication', () => {
  it('creates the first local owner with the one-time setup secret', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse({ user }, 201));
    vi.stubGlobal('fetch', fetchMock);

    await authService.setup('Owner', 'one-time-secret');

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/auth/setup');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({
      'X-Local-Setup-Secret': 'one-time-secret',
      'Idempotency-Key': expect.any(String),
    });
    expect(JSON.parse(String(init.body))).toEqual({ display_name: 'Owner' });
    expect(init.headers).not.toHaveProperty('Authorization');
  });

  it('starts and revokes a local cookie session without a bearer credential', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(mockResponse({ authenticated: true }))
      .mockResolvedValueOnce(mockResponse(undefined, 204));
    vi.stubGlobal('fetch', fetchMock);

    await authService.loginLocal();
    await authService.logout();

    const login = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(login[0]).toBe('/api/v2/auth/sessions/local');
    expect(login[1].credentials).toBe('same-origin');
    expect(login[1].headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
    expect(login[1].headers).not.toHaveProperty('Authorization');

    const logout = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(logout[0]).toBe('/api/v2/auth/session');
    expect(logout[1].method).toBe('DELETE');
    expect(logout[1].headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
  });

  it('reads the current user directly from the endpoint DTO', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(user));
    vi.stubGlobal('fetch', fetchMock);

    await expect(authService.me()).resolves.toEqual(user);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v2/me',
      expect.objectContaining({ credentials: 'same-origin', method: 'GET' }),
    );
  });
});

describe('cloud browser authentication', () => {
  it('reads anonymous bootstrap without credentials or cache', async () => {
    const bootstrap = {
      mode: 'server_multi_user',
      registration_open: true,
      auth_methods: ['password'],
      password_policy: { min_length: 8, max_bytes: 128 },
      recovery_code_supported: true,
    };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(bootstrap));
    vi.stubGlobal('fetch', fetchMock);

    await expect(authService.bootstrap()).resolves.toEqual(bootstrap);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/auth/bootstrap');
    expect(init.method).toBe('GET');
    expect(init.credentials).toBe('same-origin');
    expect(init.cache).toBe('no-store');
    expect(init.headers).not.toHaveProperty('Authorization');
  });

  it('reads public legal metadata without credentials or cache', async () => {
    const legal = {
      mode: 'server_multi_user',
      required: true,
      terms_version: '2026-12-25.v1',
      privacy_version: '2026-12-25.v1',
      operator_name: 'NekoMeow Maintainer',
      contact_email: null,
      conversation_retention: { status: 'disabled', days: 0 },
    };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(legal));
    vi.stubGlobal('fetch', fetchMock);

    await expect(authService.legal()).resolves.toEqual(legal);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/auth/legal');
    expect(init.method).toBe('GET');
    expect(init.credentials).toBe('same-origin');
    expect(init.cache).toBe('no-store');
  });

  it('registers a password account and returns the one-time recovery code', async () => {
    const result = { user, recovery_code: 'recovery-once-1' };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(result, 201));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      authService.register({ username: 'alice_01', password: 'correct horse battery', display_name: 'Alice' }),
    ).resolves.toEqual(result);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/auth/register');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
    expect(init.headers).not.toHaveProperty('Authorization');
    expect(JSON.parse(String(init.body))).toEqual({
      username: 'alice_01',
      password: 'correct horse battery',
      display_name: 'Alice',
    });
  });

  it('logs in with username/password and logs out all sessions', async () => {
    const loginResult = { authenticated: true, user };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(mockResponse(loginResult))
      .mockResolvedValueOnce(mockResponse(undefined, 204));
    vi.stubGlobal('fetch', fetchMock);

    await expect(authService.login({ username: 'alice_01', password: 'pw' })).resolves.toEqual(loginResult);
    await authService.logoutAll();

    const login = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(login[0]).toBe('/api/v2/auth/login');
    expect(login[1].method).toBe('POST');
    expect(login[1].credentials).toBe('same-origin');
    expect(login[1].headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
    expect(JSON.parse(String(login[1].body))).toEqual({ username: 'alice_01', password: 'pw' });
    const logoutAll = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(logoutAll[0]).toBe('/api/v2/auth/sessions');
    expect(logoutAll[1].method).toBe('DELETE');
    expect(logoutAll[1].credentials).toBe('same-origin');
    expect(logoutAll[1].headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
  });

  it('recovers a password and rotates the recovery code', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse({ recovery_code: 'recovery-once-2' }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      authService.recover({ username: 'alice_01', recovery_code: 'old-code', new_password: 'new password' }),
    ).resolves.toEqual({ recovery_code: 'recovery-once-2' });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v2/auth/password/recover');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'Idempotency-Key': expect.any(String) });
    expect(JSON.parse(String(init.body))).toEqual({
      username: 'alice_01',
      recovery_code: 'old-code',
      new_password: 'new password',
    });
  });

  it('changes the signed-in password and preserves server error codes', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(mockResponse(undefined, 204))
      .mockResolvedValueOnce(mockResponse({ error: { code: 'invalid_credentials' } }, 401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      authService.changePassword({ current_password: 'old password', new_password: 'new password' }),
    ).resolves.toBeUndefined();
    expect((fetchMock.mock.calls[0] as [string, RequestInit])[0]).toBe('/api/v2/auth/password/change');

    await expect(authService.login({ username: 'alice_01', password: 'wrong' })).rejects.toMatchObject({
      status: 401,
      code: 'invalid_credentials',
    });
  });
});
