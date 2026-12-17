import { describe, expect, it } from 'vitest';
import {
  buildUpstreamUrl,
  filterForwardRequestHeaders,
  filterForwardResponseHeaders,
  isLocalOnlyAuthPath,
  isLoopbackAddress,
  normalizeClientAddress,
  pathKey,
  shouldBlockExternalAuth,
  shouldBlockLocalAuth,
} from './apiProxy';

describe('normalizeClientAddress', () => {
  it('normalizes IPv4-mapped IPv6 addresses', () => {
    expect(normalizeClientAddress('::ffff:127.0.0.1')).toBe('127.0.0.1');
    expect(normalizeClientAddress('::ffff:192.168.1.14')).toBe('192.168.1.14');
  });

  it('returns null for empty values', () => {
    expect(normalizeClientAddress(null)).toBeNull();
    expect(normalizeClientAddress('   ')).toBeNull();
  });
});

describe('isLoopbackAddress', () => {
  it('accepts the IPv4 loopback range and IPv6 ::1', () => {
    expect(isLoopbackAddress('127.0.0.1')).toBe(true);
    expect(isLoopbackAddress('127.42.0.9')).toBe(true);
    expect(isLoopbackAddress('::1')).toBe(true);
    expect(isLoopbackAddress('::ffff:127.0.0.1')).toBe(true);
    expect(isLoopbackAddress('localhost')).toBe(true);
  });

  it('rejects LAN, public and missing addresses', () => {
    expect(isLoopbackAddress('192.168.1.14')).toBe(false);
    expect(isLoopbackAddress('10.0.0.1')).toBe(false);
    expect(isLoopbackAddress('::ffff:192.168.1.14')).toBe(false);
    expect(isLoopbackAddress(null)).toBe(false);
    expect(isLoopbackAddress('')).toBe(false);
  });
});

describe('local-only auth boundary', () => {
  it('recognizes only the browser setup/local-session routes', () => {
    expect(isLocalOnlyAuthPath(['v2', 'auth', 'setup'])).toBe(true);
    expect(isLocalOnlyAuthPath(['v2', 'auth', 'sessions', 'local'])).toBe(true);
    expect(isLocalOnlyAuthPath(['v2', 'auth', 'sessions'])).toBe(false);
    expect(isLocalOnlyAuthPath(['v2', 'me'])).toBe(false);
  });

  it('blocks local auth for remote clients and fails closed', () => {
    expect(
      shouldBlockLocalAuth(
        ['v2', 'auth', 'setup'],
        '192.168.1.14',
        'localhost:3100',
        'http://localhost:3100',
      ),
    ).toBe(true);
    expect(shouldBlockLocalAuth(['v2', 'auth', 'sessions', 'local'], null, null, null)).toBe(true);
    expect(
      shouldBlockLocalAuth(
        ['v2', 'auth', 'setup'],
        '127.0.0.1',
        'localhost:3100',
        'http://localhost:3100',
      ),
    ).toBe(false);
    expect(
      shouldBlockLocalAuth(
        ['v2', 'me'],
        '192.168.1.14',
        'app.example.test',
        'https://app.example.test',
      ),
    ).toBe(false);
  });

  it('blocks local auth reached through a loopback reverse proxy with a public origin', () => {
    expect(
      shouldBlockLocalAuth(
        ['v2', 'auth', 'sessions', 'local'],
        '127.0.0.1',
        'app.example.test',
        'https://app.example.test',
      ),
    ).toBe(true);
  });

  it('blocks local auth when Host and Origin do not match', () => {
    expect(
      shouldBlockLocalAuth(
        ['v2', 'auth', 'setup'],
        '127.0.0.1',
        'localhost:3100',
        'http://127.0.0.1:3100',
      ),
    ).toBe(true);
  });

  it('allows loopback Host and Origin through the explicit local-only container mode', () => {
    expect(
      shouldBlockLocalAuth(
        ['v2', 'auth', 'setup'],
        '172.24.0.2',
        'localhost:3000',
        'http://localhost:3000',
        true,
      ),
    ).toBe(false);
    expect(
      shouldBlockLocalAuth(
        ['v2', 'auth', 'sessions', 'local'],
        '172.24.0.2',
        'app.example.test',
        'https://app.example.test',
        true,
      ),
    ).toBe(true);
  });
});

