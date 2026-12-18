import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterEach, describe, expect, it, vi } from 'vitest';

describe('GET /healthz', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it('forwards the browser Host to the backend liveness endpoint', async () => {
    let upstreamServer: Server | undefined;
    try {
      let seenHost: string | undefined;
      let seenPath: string | undefined;
      upstreamServer = createServer((request, response) => {
        seenHost = request.headers.host;
        seenPath = request.url;
        response.setHeader('content-type', 'application/json');
        response.setHeader('cache-control', 'no-store');
        response.end(JSON.stringify({ status: 'ok', instance_id: 'instance-1' }));
      });
      await new Promise<void>((resolve, reject) => {
        upstreamServer?.once('error', reject);
        upstreamServer?.listen(0, '127.0.0.1', resolve);
      });
      const address = upstreamServer.address() as AddressInfo;
      vi.stubEnv('API_PROXY_URL', `http://127.0.0.1:${address.port}`);
      vi.resetModules();

      const { GET } = await import('./route');
      const response = await GET({
        headers: new Headers({ host: 'localhost:3000' }),
      } as never);

      expect(response.status).toBe(200);
      expect(seenPath).toBe('/healthz');
      expect(seenHost).toBe('localhost:3000');
      expect(response.headers.get('cache-control')).toBe('no-store');
      await expect(response.json()).resolves.toEqual({
        status: 'ok',
        instance_id: 'instance-1',
      });
    } finally {
      if (upstreamServer?.listening) {
        await new Promise<void>((resolve, reject) =>
          upstreamServer?.close((error) => (error ? reject(error) : resolve())),
        );
      }
    }
  });

  it('reports an unreachable backend as 502', async () => {
    // 绑定后立即释放端口，保证上游一定不可达且不会挂起。
    const closedServer = createServer(() => undefined);
    await new Promise<void>((resolve) => closedServer.listen(0, '127.0.0.1', resolve));
    const address = closedServer.address() as AddressInfo;
    await new Promise<void>((resolve, reject) =>
      closedServer.close((error) => (error ? reject(error) : resolve())),
    );
    vi.stubEnv('API_PROXY_URL', `http://127.0.0.1:${address.port}`);
    vi.resetModules();

    const { GET } = await import('./route');
    const response = await GET({
      headers: new Headers({ host: 'localhost:3000' }),
    } as never);

    expect(response.status).toBe(502);
    await expect(response.json()).resolves.toEqual({
      error: { code: 'backend_unavailable' },
    });
  });
});
