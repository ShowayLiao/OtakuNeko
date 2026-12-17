import type { NextRequest } from 'next/server';
import { forwardUpstreamRequest } from '@/lib/apiProxyServer';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const API_PROXY_URL = (process.env.API_PROXY_URL || 'http://127.0.0.1:18000').replace(/\/+$/, '');

/**
 * 同源健康检查代理：把前端的 `GET /healthz` 转发到业务后端的 `/healthz`。
 *
 * Connection Manager 在浏览器里探测的是**当前 origin** 的 `/healthz`；开发
 * 部署下前端（3000）与业务后端（18000）分属不同端口，因此这个路径必须像
 * `/api/v2/*` 一样由前端转发。后端 `_TrustedHostMiddleware` 会拒绝未配置的
 * Host，所以这里透传浏览器的精确 Host（`node:http` 转发，不会被 fetch 覆盖）。
 *
 * 只暴露匿名、无副作用的 liveness 探针；响应体原样透传（含 `Cache-Control:
 * no-store`），后端不可达时返回与业务代理一致的 502，而不是 5xx 挂起。
 */
export async function GET(request: NextRequest): Promise<Response> {
  const headers = new Headers();
  const host = request.headers.get('host');
  if (host) headers.set('host', host);
  headers.set('x-otakuneko-forwarded-by', 'frontend-proxy');

  try {
    const upstream = await forwardUpstreamRequest({
      url: `${API_PROXY_URL}/healthz`,
      method: 'GET',
      headers,
    });
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: upstream.headers,
    });
  } catch {
    return Response.json(
      { error: { code: 'backend_unavailable' } },
      { status: 502, headers: { 'cache-control': 'no-store' } },
    );
  }
}