describe('disabled remote session boundary', () => {
  it('never exposes external-credential session creation through the browser proxy', () => {
    expect(shouldBlockExternalAuth(['v2', 'auth', 'sessions'])).toBe(true);
    expect(shouldBlockExternalAuth(['v2', 'auth', 'sessions', 'local'])).toBe(false);
    expect(shouldBlockExternalAuth(['v2', 'me'])).toBe(false);
  });
});

describe('buildUpstreamUrl', () => {
  it('keeps the /api prefix and query string', () => {
    expect(
      buildUpstreamUrl('http://127.0.0.1:8000/', ['v2', 'catalog', 'local-search'], '?query=test'),
    ).toBe('http://127.0.0.1:8000/api/v2/catalog/local-search?query=test');
  });

  it('encodes path segments', () => {
    expect(pathKey(['v2', 'library', 'items'])).toBe('v2/library/items');
    expect(buildUpstreamUrl('http://127.0.0.1:8000', ['v2', 'media', 'a b'], '')).toContain(
      '/api/v2/media/a%20b',
    );
  });
});

describe('header filtering', () => {
  it.each([
    ['POST', 'https:', 'v2/agent/sessions/session-1/runs', true],
    ['POST', 'https:', 'v2/agent/sessions/session-1/title', true],
    ['POST', 'https:', 'v2/agent/sessions/session-1/runs/run-1/resume', true],
    [
      'POST',
      'https:',
      'v2/agent/sessions/session-1/runs/run-1/questions/question-1/answer',
      true,
    ],
    ['POST', 'https:', 'v2/agent/models/check', true],
    ['POST', 'https:', 'v2/agent/infer', true],
    ['POST', 'https:', 'v2/agent/tasks', true],
    ['POST', 'http:', 'v2/agent/infer', false],
    ['POST', 'http:', 'v2/agent/tasks', false],
    ['GET', 'https:', 'v2/agent/infer', false],
    ['GET', 'https:', 'v2/agent/tasks', false],
    ['GET', 'https:', 'v2/agent/tasks/task-1', false],
    ['GET', 'https:', 'v2/agent/infer/extra', false],
    ['DELETE', 'https:', 'v2/agent/tasks', false],
    ['PUT', 'https:', 'v2/agent/infer', false],
    ['POST', 'https:', 'v2/agent/infer/extra', false],
    ['POST', 'https:', 'v2/agent/tasks/task-1', false],
    ['POST', 'https:', 'v2/agent/infer/../tasks', false],
    ['POST', 'https:', 'v2/agent/tasks/', false],
    ['POST', 'http:', 'v2/agent/models/check', false],
    ['GET', 'https:', 'v2/agent/models/check', false],
    ['POST', 'https:', 'v2/agent/models/check/extra', false],
    ['POST', 'https:', 'v2/agent/models', false],
    ['POST', 'https:', 'v2/agent/background-model/authorization', true],
    ['POST', 'http:', 'v2/agent/background-model/authorization', false],
    ['GET', 'https:', 'v2/agent/background-model/authorization', false],
    ['DELETE', 'https:', 'v2/agent/background-model/authorization', false],
    ['POST', 'https:', 'v2/agent/background-model/authorization/extra', false],
    ['POST', 'http:', 'v2/agent/sessions/session-1/runs', false],
    ['GET', 'https:', 'v2/agent/sessions/session-1/runs', false],
    ['GET', 'https:', 'v2/agent/sessions/session-1/title', false],
    ['POST', 'https:', 'v2/agent/sessions', false],
    ['POST', 'https:', 'v2/agent/sessions/title', false],
    ['POST', 'https:', 'v2/agent/sessions/session-1/title/extra', false],
    ['POST', 'https:', 'v2/agent/sessions/session-1/runs/run-1/cancel', false],
    ['GET', 'https:', 'v2/agent/sessions/session-1/runs/run-1/events', false],
    [
      'GET',
      'https:',
      'v2/agent/sessions/session-1/runs/run-1/questions/question-1/answer',
      false,
    ],
    [
      'POST',
      'http:',
      'v2/agent/sessions/session-1/runs/run-1/questions/question-1/answer',
      false,
    ],
    [
      'POST',
      'https:',
      'v2/agent/sessions/session-1/runs/run-1/questions/question-1',
      false,
    ],
    [
      'POST',
      'https:',
      'v2/agent/sessions/session-1/runs/run-1/questions/question-1/answer/extra',
      false,
    ],
    [
      'POST',
      'https:',
      'v2/agent/sessions/session-1/runs/run-1/questions/../answer',
      false,
    ],
    [
      'POST',
      'https:',
      'v2/agent/sessions/session-1/runs/run-1/questions/question-1/answers',
      false,
    ],
    ['POST', 'https:', 'v2/agent/sessions/../runs', false],
  ] as const)('filters the model credential from %s %s %s unless allowed', (method, protocol, path, allowed) => {
    const headers = filterForwardRequestHeaders(
      new Headers({
        host: '127.0.0.1:3100',
        origin: `${protocol}//127.0.0.1:3100`,
        'x-model-credential': 'synthetic-model-credential',
        'x-forwarded-proto': 'https',
      }),
      { method, protocol, segments: path.split('/') },
    );

    expect(headers.get('x-model-credential')).toBe(allowed ? 'synthetic-model-credential' : null);
    expect(headers.get('x-forwarded-proto')).toBeNull();
  });

  it.each([
    'v2/agent/sessions/session-1/runs',
    'v2/agent/background-model/authorization',
    'v2/agent/infer',
    'v2/agent/tasks',
  ])('drops a credential from a cross-origin HTTPS request to %s', (path) => {
    const headers = filterForwardRequestHeaders(
      new Headers({
        host: '127.0.0.1:3100',
        origin: 'https://localhost:3100',
        'x-model-credential': 'synthetic-model-credential',
      }),
      {
        method: 'POST',
        protocol: 'https:',
        segments: path.split('/'),
      },
    );
    expect(headers.get('x-model-credential')).toBeNull();
  });

  it('drops spoofable and hop-by-hop request headers but keeps browser credentials', () => {
    const headers = filterForwardRequestHeaders(
      new Headers({
        cookie: 'otakuneko_session=token',
        origin: 'http://127.0.0.1:4100',
        'idempotency-key': 'key-1',
        'x-forwarded-for': '127.0.0.1',
        forwarded: 'for=127.0.0.1;proto=https',
        'x-real-ip': '127.0.0.1',
        'x-client-ip': '127.0.0.1',
        'x-otakuneko-client-address': '127.0.0.1',
        'x-otakuneko-forwarded-by': 'browser-spoof',
        'x-otakuneko-frontend-proxy-secret': 'browser-spoof-secret',
        'accept-encoding': 'gzip',
        'content-length': '10',
        connection: 'keep-alive',
      }),
    );
    expect(headers.get('cookie')).toBe('otakuneko_session=token');
    expect(headers.get('origin')).toBe('http://127.0.0.1:4100');
    expect(headers.get('idempotency-key')).toBe('key-1');
    expect(headers.get('x-forwarded-for')).toBeNull();
    expect(headers.get('forwarded')).toBeNull();
    expect(headers.get('x-real-ip')).toBeNull();
    expect(headers.get('x-client-ip')).toBeNull();
    expect(headers.get('x-otakuneko-client-address')).toBeNull();
    expect(headers.get('x-otakuneko-forwarded-by')).toBeNull();
    expect(headers.get('x-otakuneko-frontend-proxy-secret')).toBeNull();
    expect(headers.get('accept-encoding')).toBeNull();
    expect(headers.get('content-length')).toBeNull();
    expect(headers.get('connection')).toBeNull();
  });

  it('drops decoded-body headers but keeps business response headers', () => {
    const headers = filterForwardResponseHeaders(
      new Headers({
        'content-type': 'application/json',
        'cache-control': 'no-store',
        'content-encoding': 'gzip',
        'content-length': '100',
        'set-cookie': 'otakuneko_session=token',
        'x-model-credential': 'synthetic-model-credential',
        connection: 'keep-alive',
      }),
    );
    expect(headers.get('content-type')).toBe('application/json');
    expect(headers.get('cache-control')).toBe('no-store');
    expect(headers.get('set-cookie')).toBeNull();
    expect(headers.get('x-model-credential')).toBeNull();
    expect(headers.get('content-encoding')).toBeNull();
    expect(headers.get('content-length')).toBeNull();
    expect(headers.get('connection')).toBeNull();
  });
});
