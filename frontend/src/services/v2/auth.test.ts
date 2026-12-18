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
