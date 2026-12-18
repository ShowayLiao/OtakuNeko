import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterEach, describe, expect, it, vi } from 'vitest';

describe('same-origin API route', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it('forwards the browser Host and Origin unchanged to the backend connection', async () => {
    let upstreamServer: Server | undefined;
    try {
      upstreamServer = createServer((request, response) => {
        const chunks: Buffer[] = [];
        request.on('data', (chunk: Buffer) => chunks.push(chunk));
        request.on('end', () => {
          response.setHeader('content-type', 'application/json');
          response.setHeader('set-cookie', 'otakuneko_session=session; HttpOnly; SameSite=Lax');
          response.end(
            JSON.stringify({
              host: request.headers.host,
              origin: request.headers.origin,
              cookie: request.headers.cookie,
              idempotencyKey: request.headers['idempotency-key'],
              proxySecret: request.headers['x-otakuneko-frontend-proxy-secret'],
              forwardedBy: request.headers['x-otakuneko-forwarded-by'],
              hasModelCredential: request.headers['x-model-credential'] === 'synthetic-model-credential',
              body: Buffer.concat(chunks).toString('utf8'),
            }),
          );
        });
      });
      await new Promise<void>((resolve, reject) => {
        upstreamServer?.once('error', reject);
        upstreamServer?.listen(0, '127.0.0.1', resolve);
      });
      const address = upstreamServer.address() as AddressInfo;
      vi.stubEnv('API_PROXY_URL', `http://127.0.0.1:${address.port}`);
      vi.stubEnv('OTAKUNEKO_FRONTEND_PROXY_SECRET', 'server-only-proxy-secret');
      vi.stubEnv('OTAKUNEKO_LOCAL_ONLY_MODE', 'true');
      vi.resetModules();
      const { POST, GET } = await import('../app/api/[...path]/route');

      const body = JSON.stringify({ sample: true });
      const browserRequest = {
        method: 'POST',
        headers: new Headers({
          host: '127.0.0.1:3100',
          origin: 'http://127.0.0.1:3100',
          cookie: 'otakuneko_session=opaque-session',
          'content-type': 'application/json',
          'idempotency-key': 'request-1',
          'x-otakuneko-client-address': '172.24.0.2',
          'x-otakuneko-frontend-proxy-secret': 'browser-spoof-secret',
          'x-otakuneko-forwarded-by': 'browser-spoof-marker',
          'x-model-credential': 'synthetic-model-credential',
        }),
        nextUrl: new URL('http://app.example.test:3100/api/v2/auth/sessions/local'),
        arrayBuffer: async () => new TextEncoder().encode(body).buffer as ArrayBuffer,
      };
      const response = await POST(browserRequest as never, {
        params: Promise.resolve({ path: ['v2', 'auth', 'sessions', 'local'] }),
      });

      expect(response.status).toBe(200);
      expect(response.headers.get('set-cookie')).toBe(
        'otakuneko_session=session; HttpOnly; SameSite=Lax',
      );
      await expect(response.json()).resolves.toEqual({
        host: '127.0.0.1:3100',
        origin: 'http://127.0.0.1:3100',
        cookie: 'otakuneko_session=opaque-session',
        idempotencyKey: 'request-1',
        proxySecret: 'server-only-proxy-secret',
        forwardedBy: 'frontend-proxy',
        hasModelCredential: false,
        body,
      });

      const agentPaths = [
        ['v2', 'agent', 'sessions', 'session-1', 'runs'],
        ['v2', 'agent', 'models', 'check'],
        ['v2', 'agent', 'background-model', 'authorization'],
        ['v2', 'agent', 'infer'],
        ['v2', 'agent', 'tasks'],
      ];
      for (const agentPath of agentPaths) {
        for (const protocol of ['https:', 'http:']) {
          const modelResponse = await POST(
            {
              ...browserRequest,
              headers: new Headers({
                ...Object.fromEntries(browserRequest.headers),
                origin: `${protocol}//127.0.0.1:3100`,
                'x-forwarded-proto': 'https',
              }),
              nextUrl: new URL(`${protocol}//127.0.0.1:3100/api/${agentPath.join('/')}`),
            } as never,
            { params: Promise.resolve({ path: agentPath }) },
          );
          await expect(modelResponse.json()).resolves.toMatchObject({
            hasModelCredential: protocol === 'https:',
            idempotencyKey: 'request-1',
          });
        }
      }

      const similarPathResponse = await POST(
        {
          ...browserRequest,
          headers: new Headers({
            ...Object.fromEntries(browserRequest.headers),
            origin: 'https://127.0.0.1:3100',
          }),
          nextUrl: new URL('https://127.0.0.1:3100/api/v2/agent/infer/extra'),
        } as never,
        { params: Promise.resolve({ path: ['v2', 'agent', 'infer', 'extra'] }) },
      );
      await expect(similarPathResponse.json()).resolves.toMatchObject({
        hasModelCredential: false,
      });

      const crossOriginResponse = await POST(
        {
          ...browserRequest,
          headers: new Headers({
            ...Object.fromEntries(browserRequest.headers),
            origin: 'https://localhost:3100',
          }),
          nextUrl: new URL('https://127.0.0.1:3100/api/v2/agent/tasks'),
        } as never,
        { params: Promise.resolve({ path: ['v2', 'agent', 'tasks'] }) },
      );
      await expect(crossOriginResponse.json()).resolves.toMatchObject({
        hasModelCredential: false,
      });

      // Task status is a login-cookie GET: it must never forward the model
      // credential even from a secure same-origin page.
      const taskStatusResponse = await GET(
        {
          method: 'GET',
          headers: new Headers({
            host: '127.0.0.1:3100',
            origin: 'https://127.0.0.1:3100',
            cookie: 'otakuneko_session=opaque-session',
            'x-model-credential': 'synthetic-model-credential',
          }),
          nextUrl: new URL('https://127.0.0.1:3100/api/v2/agent/tasks/task-1'),
        } as never,
        { params: Promise.resolve({ path: ['v2', 'agent', 'tasks', 'task-1'] }) },
      );
      expect(taskStatusResponse.status).toBe(200);
      const taskStatusBody = await taskStatusResponse.json();
      expect(taskStatusBody).toMatchObject({
        hasModelCredential: false,
        cookie: 'otakuneko_session=opaque-session',
      });
      expect(taskStatusBody).not.toHaveProperty('idempotencyKey');

      vi.stubEnv('OTAKUNEKO_FRONTEND_PROXY_SECRET', '');
      vi.resetModules();
      const routeWithoutSecret = await import('../app/api/[...path]/route');
      const noSecretResponse = await routeWithoutSecret.POST(
        {
          method: 'POST',
          headers: new Headers({
            host: '127.0.0.1:3100',
            origin: 'http://127.0.0.1:3100',
            'x-otakuneko-client-address': '172.24.0.2',
            'x-otakuneko-frontend-proxy-secret': 'browser-spoof-secret',
          }),
          nextUrl: new URL('http://127.0.0.1:3100/api/v2/auth/sessions/local'),
          arrayBuffer: async () => new ArrayBuffer(0),
        } as never,
        { params: Promise.resolve({ path: ['v2', 'auth', 'sessions', 'local'] }) },
      );

      expect(noSecretResponse.status).toBe(200);
      const noSecretBody = await noSecretResponse.json();
      expect(noSecretBody).toMatchObject({
        forwardedBy: 'frontend-proxy',
        body: '',
      });
      expect(noSecretBody.proxySecret).toBeUndefined();
    } finally {
      if (upstreamServer?.listening) {
        await new Promise<void>((resolve, reject) =>
          upstreamServer?.close((error) => (error ? reject(error) : resolve())),
        );
      }
    }
  });

  it('does not forward remote credential session creation', async () => {
    let forwarded = false;
    const upstreamServer = createServer((_request, response) => {
      forwarded = true;
      response.end('{}');
    });
    await new Promise<void>((resolve, reject) => {
      upstreamServer.once('error', reject);
      upstreamServer.listen(0, '127.0.0.1', resolve);
    });
    const address = upstreamServer.address() as AddressInfo;
    vi.stubEnv('API_PROXY_URL', `http://127.0.0.1:${address.port}`);
    vi.resetModules();

    try {
      const { POST } = await import('../app/api/[...path]/route');
      const response = await POST(
        {
          method: 'POST',
          headers: new Headers({ 'x-otakuneko-client-address': '127.0.0.1' }),
          nextUrl: new URL('http://app.example.test/api/v2/auth/sessions'),
          arrayBuffer: async () => new ArrayBuffer(0),
        } as never,
        { params: Promise.resolve({ path: ['v2', 'auth', 'sessions'] }) },
      );

      expect(response.status).toBe(404);
      expect(await response.json()).toEqual({ error: { code: 'not_found' } });
      expect(forwarded).toBe(false);
    } finally {
      await new Promise<void>((resolve, reject) =>
        upstreamServer.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });

  it('blocks remote local-session attempts behind a loopback reverse proxy', async () => {
    let forwarded = false;
    const upstreamServer = createServer((_request, response) => {
      forwarded = true;
      response.end('{}');
    });
    await new Promise<void>((resolve, reject) => {
      upstreamServer.once('error', reject);
      upstreamServer.listen(0, '127.0.0.1', resolve);
    });
    const address = upstreamServer.address() as AddressInfo;
    vi.stubEnv('API_PROXY_URL', `http://127.0.0.1:${address.port}`);
    vi.resetModules();

    try {
      const { POST } = await import('../app/api/[...path]/route');
      const response = await POST(
        {
          method: 'POST',
          headers: new Headers({
            host: 'app.example.test',
            origin: 'https://app.example.test',
            'x-otakuneko-client-address': '127.0.0.1',
          }),
          nextUrl: new URL('https://app.example.test/api/v2/auth/sessions/local'),
          arrayBuffer: async () => new ArrayBuffer(0),
        } as never,
        { params: Promise.resolve({ path: ['v2', 'auth', 'sessions', 'local'] }) },
      );

      expect(response.status).toBe(403);
      expect(await response.json()).toEqual({ error: { code: 'local_setup_loopback_only' } });
      expect(forwarded).toBe(false);
    } finally {
      await new Promise<void>((resolve, reject) =>
        upstreamServer.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });
});
